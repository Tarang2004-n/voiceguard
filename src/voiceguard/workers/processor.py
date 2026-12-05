"""Idempotent event processor: store → (maybe) evaluate. At-least-once delivery, idempotent effects."""

from __future__ import annotations

import hashlib
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from voiceguard.detectors.pii import redact
from voiceguard.models.events import CallEvent, EventType
from voiceguard.observability import get_logger
from voiceguard.services.evaluation_service import EvaluatorProvider, cached_evaluator, evaluate_and_store
from voiceguard.storage.db import session_scope
from voiceguard.storage.models import Agent, Call, CallEventRow, Tenant, utcnow

log = get_logger(__name__)


class RejectedEvent(Exception):  # noqa: N818
    """Permanent failure: retrying cannot succeed (dead-lettered immediately)."""


@dataclass
class ProcessStats:
    stored: int = 0
    duplicates: int = 0
    conflicts: int = 0  # event_id redelivered with different content
    evaluations: int = 0
    failures: int = 0
    latencies_ms: list[float] = field(default_factory=list)


def _aware(dt: datetime | None) -> datetime | None:
    return dt if dt is None or dt.tzinfo else dt.replace(tzinfo=UTC)


def _get_or_create_call(s: Session, e: CallEvent) -> Call:
    q = select(Call).where(Call.tenant_id == e.tenant_id, Call.external_id == e.call_id)
    call = s.scalar(q)
    if call:
        return call
    agent = s.scalar(select(Agent).where(Agent.tenant_id == e.tenant_id, Agent.external_id == e.agent_id))
    try:
        with s.begin_nested():
            if agent is None:
                agent = Agent(tenant_id=e.tenant_id, external_id=e.agent_id)
                s.add(agent)
                s.flush()
            call = Call(tenant_id=e.tenant_id, agent_id=agent.id, agent_ext_id=e.agent_id, external_id=e.call_id)
            s.add(call)
            s.flush()
    except IntegrityError:  # concurrent creator won
        call = s.scalar(q)
        if call is None:
            raise
    return call


class EventProcessor:
    def __init__(self, factory: sessionmaker[Session], provider: EvaluatorProvider = cached_evaluator) -> None:
        self.factory = factory
        self.provider = provider
        self.stats = ProcessStats()

    def process(self, e: CallEvent, enqueued_at: float | None = None, evaluate: bool = True) -> str:
        """Returns 'stored' | 'duplicate'. Raises on transient failure (message will be redelivered)."""
        t0 = time.time()
        queue_wait = (t0 - enqueued_at) * 1000 if enqueued_at else None
        with session_scope(self.factory) as s:
            if s.get(Tenant, e.tenant_id) is None:
                raise RejectedEvent(f"unknown tenant {e.tenant_id}")
            call = _get_or_create_call(s, e)
            if s.bind is not None and s.bind.dialect.name == "postgresql":
                s.refresh(call, with_for_update=True)  # serialise concurrent workers on the same call
            if call.agent_ext_id != e.agent_id:
                raise RejectedEvent("event agent does not match the agent that owns this call")
            digest = e.content_digest()
            stored_id = e.event_id
            prior = s.scalar(
                select(CallEventRow.content_digest).where(
                    CallEventRow.tenant_id == e.tenant_id, CallEventRow.event_id == e.event_id
                )
            )
            if prior is not None:
                if prior == digest:
                    self.stats.duplicates += 1
                    return "duplicate"
                # Same event_id, different content: not a redelivery but contradictory evidence. Keep it under a
                # derived row id (payload keeps the original event_id) so evaluation flags the conflict instead of
                # silently trusting whichever version arrived first. Repeats of this variant still dedupe.
                stored_id = "conflict:" + hashlib.sha256(f"{e.event_id}|{digest}".encode()).hexdigest()[:40]
                self.stats.conflicts += 1
                log.warning("event_id reused with different content", extra={"call_id": e.call_id})
            try:
                with s.begin_nested():
                    s.add(
                        CallEventRow(
                            tenant_id=e.tenant_id,
                            call_id=call.id,
                            event_id=stored_id,
                            sequence=e.sequence,
                            event_type=e.event_type.value,
                            speaker=e.speaker.value if e.speaker else None,
                            occurred_at=e.timestamp,
                            text_redacted=redact(e.text) if e.text else None,
                            payload=e.model_dump(mode="json"),
                            content_digest=digest,
                        )
                    )
                    s.flush()
            except IntegrityError:
                self.stats.duplicates += 1
                return "duplicate"
            now = utcnow()
            call.event_count += 1
            call.first_ingested_at = call.first_ingested_at or now
            call.last_ingested_at = now
            if (
                e.event_type == EventType.CALL_STARTED
                or call.started_at is None
                or (_aware(call.started_at) > e.timestamp)
            ):
                call.started_at = e.timestamp
            if e.event_type == EventType.CALL_ENDED:
                call.ended, call.ended_at = True, e.timestamp
            self.stats.stored += 1
            if evaluate and call.ended and (call.evaluation_count > 0 or self._complete(s, call)):
                evaluate_and_store(s, call, self.provider, queue_wait)
                self.stats.evaluations += 1
                self.stats.latencies_ms.append((time.time() - t0) * 1000)
        return "stored"

    @staticmethod
    def _complete(s: Session, call: Call) -> bool:
        """True when sequences 0..max are all present (no gap) — otherwise wait for late events."""
        n, mx = s.execute(
            select(func.count(func.distinct(CallEventRow.sequence)), func.max(CallEventRow.sequence)).where(
                CallEventRow.call_id == call.id
            )
        ).one()
        return mx is not None and n == mx + 1

    def finalize(
        self,
        call_ids: list[str] | None = None,
        grace_s: float = 10.0,
        tenant_id: str | None = None,
        unended_timeout_s: float = 900.0,
    ) -> int:
        """Evaluate calls stuck waiting for events (gaps) or never ended. Missing evidence ⇒ not PASS.

        Every worker runs this periodically, so each call is finalised in its own transaction under a row lock
        (PostgreSQL: FOR UPDATE SKIP LOCKED) and re-checked after locking; a call another worker is already
        handling is skipped, and one failing call does not abort the rest.
        """
        now = utcnow()
        with session_scope(self.factory) as s:
            q = select(Call.id, Call.ended, Call.last_ingested_at).where(Call.evaluation_count == 0)
            if tenant_id:
                q = q.where(Call.tenant_id == tenant_id)
            if call_ids is not None:
                q = q.where(Call.id.in_(call_ids))
            candidates = []
            for cid, ended, last_at in s.execute(q):
                idle = (now - (_aware(last_at) or now)).total_seconds()
                if call_ids is not None or (ended and idle >= grace_s) or idle >= unended_timeout_s:
                    candidates.append(cid)
        done = 0
        for cid in candidates:
            try:
                with session_scope(self.factory) as s:
                    q = select(Call).where(Call.id == cid, Call.evaluation_count == 0)
                    if s.bind is not None and s.bind.dialect.name == "postgresql":
                        q = q.with_for_update(skip_locked=True)
                    call = s.scalar(q)
                    if call is None:  # evaluated meanwhile, or locked by another worker
                        continue
                    evaluate_and_store(s, call, self.provider)
                    done += 1
            except IntegrityError:
                log.warning("finalize race on call %s; another worker stored the findings", cid)
        self.stats.evaluations += done
        return done


def stale_cutoff(seconds: float) -> datetime:
    return utcnow() - timedelta(seconds=seconds)
