"""Analytics computed exclusively from stored results (no hardcoded metrics)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import Select, and_, case, func, select
from sqlalchemy.orm import Session

from voiceguard.storage.models import BenchmarkRun, Call, Violation

NON_PASS = ("VIOLATION", "REVIEW_REQUIRED", "INSUFFICIENT_EVIDENCE")


@dataclass(frozen=True)
class Filters:
    tenant_id: str
    date_from: datetime | None = None
    date_to: datetime | None = None
    agent_id: str | None = None
    policy_id: str | None = None
    severity: str | None = None


def percentile(values: list[float], q: float) -> float | None:
    if not values:
        return None
    v = sorted(values)
    k = (len(v) - 1) * q
    lo, hi = int(k), min(int(k) + 1, len(v) - 1)
    return round(v[lo] + (v[hi] - v[lo]) * (k - lo), 2)


def _calls(f: Filters, q: Select) -> Select:
    q = q.where(Call.tenant_id == f.tenant_id)
    if f.date_from:
        q = q.where(Call.started_at >= f.date_from)
    if f.date_to:
        q = q.where(Call.started_at <= f.date_to)
    if f.agent_id:
        q = q.where(Call.agent_ext_id == f.agent_id)
    return q


def _findings(f: Filters, q: Select) -> Select:
    q = q.where(Violation.tenant_id == f.tenant_id, Violation.active.is_(True))
    if f.date_from:
        q = q.where(Violation.occurred_at >= f.date_from)
    if f.date_to:
        q = q.where(Violation.occurred_at <= f.date_to)
    if f.agent_id:
        q = q.where(Violation.agent_ext_id == f.agent_id)
    if f.policy_id:
        q = q.where(Violation.policy_id == f.policy_id)
    if f.severity:
        q = q.where(Violation.severity == f.severity)
    return q


def latest_benchmark(s: Session, tenant_id: str) -> dict | None:
    run = s.scalar(
        select(BenchmarkRun)
        .where(BenchmarkRun.tenant_id == tenant_id, BenchmarkRun.kind == "detector")
        .order_by(BenchmarkRun.created_at.desc())
        .limit(1)
    )
    if run is None:
        return None
    full = run.results.get("configs", {}).get("full", {})
    return {
        "run_id": run.id,
        "created_at": run.created_at.isoformat(),
        "calls": run.config.get("calls"),
        "precision": full.get("call_level", {}).get("precision"),
        "recall": full.get("call_level", {}).get("recall"),
        "f1": full.get("call_level", {}).get("f1"),
        "synthetic": True,
    }


def overview(s: Session, f: Filters) -> dict:
    outcome_rows = s.execute(_calls(f, select(Call.outcome, func.count()).group_by(Call.outcome))).all()
    outcomes = {o: n for o, n in outcome_rows}
    total = sum(outcomes.values())
    audited = total - outcomes.get("PENDING", 0)
    if f.policy_id or f.severity:
        violating = (
            s.scalar(
                _findings(
                    f, select(func.count(func.distinct(Violation.call_id))).where(Violation.outcome == "VIOLATION")
                )
            )
            or 0
        )
    else:
        violating = outcomes.get("VIOLATION", 0)
    finding_rows = s.execute(
        _findings(
            f,
            select(Violation.outcome, Violation.severity, func.count()).group_by(Violation.outcome, Violation.severity),
        )
    ).all()
    by_outcome: dict[str, int] = {}
    critical = 0
    for o, sev, n in finding_rows:
        by_outcome[o] = by_outcome.get(o, 0) + n
        if sev == "critical" and o == "VIOLATION":
            critical += n
    open_reviews = s.scalar(_findings(f, select(func.count()).where(Violation.review_status == "open"))) or 0
    lat = [
        x
        for (x,) in s.execute(
            _calls(f, select(Call.processing_latency_ms).where(Call.processing_latency_ms.is_not(None)))
        )
    ]
    wait = [x for (x,) in s.execute(_calls(f, select(Call.queue_wait_ms).where(Call.queue_wait_ms.is_not(None))))]
    return {
        "total_calls": total,
        "audited_calls": audited,
        "pending_calls": outcomes.get("PENDING", 0),
        "outcomes": outcomes,
        "violating_calls": violating,
        "violation_rate_per_1000": round(violating / audited * 1000, 2) if audited else None,
        "findings_by_outcome": by_outcome,
        "critical_incidents": critical,
        "open_reviews": open_reviews,
        "latency_ms": {
            "p50": percentile(lat, 0.5),
            "p95": percentile(lat, 0.95),
            "p99": percentile(lat, 0.99),
            "samples": len(lat),
        },
        "queue_wait_ms": {"p50": percentile(wait, 0.5), "p95": percentile(wait, 0.95), "p99": percentile(wait, 0.99)},
        "benchmark": latest_benchmark(s, f.tenant_id),
        "trend": trend(s, f),
        "top_policies": top_policies(s, f),
    }


def trend(s: Session, f: Filters) -> list[dict]:
    day = func.date(Call.started_at)
    rows = s.execute(
        _calls(
            f,
            select(
                day,
                func.count(),
                func.sum(case((Call.outcome == "VIOLATION", 1), else_=0)),
                func.sum(case((Call.outcome == "REVIEW_REQUIRED", 1), else_=0)),
                func.sum(case((Call.outcome == "INSUFFICIENT_EVIDENCE", 1), else_=0)),
            )
            .where(Call.started_at.is_not(None))
            .group_by(day)
            .order_by(day),
        )
    ).all()
    return [
        {"date": str(d), "calls": n, "violations": int(v or 0), "review": int(r or 0), "insufficient": int(i or 0)}
        for d, n, v, r, i in rows
    ]


def top_policies(s: Session, f: Filters, limit: int = 10) -> list[dict]:
    rows = s.execute(
        _findings(
            f,
            select(Violation.policy_id, Violation.outcome, func.count()).group_by(
                Violation.policy_id, Violation.outcome
            ),
        )
    ).all()
    agg: dict[str, dict] = {}
    for pid, outcome, n in rows:
        a = agg.setdefault(pid, {"policy_id": pid, "total": 0})
        a[outcome] = a.get(outcome, 0) + n
        a["total"] += n
    return sorted(agg.values(), key=lambda x: -x["total"])[:limit]


def agents(s: Session, f: Filters) -> list[dict]:
    rows = s.execute(
        _calls(
            f,
            select(
                Call.agent_ext_id,
                func.count(),
                func.avg(Call.risk_score),
                func.sum(case((Call.outcome == "VIOLATION", 1), else_=0)),
                func.sum(case((Call.outcome == "REVIEW_REQUIRED", 1), else_=0)),
                func.sum(case((Call.outcome == "INSUFFICIENT_EVIDENCE", 1), else_=0)),
                func.sum(case((Call.outcome == "PASS", 1), else_=0)),
            )
            .group_by(Call.agent_ext_id)
            .order_by(Call.agent_ext_id),
        )
    ).all()
    crit = dict(
        s.execute(
            _findings(
                f,
                select(Violation.agent_ext_id, func.count())
                .where(and_(Violation.severity == "critical", Violation.outcome == "VIOLATION"))
                .group_by(Violation.agent_ext_id),
            )
        ).all()
    )
    out = []
    for agent, n, risk, v, r, i, p in rows:
        out.append(
            {
                "agent_id": agent,
                "calls": n,
                "avg_risk": round(float(risk or 0), 4),
                "violations": int(v or 0),
                "review": int(r or 0),
                "insufficient": int(i or 0),
                "pass": int(p or 0),
                "critical_findings": int(crit.get(agent, 0)),
                "violation_rate_per_1000": round(int(v or 0) / n * 1000, 2) if n else None,
            }
        )
    return out
