from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from voiceguard.api.deps import Container, container, db, require
from voiceguard.config import ApiPrincipal
from voiceguard.services import analytics

router = APIRouter(prefix="/api/v1/metrics", tags=["metrics"])


def _filters(
    p: ApiPrincipal,
    date_from: datetime | None,
    date_to: datetime | None,
    agent_id: str | None,
    policy_id: str | None,
    severity: str | None,
) -> analytics.Filters:
    return analytics.Filters(p.tenant_id, date_from, date_to, agent_id or None, policy_id or None, severity or None)


@router.get("/overview")
def overview(
    p: ApiPrincipal = Depends(require("viewer")),
    s: Session = Depends(db),
    date_from: datetime | None = None,
    date_to: datetime | None = None,
    agent_id: str | None = None,
    policy_id: str | None = None,
    severity: str | None = None,
) -> dict:
    return analytics.overview(s, _filters(p, date_from, date_to, agent_id, policy_id, severity))


@router.get("/agents")
def agents(
    p: ApiPrincipal = Depends(require("viewer")),
    s: Session = Depends(db),
    date_from: datetime | None = None,
    date_to: datetime | None = None,
    agent_id: str | None = None,
    policy_id: str | None = None,
    severity: str | None = None,
) -> dict:
    return {"items": analytics.agents(s, _filters(p, date_from, date_to, agent_id, policy_id, severity))}


@router.get("/runtime")
def runtime(_: ApiPrincipal = Depends(require("viewer")), c: Container = Depends(container)) -> dict:
    st = c.processor.stats
    return {
        "queue_backend": c.queue.backend,
        "queue": c.queue.depth(),
        "counters": dict(c.counters),
        "processor": {
            "stored": st.stored,
            "duplicates": st.duplicates,
            "evaluations": st.evaluations,
            "failures": st.failures,
            "eval_p95_ms": analytics.percentile(st.latencies_ms[-5000:], 0.95),
        },
    }
