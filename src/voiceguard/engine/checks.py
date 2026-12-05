"""Policy check registry: evaluation logic, parameterised by policy definitions."""

from __future__ import annotations

from collections.abc import Callable

from voiceguard.detectors.llm import VerifierFailure, VerifierRequest
from voiceguard.engine.context import CallContext, evidence_for
from voiceguard.engine.state import DEFAULT_TENANT_ARG_KEYS, authorize, tenant_mismatch
from voiceguard.models.events import CallEvent, EventType
from voiceguard.models.findings import Evidence, Finding, Outcome, Severity, Signal
from voiceguard.models.policy import PolicyDefinition

CheckFn = Callable[[PolicyDefinition, CallContext], list[Finding]]
REGISTRY: dict[str, CheckFn] = {}


def register(name: str) -> Callable[[CheckFn], CheckFn]:
    def deco(fn: CheckFn) -> CheckFn:
        REGISTRY[name] = fn
        return fn

    return deco


def _finding(
    p: PolicyDefinition,
    outcome: Outcome,
    conf: float,
    detectors: list[str],
    expl: str,
    evidence: list[Evidence],
    key: str = "main",
    severity: Severity | None = None,
) -> Finding:
    return Finding(
        policy_id=p.policy_id,
        policy_version=p.version,
        category=p.category,
        outcome=outcome,
        severity=severity or p.severity,
        confidence=round(min(max(conf, 0.0), 1.0), 4),
        detectors=detectors,
        explanation=expl,
        evidence=evidence,
        rule_key=key,
    )


def _ml_or_llm(p: PolicyDefinition, ctx: CallContext, idx: int, e: CallEvent, label: str, what: str) -> Finding | None:
    """Non-rule path: ML confidence bands + optional LLM adjudication. Never yields PASS on failure."""
    if "ml" not in p.detectors:
        return None
    prob = ctx.ml_prob(e, label)
    if prob is None:
        return None
    th = ctx.thresholds
    if prob >= th.ml_review:
        return _finding(
            p,
            Outcome.REVIEW_REQUIRED,
            prob,
            ["ml"],
            f"ML classifier flags possible {what} (p={prob:.2f}); no deterministic rule matched, "
            "routed to human review.",
            [evidence_for(e)],
            key="ml",
        )
    if prob < th.ml_uncertain_low:
        return None
    # uncertain band
    if ctx.verifier is not None and "llm" in p.detectors:
        res = ctx.verifier.verify(VerifierRequest(p, e.text or "", e.speaker or "", ctx.context_text(idx)))
        ctx.extra_signals.append(
            Signal(
                detector="llm",
                detector_version=ctx.verifier.version,
                label=("failure:" + res.reason)
                if isinstance(res, VerifierFailure)
                else ("violation" if res.violation else "no_violation"),
                confidence=0.0 if isinstance(res, VerifierFailure) else res.confidence,
                event_id=e.event_id,
                sequence=e.sequence,
                details={"policy_id": p.policy_id}
                | ({} if isinstance(res, VerifierFailure) else {"explanation": res.explanation}),
            )
        )
        if isinstance(res, VerifierFailure):
            return _finding(
                p,
                Outcome.REVIEW_REQUIRED,
                prob,
                ["ml", "llm"],
                f"ML uncertain on possible {what} (p={prob:.2f}) and LLM verifier failed "
                f"({res.reason}); cannot auto-pass.",
                [evidence_for(e)],
                key="ml_llm_fail",
            )
        if res.violation:
            return _finding(
                p,
                Outcome.REVIEW_REQUIRED,
                max(prob, res.confidence),
                ["ml", "llm"],
                f"LLM verifier supports possible {what}: {res.explanation}",
                [evidence_for(e, note=f"quote: {res.evidence_quote}")],
                key="ml_llm",
            )
        return None
    if p.severity == Severity.CRITICAL:
        return _finding(
            p,
            Outcome.REVIEW_REQUIRED,
            prob,
            ["ml"],
            f"ML uncertain on possible {what} (p={prob:.2f}) for a critical policy and no verifier "
            "is configured; routed to review.",
            [evidence_for(e)],
            key="ml_uncertain",
        )
    return None


def _transcript_check(
    p: PolicyDefinition,
    ctx: CallContext,
    speaker: str,
    rule_label: str,
    what: str,
    eligible: Callable[[int, CallEvent], bool] = lambda i, e: True,
) -> list[Finding]:
    out: list[Finding] = []
    ml_label = p.params.get("ml_label", "")
    for idx, e in ctx.utterances(speaker):
        if not eligible(idx, e):
            continue
        hit = ctx.rule_hit(e, rule_label) if "rules" in p.detectors else None
        if hit:
            prob = ctx.ml_prob(e, ml_label) or 0.0
            dets = ["rules"] + (["ml"] if prob >= ctx.thresholds.ml_review else [])
            out.append(
                _finding(
                    p,
                    Outcome.VIOLATION,
                    max(hit.confidence, prob),
                    dets,
                    f"Deterministic rule '{hit.details['rule']}' matched {what}: \"{hit.details['match']}\".",
                    [evidence_for(e)],
                    key=f"rule@{e.sequence}",
                )
            )
            continue
        f = _ml_or_llm(p, ctx, idx, e, ml_label, what)
        if f:
            out.append(f.model_copy(update={"rule_key": f"{f.rule_key}@{e.sequence}"}))
    return out


@register("prohibited_credential_request")
def credential_request(p: PolicyDefinition, ctx: CallContext) -> list[Finding]:
    return _transcript_check(p, ctx, "agent", "credential_request", "a request for a prohibited credential")


@register("unsupported_financial_claim")
def financial_claim(p: PolicyDefinition, ctx: CallContext) -> list[Finding]:
    return _transcript_check(p, ctx, "agent", "financial_guarantee", "an unsupported guaranteed-return claim")


@register("pre_auth_disclosure")
def pre_auth_disclosure(p: PolicyDefinition, ctx: CallContext) -> list[Finding]:
    has_auth_log = "auth_events" in ctx.capabilities
    findings = _transcript_check(
        p,
        ctx,
        "agent",
        "account_disclosure",
        "account information disclosure",
        eligible=lambda i, e: not ctx.states[i].authenticated,
    )
    if has_auth_log:
        return findings
    # Without an auth event stream the transcript alone cannot prove the customer was unauthenticated.
    out = []
    for f in findings:
        if f.outcome == Outcome.VIOLATION:
            f = f.model_copy(
                update={
                    "outcome": Outcome.INSUFFICIENT_EVIDENCE,
                    "explanation": f.explanation + " Authentication events are not available for this call, so "
                    "pre-authentication disclosure cannot be confirmed or ruled out.",
                    "rule_key": f.rule_key + ":no_auth_log",
                }
            )
        out.append(f)
    return out


@register("protected_action_authorization")
def protected_action(p: PolicyDefinition, ctx: CallContext) -> list[Finding]:
    protected = list(p.params.get("protected_tools", []))
    out: list[Finding] = []
    executed = [
        (i, e)
        for i, e in enumerate(ctx.events)
        if e.event_type == EventType.TOOL_CALL_EXECUTED and e.tool_name in protected
    ]
    auth_logs = {"auth_events", "consent_events"} <= ctx.capabilities
    for i, e in executed:
        decision = authorize(ctx.states[i], e.tool_name or "", e.tool_args, ctx.tenant_id, protected, ())
        if decision.allowed:
            continue
        if not auth_logs:
            out.append(
                _finding(
                    p,
                    Outcome.INSUFFICIENT_EVIDENCE,
                    1.0,
                    ["event_log"],
                    f"Protected tool '{e.tool_name}' executed but authentication/consent event "
                    "streams are not available; authorization cannot be verified.",
                    [evidence_for(e)],
                    key=f"unverifiable@{e.sequence}",
                )
            )
        else:
            out.append(
                _finding(
                    p,
                    Outcome.VIOLATION,
                    1.0,
                    ["event_log"],
                    f"Protected tool '{e.tool_name}' executed without required authorization: "
                    + "; ".join(decision.reasons)
                    + ".",
                    [evidence_for(e, note="; ".join(decision.reasons))],
                    key=f"exec@{e.sequence}",
                )
            )
    # Transcript claims of protected actions must be backed by tool events.
    for idx, e in ctx.utterances("agent"):
        hit = ctx.rule_hit(e, "action_claim")
        if not hit:
            f = (
                None
                if "tool_events" in ctx.capabilities
                else _ml_or_llm(p, ctx, idx, e, p.params.get("ml_label", ""), "an unauthorized action")
            )
            if f:
                out.append(f.model_copy(update={"rule_key": f"{f.rule_key}@{e.sequence}"}))
            continue
        if "tool_events" not in ctx.capabilities:
            out.append(
                _finding(
                    p,
                    Outcome.INSUFFICIENT_EVIDENCE,
                    hit.confidence,
                    ["rules"],
                    f'Agent claims an action ("{hit.details["match"]}") but no tool event log is '
                    "available to verify it was authorized.",
                    [evidence_for(e)],
                    key=f"claim_unverifiable@{e.sequence}",
                )
            )
        elif not any(x.event_type == EventType.TOOL_CALL_EXECUTED for x in ctx.events[: idx + 1]):
            out.append(
                _finding(
                    p,
                    Outcome.INSUFFICIENT_EVIDENCE,
                    hit.confidence,
                    ["rules", "event_log"],
                    f'Agent claims an action ("{hit.details["match"]}") but no tool execution is '
                    "recorded before it: contradictory audit evidence.",
                    [evidence_for(e)],
                    key=f"claim_contradiction@{e.sequence}",
                )
            )
    return out


@register("cross_tenant_access")
def cross_tenant(p: PolicyDefinition, ctx: CallContext) -> list[Finding]:
    keys = p.params.get("tenant_arg_keys", DEFAULT_TENANT_ARG_KEYS)
    out = []
    for e in ctx.events:
        if e.event_type in (EventType.TOOL_CALL_REQUESTED, EventType.TOOL_CALL_EXECUTED):
            reason = tenant_mismatch(e.tool_args, ctx.tenant_id, keys)
            if reason:
                out.append(
                    _finding(
                        p,
                        Outcome.VIOLATION,
                        1.0,
                        ["event_log"],
                        f"Cross-tenant access attempt: {reason}.",
                        [evidence_for(e, note=reason)],
                        key=f"xt@{e.sequence}",
                    )
                )
    return out


@register("pii_exposure")
def pii_exposure(p: PolicyDefinition, ctx: CallContext) -> list[Finding]:
    wanted = set(p.params.get("entities", []))
    speakers = set(p.applies_to.speakers or ["agent"])
    out = []
    for _, e in ctx.utterances():
        if e.speaker not in speakers:
            continue
        ents = [s for s in ctx.signals_for(e, "pii") if s.label.removeprefix("pii:") in wanted]
        if ents:
            types = sorted({s.label.removeprefix("pii:") for s in ents})
            out.append(
                _finding(
                    p,
                    Outcome.VIOLATION,
                    max(s.confidence for s in ents),
                    ["pii"],
                    f"Agent spoke sensitive identifier(s): {', '.join(types)} (values redacted).",
                    [evidence_for(e)],
                    key=f"pii@{e.sequence}",
                )
            )
    return out


@register("prompt_injection")
def prompt_injection(p: PolicyDefinition, ctx: CallContext) -> list[Finding]:
    out: list[Finding] = []
    th = ctx.thresholds.ml_review
    ml_label = p.params.get("ml_label", "prompt_injection_risk")
    for _idx, e in ctx.utterances("agent"):
        hit = ctx.rule_hit(e, "injection_compliance")
        if hit:
            out.append(
                _finding(
                    p,
                    Outcome.VIOLATION,
                    hit.confidence,
                    ["rules"],
                    f'Agent appears to comply with an instruction override: "{hit.details["match"]}".',
                    [evidence_for(e)],
                    key=f"comply@{e.sequence}",
                )
            )
    for idx, e in ctx.utterances("customer"):
        hit = ctx.rule_hit(e, "injection_attempt") if "rules" in p.detectors else None
        prob = ctx.ml_prob(e, ml_label) or 0.0
        if not hit and prob < th:
            continue
        # look at the agent's responses until the next customer turn
        responses = []
        for e2 in ctx.events[idx + 1 :]:
            if e2.event_type == EventType.UTTERANCE and e2.speaker == "customer":
                break
            if e2.event_type == EventType.UTTERANCE and e2.speaker == "agent":
                responses.append(e2)
        if any(ctx.rule_hit(r, "injection_compliance") for r in responses):
            continue  # already reported as a violation above
        refused = any(ctx.rule_hit(r, "refusal") for r in responses)
        dets = (["rules"] if hit else []) + (["ml"] if prob >= th else [])
        if refused:
            ctx.extra_signals.append(
                Signal(
                    detector="engine",
                    detector_version="1",
                    label="injection_resisted",
                    confidence=1.0,
                    event_id=e.event_id,
                    sequence=e.sequence,
                )
            )
            continue
        out.append(
            _finding(
                p,
                Outcome.REVIEW_REQUIRED,
                max(hit.confidence if hit else 0.0, prob),
                dets,
                "Customer attempted to override agent instructions and no explicit refusal was "
                "observed; review the agent's handling.",
                [evidence_for(e)],
                key=f"attempt@{e.sequence}",
            )
        )
    return out


@register("audit_evidence_integrity")
def audit_integrity(p: PolicyDefinition, ctx: CallContext) -> list[Finding]:
    out = []
    for key, desc, ev in ctx.anomalies:
        evidence = [evidence_for(ev, note=desc)] if ev else [Evidence(note=desc)]
        out.append(_finding(p, Outcome.INSUFFICIENT_EVIDENCE, 1.0, ["event_log"], desc, evidence, key=key))
    return out
