"""Run synthetic traffic through the real ingestion pipeline and score stored outcomes vs ground truth."""

from __future__ import annotations

import time
from collections import Counter
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from voiceguard.config import ApiPrincipal
from voiceguard.ingestion.service import prepare
from voiceguard.models.events import EventIn
from voiceguard.services.analytics import percentile
from voiceguard.simulation.benchmark import OUTCOMES, _prf, environment
from voiceguard.simulation.generator import generate_calls
from voiceguard.storage.models import BenchmarkRun, Call, Violation
from voiceguard.workers.processor import EventProcessor
from voiceguard.workers.queue import EventQueue


def run_simulation(
    s: Session,
    queue: EventQueue,
    processor: EventProcessor,
    principal: ApiPrincipal,
    calls: int,
    seed: int,
    adversarial_ratio: float,
    duplicate_ratio: float,
    reorder_ratio: float,
    days: int,
) -> BenchmarkRun:
    base = datetime.now(UTC).replace(minute=0, second=0, microsecond=0)
    t0 = time.perf_counter()
    expected: dict[str, Any] = {}
    n_events = 0
    for c in generate_calls(
        calls,
        seed=seed,
        adversarial_ratio=adversarial_ratio,
        tenant_id=principal.tenant_id,
        base_time=base,
        days=days,
        duplicate_ratio=duplicate_ratio,
        reorder_ratio=reorder_ratio,
    ):
        events = prepare(principal, [EventIn.model_validate(e) for e in c.events])
        queue.publish(events)  # duplicates are deliberately re-published: the DB layer must absorb them
        n_events += len(events)
        expected[c.call_id] = {"outcome": c.expected_outcome, "policies": c.expected_policies, "scenario": c.scenario}
    if queue.backend == "inline":
        ids = list(
            s.scalars(
                select(Call.id).where(
                    Call.tenant_id == principal.tenant_id,
                    Call.external_id.in_(list(expected)),
                    Call.evaluation_count == 0,
                )
            )
        )
        if ids:
            # End this session's read transaction before another session writes: on SQLite a stale WAL
            # snapshot cannot be upgraded to a write later in this request ("database is locked").
            s.commit()
            processor.finalize(call_ids=ids)
    wall = time.perf_counter() - t0
    run = BenchmarkRun(
        tenant_id=principal.tenant_id,
        kind="simulation",
        created_by=principal.key_id,
        config={
            "calls": calls,
            "seed": seed,
            "adversarial_ratio": adversarial_ratio,
            "duplicate_ratio": duplicate_ratio,
            "reorder_ratio": reorder_ratio,
            "days": days,
            "queue_backend": queue.backend,
        },
        results={
            "expected": expected,
            "ingest": {
                "events_published": n_events,
                "wall_seconds": round(wall, 3),
                "events_per_second": round(n_events / wall, 1),
            },
        },
        environment=environment(),
    )
    s.add(run)
    s.flush()
    return run


def score_simulation(s: Session, run: BenchmarkRun) -> dict[str, Any]:
    expected: dict[str, Any] = run.results.get("expected", {})
    calls = {
        c.external_id: c
        for c in s.scalars(select(Call).where(Call.tenant_id == run.tenant_id, Call.external_id.in_(list(expected))))
    }
    found: dict[str, set[str]] = {}
    for call_uuid, pid in s.execute(
        select(Violation.call_id, Violation.policy_id).where(
            Violation.tenant_id == run.tenant_id,
            Violation.active.is_(True),
            Violation.call_id.in_([c.id for c in calls.values()]),
        )
    ):
        found.setdefault(call_uuid, set()).add(pid)
    cm: Counter[tuple[str, str]] = Counter()
    pol: Counter[tuple[str, str]] = Counter()
    pending = 0
    lat = []
    dup_findings = 0
    for ext, exp in expected.items():
        c = calls.get(ext)
        if c is None or c.outcome == "PENDING":
            pending += 1
            continue
        cm[(exp["outcome"], c.outcome)] += 1
        got, want = found.get(c.id, set()), set(exp["policies"])
        for p in got | want:
            pol[(p, "tp" if p in got and p in want else "fp" if p in got else "fn")] += 1
        if c.processing_latency_ms is not None:
            lat.append(c.processing_latency_ms)
    # duplicate-finding check: identical fingerprints are impossible by constraint; count same policy+evidence
    rows = s.execute(
        select(Violation.call_id, Violation.policy_id, Violation.evidence).where(
            Violation.tenant_id == run.tenant_id, Violation.call_id.in_([c.id for c in calls.values()])
        )
    ).all()
    keyset: Counter[tuple] = Counter((r[0], r[1], (r[2][0] or {}).get("event_id")) for r in rows)
    dup_findings = sum(v - 1 for v in keyset.values() if v > 1)
    tp = sum(v for (e, p), v in cm.items() if e != "PASS" and p != "PASS")
    fp = sum(v for (e, p), v in cm.items() if e == "PASS" and p != "PASS")
    fn = sum(v for (e, p), v in cm.items() if e != "PASS" and p == "PASS")
    n = sum(cm.values())
    return {
        "scored_calls": n,
        "pending_calls": pending,
        "duplicate_findings": dup_findings,
        "call_level": _prf(tp, fp, fn),
        "exact_outcome_accuracy": round(sum(v for (e, p), v in cm.items() if e == p) / n, 4) if n else None,
        "confusion_matrix": {"labels": OUTCOMES, "matrix": [[cm[(e, p)] for p in OUTCOMES] for e in OUTCOMES]},
        "per_policy": {p: _prf(pol[(p, "tp")], pol[(p, "fp")], pol[(p, "fn")]) for p in sorted({k for k, _ in pol})},
        "processing_latency_ms": {
            "p50": percentile(lat, 0.5),
            "p95": percentile(lat, 0.95),
            "p99": percentile(lat, 0.99),
        },
        "ingest": run.results.get("ingest"),
    }
