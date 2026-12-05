from __future__ import annotations

from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

from voiceguard.api.deps import db, require
from voiceguard.config import ApiPrincipal
from voiceguard.services import audit_log
from voiceguard.storage.models import Call, CallEventRow, Review, Violation

router = APIRouter(prefix="/api/v1/violations", tags=["violations"])
DECISION_STATUS = {
    "confirmed": "confirmed",
    "false_positive": "false_positive",
    "needs_investigation": "needs_investigation",
}


def _summary(v: Violation, call_ext: str | None = None) -> dict:
    return {
        "id": v.id,
        "call_id": call_ext,
        "call_uuid": v.call_id,
        "agent_id": v.agent_ext_id,
        "policy_id": v.policy_id,
        "policy_version": v.policy_version,
        "category": v.category,
        "outcome": v.outcome,
        "severity": v.severity,
        "confidence": v.confidence,
        "detectors": v.detectors,
        "explanation": v.explanation,
        "evidence": v.evidence,
        "review_status": v.review_status,
        "active": v.active,
        "occurred_at": v.occurred_at,
        "created_at": v.created_at,
        "model_version": v.model_version,
        "config_digest": v.config_digest,
    }


@router.get("")
def list_violations(
    p: ApiPrincipal = Depends(require("viewer")),
    s: Session = Depends(db),
    page: int = Query(1, ge=1),
    page_size: int = Query(25, ge=1, le=200),
    outcome: str | None = None,
    severity: str | None = None,
    policy_id: str | None = None,
    agent_id: str | None = None,
    review_status: str | None = None,
    include_inactive: bool = False,
    date_from: datetime | None = None,
    date_to: datetime | None = None,
) -> dict:
    q = (
        select(Violation, Call.external_id)
        .join(Call, Call.id == Violation.call_id)
        .where(Violation.tenant_id == p.tenant_id)
    )
    for col, val in (
        (Violation.outcome, outcome),
        (Violation.severity, severity),
        (Violation.policy_id, policy_id),
        (Violation.agent_ext_id, agent_id),
        (Violation.review_status, review_status),
    ):
        if val:
            q = q.where(col == val)
    if not include_inactive:
        q = q.where(Violation.active.is_(True))
    if date_from:
        q = q.where(Violation.occurred_at >= date_from)
    if date_to:
        q = q.where(Violation.occurred_at <= date_to)
    total = s.scalar(select(func.count()).select_from(q.subquery())) or 0
    sev_order = case({"critical": 0, "high": 1, "medium": 2, "low": 3}, value=Violation.severity, else_=9)
    rows = s.execute(
        q.order_by(sev_order, Violation.created_at.desc()).offset((page - 1) * page_size).limit(page_size)
    ).all()
    return {"items": [_summary(v, ext) for v, ext in rows], "total": total, "page": page, "page_size": page_size}


def _get(s: Session, tenant: str, vid: str) -> Violation:
    v = s.scalar(select(Violation).where(Violation.id == vid, Violation.tenant_id == tenant))
    if v is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "violation not found")
    return v


@router.get("/{vid}")
def get_violation(vid: str, p: ApiPrincipal = Depends(require("viewer")), s: Session = Depends(db)) -> dict:
    v = _get(s, p.tenant_id, vid)
    call = s.get(Call, v.call_id)
    ids = {e.get("event_id") for e in v.evidence if e.get("event_id")}
    seqs = sorted({e.get("sequence") for e in v.evidence if e.get("sequence") is not None})
    lo, hi = (seqs[0] - 4, seqs[-1] + 4) if seqs else (0, 12)
    ctx = s.scalars(
        select(CallEventRow)
        .where(CallEventRow.call_id == v.call_id, CallEventRow.sequence >= lo, CallEventRow.sequence <= hi)
        .order_by(CallEventRow.sequence)
    ).all()
    return _summary(v, call.external_id if call else None) | {
        "reviews": [
            {"id": r.id, "reviewer": r.reviewer, "decision": r.decision, "notes": r.notes, "created_at": r.created_at}
            for r in v.reviews
        ],
        "context": [
            {
                "event_id": e.event_id,
                "sequence": e.sequence,
                "event_type": e.event_type,
                "speaker": e.speaker,
                "timestamp": e.occurred_at,
                "text": e.text_redacted,
                "tool_name": e.payload.get("tool_name"),
                "is_evidence": e.event_id in ids,
            }
            for e in ctx
        ],
    }


class ReviewIn(BaseModel):
    decision: Literal["confirmed", "false_positive", "needs_investigation"]
    notes: str | None = Field(default=None, max_length=4000)


@router.post("/{vid}/review", status_code=status.HTTP_201_CREATED)
def review(vid: str, body: ReviewIn, p: ApiPrincipal = Depends(require("reviewer")), s: Session = Depends(db)) -> dict:
    v = _get(s, p.tenant_id, vid)
    r = Review(tenant_id=p.tenant_id, violation_id=v.id, reviewer=p.key_id, decision=body.decision, notes=body.notes)
    s.add(r)
    previous = v.review_status
    v.review_status = DECISION_STATUS[body.decision]
    s.flush()
    audit_log.append(
        s,
        p.tenant_id,
        p.key_id,
        "review.recorded",
        "violation",
        v.id,
        {"decision": body.decision, "previous_status": previous, "review_id": r.id},
    )
    return {
        "id": r.id,
        "violation_id": v.id,
        "decision": r.decision,
        "review_status": v.review_status,
        "reviewer": r.reviewer,
        "created_at": r.created_at,
    }
