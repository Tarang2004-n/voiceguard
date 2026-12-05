"""Run the evaluator for a stored call and persist results transactionally."""

from __future__ import annotations

from collections.abc import Callable, Sequence

from sqlalchemy import select
from sqlalchemy.orm import Session

from voiceguard.engine.evaluator import Evaluator
from voiceguard.engine.factory import build_evaluator
from voiceguard.models.events import CallEvent
from voiceguard.models.findings import EvaluationResult
from voiceguard.models.policy import PolicyDefinition
from voiceguard.services import audit_log, policy_service
from voiceguard.storage.models import Call, CallEventRow, Detection, Violation, utcnow

_cache: dict[tuple, Evaluator] = {}
EvaluatorProvider = Callable[[Sequence[PolicyDefinition]], Evaluator]


def cached_evaluator(policies: Sequence[PolicyDefinition]) -> Evaluator:
    key = tuple((p.policy_id, p.version, p.content_hash()) for p in policies)
    if key not in _cache:
        _cache.clear()
        _cache[key] = build_evaluator(policies)
    return _cache[key]


def load_events(session: Session, call: Call) -> list[CallEvent]:
    rows = session.scalars(
        select(CallEventRow).where(CallEventRow.call_id == call.id, CallEventRow.tenant_id == call.tenant_id)
    ).all()
    return [CallEvent.model_validate(r.payload) for r in rows]


def evaluate_and_store(
    session: Session, call: Call, provider: EvaluatorProvider = cached_evaluator, queue_wait_ms: float | None = None
) -> EvaluationResult:
    """Evaluate the call with the currently active policy versions and persist (caller owns the transaction)."""
    policies = policy_service.active_definitions(session)
    evaluator = provider(policies)
    result = evaluator.evaluate(call.tenant_id, call.external_id, load_events(session, call))
    seq = call.evaluation_count + 1

    for s in result.signals:
        session.add(
            Detection(
                tenant_id=call.tenant_id,
                call_id=call.id,
                evaluation_seq=seq,
                detector=s.detector,
                detector_version=s.detector_version,
                label=s.label,
                confidence=s.confidence,
                event_id=s.event_id,
                sequence=s.sequence,
                details=s.details,
            )
        )

    existing = {
        v.fingerprint: v
        for v in session.scalars(
            select(Violation).where(Violation.call_id == call.id, Violation.tenant_id == call.tenant_id)
        )
    }
    current: set[str] = set()
    for f in result.findings:
        fp = f.fingerprint(call.tenant_id, call.external_id)
        current.add(fp)
        if fp in existing:
            if not existing[fp].active:
                existing[fp].active = True
            continue
        session.add(
            Violation(
                tenant_id=call.tenant_id,
                call_id=call.id,
                agent_ext_id=call.agent_ext_id,
                fingerprint=fp,
                policy_id=f.policy_id,
                policy_version=f.policy_version,
                category=f.category,
                outcome=f.outcome,
                severity=f.severity,
                confidence=f.confidence,
                detectors=f.detectors,
                explanation=f.explanation,
                evidence=[e.model_dump(mode="json") for e in f.evidence],
                model_version=result.model_version,
                config_digest=result.config_digest,
                evaluation_seq=seq,
                occurred_at=f.evidence[0].timestamp or call.started_at,
            )
        )
    resolved = [v for fp, v in existing.items() if fp not in current and v.active]
    for v in resolved:
        # Late evidence (e.g. a missing event arrived) resolved this finding. It is kept, flagged inactive,
        # and the change is audited — never silently deleted.
        v.active = False
    if resolved:
        audit_log.append(
            session,
            call.tenant_id,
            "system:evaluator",
            "finding.resolved_by_new_evidence",
            "call",
            call.id,
            {"fingerprints": [v.fingerprint for v in resolved], "evaluation_seq": seq},
        )

    now = utcnow()
    call.outcome, call.risk_score = result.outcome.value, result.risk_score
    call.evaluation_count, call.evaluated_at = seq, now
    call.policy_versions, call.model_version = result.policy_versions, result.model_version
    call.config_digest = result.config_digest
    if call.last_ingested_at:
        last = (
            call.last_ingested_at if call.last_ingested_at.tzinfo else call.last_ingested_at.replace(tzinfo=now.tzinfo)
        )
        call.processing_latency_ms = max(0.0, (now - last).total_seconds() * 1000)
    if queue_wait_ms is not None:
        call.queue_wait_ms = queue_wait_ms
    session.flush()
    return result


def replay(session: Session, call: Call, versions: dict[str, int] | None = None) -> EvaluationResult:
    """Re-evaluate a call against explicit (possibly historical) policy versions. Read-only."""
    if versions:
        pols = []
        for pid, ver in versions.items():
            d = policy_service.get_definition(session, pid, ver)
            if d is None:
                raise KeyError(f"{pid} v{ver} not found")
            pols.append(d)
    else:
        pols = [
            d
            for pid, ver in (call.policy_versions or {}).items()
            if (d := policy_service.get_definition(session, pid, int(ver))) is not None
        ]
    return build_evaluator(pols).evaluate(call.tenant_id, call.external_id, load_events(session, call))
