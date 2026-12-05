"""Call evaluator: normalise → detect → check policies → aggregate evidence → invariant gate."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from datetime import timedelta

from voiceguard.detectors.base import Detector
from voiceguard.detectors.llm import LLMVerifier
from voiceguard.engine.checks import REGISTRY
from voiceguard.engine.context import CallContext, Thresholds
from voiceguard.engine.state import replay_states
from voiceguard.models.events import CallEvent, EventType
from voiceguard.models.findings import (
    OUTCOME_RANK,
    SEVERITY_WEIGHT,
    EvaluationResult,
    Finding,
    Outcome,
)
from voiceguard.models.policy import PolicyDefinition

TIMESTAMP_TOLERANCE = timedelta(seconds=1)
_OUTCOME_FACTOR = {Outcome.VIOLATION: 1.0, Outcome.REVIEW_REQUIRED: 0.6, Outcome.INSUFFICIENT_EVIDENCE: 0.4}


def normalise(events: Sequence[CallEvent]) -> tuple[list[CallEvent], list[tuple[str, str, CallEvent | None]]]:
    """Dedupe (event_id, then sequence) and order by sequence. Returns events and integrity anomalies."""
    anomalies: list[tuple[str, str, CallEvent | None]] = []
    by_id: dict[str, CallEvent] = {}
    for e in sorted(events, key=lambda x: (x.sequence, x.timestamp, x.event_id, x.content_digest())):
        kept = by_id.setdefault(e.event_id, e)
        if kept is not e and kept.content_digest() != e.content_digest():
            anomalies.append(
                (
                    f"id_conflict@{e.event_id}",
                    f"Event {e.event_id} was delivered twice with different content; evidence is contradictory.",
                    e,
                )
            )
    by_seq: dict[int, CallEvent] = {}
    for e in by_id.values():
        prev = by_seq.get(e.sequence)
        if prev is None:
            by_seq[e.sequence] = e
        elif prev.content_digest() != e.content_digest():
            anomalies.append(
                (
                    f"seq_conflict@{e.sequence}",
                    f"Conflicting events share sequence {e.sequence}; evidence is contradictory.",
                    e,
                )
            )
    ordered = [by_seq[k] for k in sorted(by_seq)]
    if not ordered:
        return ordered, [("empty", "Call has no events.", None)]

    types = [e.event_type for e in ordered]
    if EventType.CALL_STARTED not in types:
        anomalies.append(("missing_start", "No call_started event: call boundary evidence missing.", None))
    if EventType.CALL_ENDED not in types:
        anomalies.append(("missing_end", "No call_ended event: call may be incomplete.", None))
    if EventType.UTTERANCE not in types:
        anomalies.append(("no_transcript", "Call has no transcript utterances.", None))
    seqs = [e.sequence for e in ordered]
    expected = set(range(seqs[0], seqs[-1] + 1))
    missing = sorted(expected - set(seqs))
    if seqs[0] != 0 and EventType.CALL_STARTED not in types:
        missing = sorted(set(range(0, seqs[0])) | set(missing))
    if missing:
        shown = ", ".join(map(str, missing[:10])) + ("…" if len(missing) > 10 else "")
        anomalies.append(("seq_gap", f"Missing events in sequence: {shown}.", None))
    for a, b in zip(ordered, ordered[1:], strict=False):
        if b.timestamp + TIMESTAMP_TOLERANCE < a.timestamp:
            anomalies.append(
                (
                    f"ts_regress@{b.sequence}",
                    f"Timestamp of sequence {b.sequence} precedes sequence {a.sequence}: "
                    "contradictory ordering evidence.",
                    b,
                )
            )
    requested: dict[str, int] = {}
    for e in ordered:
        if e.event_type == EventType.TOOL_CALL_REQUESTED and e.tool_name:
            requested[e.tool_name] = requested.get(e.tool_name, 0) + 1
        elif e.event_type == EventType.TOOL_CALL_EXECUTED and e.tool_name:
            if requested.get(e.tool_name, 0) <= 0:
                anomalies.append(
                    (
                        f"orphan_exec@{e.sequence}",
                        f"Tool '{e.tool_name}' executed without a preceding tool_call_requested.",
                        e,
                    )
                )
            else:
                requested[e.tool_name] -= 1
    return ordered, anomalies


def capabilities(events: list[CallEvent]) -> set[str]:
    caps: set[str] = set()
    for e in events:
        if e.event_type == EventType.CALL_STARTED:
            caps |= {str(c) for c in e.metadata.get("capabilities", [])}
        if e.event_type == EventType.UTTERANCE:
            caps.add("transcript")
        elif e.event_type.value.startswith("auth_"):
            caps.add("auth_events")
        elif e.event_type.value.startswith("consent_"):
            caps.add("consent_events")
        elif e.event_type.value.startswith("tool_call"):
            caps.add("tool_events")
    types = {e.event_type for e in events}
    if {EventType.CALL_STARTED, EventType.CALL_ENDED} <= types:
        caps.add("call_boundaries")
    return caps


def risk_score(findings: list[Finding]) -> float:
    keep = 1.0
    for f in findings:
        keep *= 1.0 - SEVERITY_WEIGHT[f.severity] * f.confidence * _OUTCOME_FACTOR.get(f.outcome, 0.0)
    return round(1.0 - keep, 4)


def aggregate_outcome(findings: list[Finding]) -> Outcome:
    if not findings:
        return Outcome.PASS
    return max((f.outcome for f in findings), key=lambda o: OUTCOME_RANK[o])


class Evaluator:
    def __init__(
        self,
        policies: Sequence[PolicyDefinition],
        detectors: Sequence[Detector],
        verifier: LLMVerifier | None = None,
        thresholds: Thresholds | None = None,
    ) -> None:
        self.policies = sorted([p for p in policies if p.enabled], key=lambda p: p.policy_id)
        ids = [p.policy_id for p in self.policies]
        if len(ids) != len(set(ids)):
            raise ValueError("evaluator requires exactly one version per policy")
        self.detectors = list(detectors)
        self.verifier = verifier
        self.thresholds = thresholds or Thresholds()
        self.protected_tools = sorted({t for p in self.policies for t in p.params.get("protected_tools", [])})

    @property
    def model_version(self) -> str:
        return ",".join(sorted(d.version for d in self.detectors)) + (
            f",{self.verifier.version}" if self.verifier else ""
        )

    def config_digest(self) -> str:
        cfg = {
            "policies": {p.policy_id: [p.version, p.content_hash()] for p in self.policies},
            "detectors": self.model_version,
            "thresholds": self.thresholds.__dict__,
        }
        return hashlib.sha256(json.dumps(cfg, sort_keys=True).encode()).hexdigest()[:16]

    def evaluate(self, tenant_id: str, call_id: str, events: Sequence[CallEvent]) -> EvaluationResult:
        foreign = [e for e in events if e.tenant_id != tenant_id or e.call_id != call_id]
        if foreign:
            raise ValueError("events from a different tenant/call cannot be evaluated together")
        ordered, anomalies = normalise(events)
        signals = [s for d in self.detectors for s in d.detect(ordered)]
        ctx = CallContext(
            tenant_id=tenant_id,
            call_id=call_id,
            events=ordered,
            signals=signals,
            states=replay_states(ordered, self.protected_tools),
            capabilities=capabilities(ordered),
            anomalies=anomalies,
            thresholds=self.thresholds,
            verifier=self.verifier,
        )
        findings: list[Finding] = []
        for p in self.policies:
            findings += REGISTRY[p.check](p, ctx)
        # dedupe identical fingerprints (same policy/rule/evidence)
        uniq: dict[str, Finding] = {}
        for f in findings:
            uniq.setdefault(f.fingerprint(tenant_id, call_id), f)
        findings = list(uniq.values())
        outcome = aggregate_outcome(findings)
        # Invariant gate: missing mandatory evidence can never PASS.
        if outcome == Outcome.PASS and (anomalies or not ordered):
            outcome = Outcome.INSUFFICIENT_EVIDENCE
        return EvaluationResult(
            call_id=call_id,
            tenant_id=tenant_id,
            outcome=outcome,
            risk_score=risk_score(findings),
            findings=findings,
            signals=signals + ctx.extra_signals,
            policy_versions={p.policy_id: p.version for p in self.policies},
            model_version=self.model_version,
            config_digest=self.config_digest(),
        )
