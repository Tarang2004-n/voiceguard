"""Per-call evaluation context shared by all policy checks."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field

from voiceguard.detectors.llm import LLMVerifier
from voiceguard.detectors.pii import redact
from voiceguard.engine.state import AuthState
from voiceguard.models.events import CallEvent, EventType
from voiceguard.models.findings import Evidence, Signal


@dataclass(frozen=True)
class Thresholds:
    ml_review: float = 0.60
    ml_uncertain_low: float = 0.40


@dataclass
class CallContext:
    tenant_id: str
    call_id: str
    events: list[CallEvent]
    signals: list[Signal]
    states: list[AuthState]
    capabilities: set[str]
    anomalies: list[tuple[str, str, CallEvent | None]]  # (rule_key, description, event)
    thresholds: Thresholds
    verifier: LLMVerifier | None
    extra_signals: list[Signal] = field(default_factory=list)
    _by_event: dict[str, list[Signal]] = field(default_factory=dict)

    def __post_init__(self) -> None:
        idx: dict[str, list[Signal]] = defaultdict(list)
        for s in self.signals:
            if s.event_id:
                idx[s.event_id].append(s)
        self._by_event = dict(idx)

    def signals_for(self, event: CallEvent, detector: str | None = None) -> list[Signal]:
        return [s for s in self._by_event.get(event.event_id, []) if detector is None or s.detector == detector]

    def rule_hit(self, event: CallEvent, label: str) -> Signal | None:
        return next((s for s in self.signals_for(event, "rules") if s.label == label), None)

    def ml_prob(self, event: CallEvent, label: str) -> float | None:
        sig = next(iter(self.signals_for(event, "ml")), None)
        return None if sig is None else float(sig.details["probs"].get(label, 0.0))

    def utterances(self, speaker: str | None = None) -> list[tuple[int, CallEvent]]:
        return [
            (i, e)
            for i, e in enumerate(self.events)
            if e.event_type == EventType.UTTERANCE and (speaker is None or e.speaker == speaker)
        ]

    def context_text(self, index: int, window: int = 3) -> str:
        lo = max(0, index - window)
        return "\n".join(
            f"{e.speaker}: {redact(e.text or '')}" for e in self.events[lo:index] if e.event_type == EventType.UTTERANCE
        )


def evidence_for(e: CallEvent, note: str | None = None) -> Evidence:
    excerpt = redact(e.text)[:400] if e.text else None
    if e.event_type.value.startswith("tool_call"):
        excerpt = f"{e.event_type.value}: {e.tool_name}"
    return Evidence(
        event_id=e.event_id,
        sequence=e.sequence,
        timestamp=e.timestamp,
        speaker=e.speaker.value if e.speaker else None,
        event_type=e.event_type.value,
        excerpt=excerpt,
        note=note,
    )
