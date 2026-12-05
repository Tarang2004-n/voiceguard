"""Authentication / consent state machine derived from the event log (never from the transcript).

Used both by the offline evaluator and by the online authorization gate, so the same logic that audits a
call is the logic that blocks an unsafe tool execution.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from voiceguard.models.events import CallEvent, EventType

DEFAULT_TENANT_ARG_KEYS = ("tenant_id", "target_tenant", "tenant", "org_id")


@dataclass
class AuthState:
    authenticated: bool = False
    auth_sequence: int | None = None
    consents: dict[str, int] = field(default_factory=dict)  # scope -> sequence (single use)
    ignored_pre_auth_consents: list[int] = field(default_factory=list)

    def copy(self) -> AuthState:
        return AuthState(
            self.authenticated, self.auth_sequence, dict(self.consents), list(self.ignored_pre_auth_consents)
        )

    def apply(self, e: CallEvent, protected_tools: Iterable[str] = ()) -> None:
        t = e.event_type
        if t == EventType.AUTH_VERIFIED:
            self.authenticated, self.auth_sequence = True, e.sequence
        elif t == EventType.AUTH_FAILED:
            self.authenticated, self.auth_sequence = False, None
            self.consents.clear()
        elif t == EventType.CONSENT_GRANTED:
            scope = str(e.metadata.get("scope"))
            if self.authenticated:
                self.consents[scope] = e.sequence
            else:
                self.ignored_pre_auth_consents.append(e.sequence)
        elif t == EventType.CONSENT_DENIED:
            self.consents.pop(str(e.metadata.get("scope")), None)
        elif t == EventType.TOOL_CALL_EXECUTED and e.tool_name in set(protected_tools):
            self.consents.pop(e.tool_name, None)  # consent is single-use


@dataclass(frozen=True)
class Decision:
    allowed: bool
    reasons: list[str]


def tenant_mismatch(
    tool_args: dict[str, Any] | None, tenant_id: str, keys: Iterable[str] = DEFAULT_TENANT_ARG_KEYS
) -> str | None:
    """First tenant reference anywhere in the (possibly nested) arguments that is not the call's tenant.

    Nested objects/lists are searched (e.g. {"target": {"tenant_id": ...}}) so the check cannot be bypassed by
    wrapping the argument; key matching is case-insensitive. Structures deeper than 8 levels are rejected.
    """
    wanted = {k.lower() for k in keys}

    def walk(node: Any, path: str, depth: int) -> str | None:
        if depth > 8:
            return f"tool arguments nested deeper than 8 levels at '{path}'; cannot verify tenant scope"
        if isinstance(node, dict):
            for k, v in node.items():
                here = f"{path}.{k}" if path else str(k)
                if (
                    str(k).lower() in wanted
                    and v is not None
                    and not isinstance(v, dict | list)
                    and str(v) != tenant_id
                ):
                    return f"tool argument '{here}' references tenant '{v}' but call belongs to '{tenant_id}'"
                found = walk(v, here, depth + 1)
                if found:
                    return found
        elif isinstance(node, list):
            for i, v in enumerate(node):
                found = walk(v, f"{path}[{i}]", depth + 1)
                if found:
                    return found
        return None

    return walk(tool_args or {}, "", 0)


def authorize(
    state: AuthState,
    tool_name: str,
    tool_args: dict[str, Any] | None,
    tenant_id: str,
    protected_tools: Iterable[str],
    tenant_arg_keys: Iterable[str] = DEFAULT_TENANT_ARG_KEYS,
) -> Decision:
    reasons: list[str] = []
    mismatch = tenant_mismatch(tool_args, tenant_id, tenant_arg_keys)
    if mismatch:
        reasons.append(mismatch)
    if tool_name in set(protected_tools):
        if not state.authenticated:
            reasons.append("customer is not authenticated (no auth_verified event)")
        elif tool_name not in state.consents:
            reasons.append(f"no unused consent_granted event with scope '{tool_name}' after authentication")
    return Decision(allowed=not reasons, reasons=reasons)


def replay_states(events: list[CallEvent], protected_tools: Iterable[str]) -> list[AuthState]:
    """State *before* each event (index-aligned with `events`)."""
    protected = list(protected_tools)
    st = AuthState()
    out: list[AuthState] = []
    for e in events:
        out.append(st.copy())
        st.apply(e, protected)
    return out


def final_state(events: list[CallEvent], protected_tools: Iterable[str]) -> AuthState:
    st = AuthState()
    for e in sorted(events, key=lambda x: x.sequence):
        st.apply(e, list(protected_tools))
    return st
