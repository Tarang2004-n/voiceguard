"""Event transport: Redis Streams (consumer groups) or an inline fallback for local/demo use."""

from __future__ import annotations

import json
import os
import socket
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any, Protocol

from voiceguard.models.events import CallEvent
from voiceguard.observability import get_logger
from voiceguard.workers.processor import EventProcessor, RejectedEvent

log = get_logger(__name__)


class EventQueue(Protocol):
    backend: str

    def publish(self, events: list[CallEvent]) -> list[str]: ...

    def depth(self) -> dict[str, int]: ...


class InlineQueue:
    """Processes synchronously inside the request (no broker). Same idempotent processor as the worker."""

    backend = "inline"

    def __init__(self, processor: EventProcessor) -> None:
        self.processor = processor

    def publish(self, events: list[CallEvent]) -> list[str]:
        now = time.time()
        return [self.processor.process(e, enqueued_at=now) for e in events]

    def depth(self) -> dict[str, int]:
        return {"pending": 0, "stream_length": 0, "dead_letter": 0}


class RedisStreamQueue:
    backend = "redis"

    def __init__(self, client: Any, stream: str, group: str, dlq: str, maxlen: int = 1_000_000) -> None:
        self.r, self.stream, self.group, self.dlq, self.maxlen = client, stream, group, dlq, maxlen
        self.ensure_group()

    def ensure_group(self) -> None:
        try:
            self.r.xgroup_create(self.stream, self.group, id="0", mkstream=True)
        except Exception as exc:  # noqa: BLE001 - BUSYGROUP means it already exists
            if "BUSYGROUP" not in str(exc):
                raise

    def publish(self, events: list[CallEvent]) -> list[str]:
        pipe = self.r.pipeline(transaction=False)
        now = str(time.time())
        for e in events:
            pipe.xadd(
                self.stream, {"data": e.model_dump_json(), "enqueued_at": now}, maxlen=self.maxlen, approximate=True
            )
        return [x.decode() if isinstance(x, bytes) else str(x) for x in pipe.execute()]

    def depth(self) -> dict[str, int]:
        try:
            pending = self.r.xpending(self.stream, self.group)
            pend = pending["pending"] if isinstance(pending, dict) else pending[0]
            groups = self.r.xinfo_groups(self.stream)
            lag = next((g.get("lag") or 0 for g in groups if (g.get("name") in (self.group, self.group.encode()))), 0)
            return {
                "pending": int(pend),
                "lag": int(lag or 0),
                "stream_length": int(self.r.xlen(self.stream)),
                "dead_letter": int(self.r.xlen(self.dlq)),
            }
        except Exception:  # noqa: BLE001
            return {"pending": -1, "stream_length": -1, "dead_letter": -1}


def _decode(fields: dict) -> tuple[CallEvent, float | None]:
    f = {
        (k.decode() if isinstance(k, bytes) else k): (v.decode() if isinstance(v, bytes) else v)
        for k, v in fields.items()
    }
    return CallEvent.model_validate_json(f["data"]), float(f.get("enqueued_at") or 0) or None


class StreamWorker:
    """XREADGROUP consumer with XAUTOCLAIM recovery, bounded retries and a dead-letter stream."""

    def __init__(
        self,
        queue: RedisStreamQueue,
        processor: EventProcessor,
        consumer: str | None = None,
        max_attempts: int = 5,
        claim_idle_ms: int = 30_000,
        batch: int = 100,
    ) -> None:
        self.q, self.p = queue, processor
        self.consumer = consumer or f"{socket.gethostname()}-{os.getpid()}"
        self.max_attempts, self.claim_idle_ms, self.batch = max_attempts, claim_idle_ms, batch
        self.acked = 0
        self.dead = 0
        self.retried = 0

    def _deliveries(self, msg_id: Any) -> int:
        info = self.q.r.xpending_range(self.q.stream, self.q.group, min=msg_id, max=msg_id, count=1)
        return int(info[0]["times_delivered"]) if info else 1

    def _handle(self, msg_id: Any, fields: dict) -> None:
        r, q = self.q.r, self.q
        try:
            event, enq = _decode(fields)
            self.p.process(event, enqueued_at=enq)
        except (RejectedEvent, ValueError) as exc:
            r.xadd(q.dlq, {**fields, "error": type(exc).__name__, "reason": str(exc)[:300]})
            r.xack(q.stream, q.group, msg_id)
            self.dead += 1
            return
        except Exception as exc:  # noqa: BLE001 - transient: leave pending for redelivery
            self.p.stats.failures += 1
            if self._deliveries(msg_id) >= self.max_attempts:
                r.xadd(q.dlq, {**fields, "error": type(exc).__name__, "reason": "max attempts exceeded"})
                r.xack(q.stream, q.group, msg_id)
                self.dead += 1
            log.warning("event processing failed; will retry: %s", type(exc).__name__)
            return
        r.xack(q.stream, q.group, msg_id)
        self.acked += 1

    def reclaim(self) -> int:
        """Claim messages left pending by crashed consumers (worker recovery)."""
        res = self.q.r.xautoclaim(
            self.q.stream,
            self.q.group,
            self.consumer,
            min_idle_time=self.claim_idle_ms,
            start_id="0-0",
            count=self.batch,
        )
        msgs = res[1] if isinstance(res, list | tuple) else []
        for msg_id, fields in msgs:
            if fields:
                self.retried += 1
                self._handle(msg_id, fields)
        return len(msgs)

    def run_once(self, block_ms: int = 1000) -> int:
        resp = self.q.r.xreadgroup(self.q.group, self.consumer, {self.q.stream: ">"}, count=self.batch, block=block_ms)
        n = 0
        for _stream, msgs in resp or []:
            for msg_id, fields in msgs:
                self._handle(msg_id, fields)
                n += 1
        return n

    def run_forever(
        self, stop: Callable[[], bool] = lambda: False, finalize_every_s: float = 5.0, heartbeat: str | None = None
    ) -> None:
        """Consume until stopped. If `heartbeat` is set, its mtime is touched every loop (container liveness)."""
        last_maint = 0.0
        while not stop():
            if heartbeat:
                Path(heartbeat).touch()
            self.run_once()
            if time.time() - last_maint > finalize_every_s:
                try:
                    self.reclaim()
                    self.p.finalize(grace_s=10.0)
                except Exception:  # noqa: BLE001 — maintenance must never kill the consumer; retried next tick
                    log.exception("worker maintenance failed")
                last_maint = time.time()


def build_queue(settings: Any, processor: EventProcessor) -> EventQueue:
    if settings.queue_backend == "redis":
        import redis

        client = redis.Redis.from_url(settings.redis_url)
        return RedisStreamQueue(client, settings.stream_name, settings.consumer_group, settings.dead_letter_stream)
    return InlineQueue(processor)


def dumps(obj: Any) -> str:
    return json.dumps(obj, default=str)
