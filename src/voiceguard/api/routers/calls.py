from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from voiceguard.api.deps import Container, container, db, require
from voiceguard.config import ApiPrincipal
from voiceguard.ingestion.service import IngestResult, TenantMismatchError, ingest
from voiceguard.models.events import BatchUpload, EventIn
from voiceguard.services import evaluation_service
from voiceguard.storage.models import Call, CallEventRow, Detection, Violation

router = APIRouter(prefix="/api/v1/calls", tags=["calls"])


def _ingest(c: Container, p: ApiPrincipal, events: list[EventIn]) -> IngestResult:
    try:
        res = ingest(c.queue, p, events)
    except TenantMismatchError as exc:
        raise HTTPException(status.HTTP_403_FORBIDDEN, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(exc)) from exc
    c.counters["events_accepted"] += res.accepted
    c.counters["events_duplicate"] += res.duplicates
    return res


def _finalize_inline(c: Container, tenant_id: str, call_ext_ids: list[str], s: Session) -> None:
    if c.queue.backend != "inline":
        return
    ids = list(
        s.scalars(
            select(Call.id).where(
                Call.tenant_id == tenant_id,
                Call.external_id.in_(call_ext_ids),
                Call.ended.is_(True),
                Call.evaluation_count == 0,
            )
        )
    )
    if ids:
        # End this session's read transaction before another session writes: on SQLite a stale WAL
        # snapshot cannot be upgraded to a write later in this request ("database is locked").
        s.commit()
        c.processor.finalize(call_ids=ids)


@router.post("/events", status_code=status.HTTP_202_ACCEPTED)
def post_event(event: EventIn, p: ApiPrincipal = Depends(require("ingest")), c: Container = Depends(container)) -> dict:
    """Ingest one event. Retries are safe: identical events are de-duplicated by event_id."""
    r = _ingest(c, p, [event])
    return {"accepted": r.accepted, "duplicates": r.duplicates, "event_ids": r.event_ids, "backend": r.backend}


@router.post("/batch", status_code=status.HTTP_202_ACCEPTED)
def post_batch(
    batch: BatchUpload,
    p: ApiPrincipal = Depends(require("ingest")),
    c: Container = Depends(container),
    s: Session = Depends(db),
) -> dict:
    """Upload complete calls. In inline mode calls are evaluated before the response returns."""
    events = [e for call in batch.calls for e in call.events]
    r = _ingest(c, p, events)
    _finalize_inline(c, p.tenant_id, r.calls, s)
    return {"accepted": r.accepted, "duplicates": r.duplicates, "calls": r.calls, "backend": r.backend}


def _call_summary(call: Call) -> dict:
    return {
        "id": call.id,
        "call_id": call.external_id,
        "tenant_id": call.tenant_id,
        "agent_id": call.agent_ext_id,
        "started_at": call.started_at,
        "ended_at": call.ended_at,
        "outcome": call.outcome,
        "risk_score": call.risk_score,
        "event_count": call.event_count,
        "evaluation_count": call.evaluation_count,
        "evaluated_at": call.evaluated_at,
    }


@router.get("")
def list_calls(
    p: ApiPrincipal = Depends(require("viewer")),
    s: Session = Depends(db),
    page: int = Query(1, ge=1),
    page_size: int = Query(25, ge=1, le=200),
    outcome: str | None = None,
    agent_id: str | None = None,
    q: str | None = Query(None, max_length=100),
    date_from: datetime | None = None,
    date_to: datetime | None = None,
) -> dict:
    base = select(Call).where(Call.tenant_id == p.tenant_id)
    if outcome:
        base = base.where(Call.outcome == outcome)
    if agent_id:
        base = base.where(Call.agent_ext_id == agent_id)
    if q:
        base = base.where(or_(Call.external_id.contains(q), Call.agent_ext_id.contains(q)))
    if date_from:
        base = base.where(Call.started_at >= date_from)
    if date_to:
        base = base.where(Call.started_at <= date_to)
    total = s.scalar(select(func.count()).select_from(base.subquery())) or 0
    rows = s.scalars(
        base.order_by(Call.started_at.desc().nulls_last(), Call.id).offset((page - 1) * page_size).limit(page_size)
    ).all()
    agents = sorted(s.scalars(select(Call.agent_ext_id).where(Call.tenant_id == p.tenant_id).distinct()))
    return {
        "items": [_call_summary(c) for c in rows],
        "total": total,
        "page": page,
        "page_size": page_size,
        "agents": agents,
    }


def _get_call(s: Session, tenant_id: str, ident: str) -> Call:
    call = s.scalar(select(Call).where(Call.tenant_id == tenant_id, or_(Call.id == ident, Call.external_id == ident)))
    if call is None:  # 404 (not 403) for other tenants' calls: do not leak existence
        raise HTTPException(status.HTTP_404_NOT_FOUND, "call not found")
    return call


@router.get("/{ident}")
def get_call(ident: str, p: ApiPrincipal = Depends(require("viewer")), s: Session = Depends(db)) -> dict:
    call = _get_call(s, p.tenant_id, ident)
    events = s.scalars(
        select(CallEventRow)
        .where(CallEventRow.call_id == call.id)
        .order_by(CallEventRow.sequence, CallEventRow.occurred_at)
    ).all()
    findings = s.scalars(select(Violation).where(Violation.call_id == call.id).order_by(Violation.created_at)).all()
    dets = s.scalars(
        select(Detection).where(Detection.call_id == call.id, Detection.evaluation_seq == call.evaluation_count)
    ).all()
    return _call_summary(call) | {
        "policy_versions": call.policy_versions,
        "model_version": call.model_version,
        "config_digest": call.config_digest,
        "processing_latency_ms": call.processing_latency_ms,
        "events": [
            {
                "event_id": e.event_id,
                "sequence": e.sequence,
                "event_type": e.event_type,
                "speaker": e.speaker,
                "timestamp": e.occurred_at,
                "text": e.text_redacted,
                "tool_name": e.payload.get("tool_name"),
                "metadata": {k: v for k, v in (e.payload.get("metadata") or {}).items() if k != "raw"},
            }
            for e in events
        ],
        "findings": [
            {
                "id": v.id,
                "policy_id": v.policy_id,
                "policy_version": v.policy_version,
                "outcome": v.outcome,
                "severity": v.severity,
                "confidence": v.confidence,
                "detectors": v.detectors,
                "explanation": v.explanation,
                "evidence": v.evidence,
                "active": v.active,
                "review_status": v.review_status,
            }
            for v in findings
        ],
        "detections": [
            {
                "detector": d.detector,
                "label": d.label,
                "confidence": d.confidence,
                "sequence": d.sequence,
                "detector_version": d.detector_version,
            }
            for d in dets
            if d.label not in ("safe",)
        ],
    }


class ReplayIn(BaseModel):
    policy_versions: dict[str, int] | None = None


@router.post("/{ident}/replay")
def replay_call(
    ident: str, body: ReplayIn, p: ApiPrincipal = Depends(require("reviewer")), s: Session = Depends(db)
) -> dict:
    """Re-evaluate against explicit (historical) policy versions. Never modifies stored findings."""
    call = _get_call(s, p.tenant_id, ident)
    try:
        r = evaluation_service.replay(s, call, body.policy_versions)
    except KeyError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(exc)) from exc
    return {
        "call_id": call.external_id,
        "stored_outcome": call.outcome,
        "replay_outcome": r.outcome,
        "policy_versions": r.policy_versions,
        "config_digest": r.config_digest,
        "findings": [f.model_dump(mode="json") for f in r.findings],
        "persisted": False,
    }
