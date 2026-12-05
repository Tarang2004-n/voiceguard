"""Pre-execution authorization gate for tool calls (fail-closed)."""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from voiceguard.engine.state import DEFAULT_TENANT_ARG_KEYS, Decision, authorize, final_state
from voiceguard.models.events import CallEvent
from voiceguard.services import audit_log, policy_service
from voiceguard.storage.models import Call, CallEventRow


def authorize_tool(
    session: Session,
    tenant_id: str,
    call_external_id: str,
    tool_name: str,
    tool_args: dict[str, Any] | None,
    actor: str,
) -> Decision:
    policies = policy_service.active_definitions(session)
    protected = sorted({t for p in policies for t in p.params.get("protected_tools", [])})
    keys = next(
        (p.params.get("tenant_arg_keys") for p in policies if p.check == "cross_tenant_access"), DEFAULT_TENANT_ARG_KEYS
    )
    call = session.scalar(select(Call).where(Call.tenant_id == tenant_id, Call.external_id == call_external_id))
    if call is None:
        decision = Decision(False, ["unknown call: no authorization evidence has been recorded (fail-closed)"])
    else:
        rows = session.scalars(select(CallEventRow).where(CallEventRow.call_id == call.id)).all()
        events = [CallEvent.model_validate(r.payload) for r in rows]
        decision = authorize(final_state(events, protected), tool_name, tool_args, tenant_id, protected, keys)
    audit_log.append(
        session,
        tenant_id,
        actor,
        "gate.allow" if decision.allowed else "gate.deny",
        "call",
        call_external_id,
        {"tool": tool_name, "reasons": decision.reasons},
    )
    return decision
