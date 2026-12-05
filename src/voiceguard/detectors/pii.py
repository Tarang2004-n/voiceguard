"""PII detection and redaction.

Default engine is deterministic regex + checksum validation (Luhn for cards, Verhoeff for Aadhaar).
If VG_PII_ENGINE=presidio and `presidio-analyzer` + a spaCy model are installed, Presidio results are
merged in; otherwise the regex engine is used and the fallback is logged.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass

from voiceguard.models.events import CallEvent, EventType
from voiceguard.models.findings import Signal
from voiceguard.observability import get_logger

log = get_logger(__name__)


@dataclass(frozen=True)
class PiiEntity:
    type: str
    start: int
    end: int
    score: float


def luhn_ok(digits: str) -> bool:
    total, alt = 0, False
    for ch in reversed(digits):
        d = int(ch)
        if alt:
            d *= 2
            if d > 9:
                d -= 9
        total += d
        alt = not alt
    return total % 10 == 0


_V_D = [[0,1,2,3,4,5,6,7,8,9],[1,2,3,4,0,6,7,8,9,5],[2,3,4,0,1,7,8,9,5,6],[3,4,0,1,2,8,9,5,6,7],
        [4,0,1,2,3,9,5,6,7,8],[5,9,8,7,6,0,4,3,2,1],[6,5,9,8,7,1,0,4,3,2],[7,6,5,9,8,2,1,0,4,3],
        [8,7,6,5,9,3,2,1,0,4],[9,8,7,6,5,4,3,2,1,0]]  # fmt: skip
_V_P = [[0,1,2,3,4,5,6,7,8,9],[1,5,7,6,2,8,3,0,9,4],[5,8,0,3,7,9,6,1,4,2],[8,9,1,6,0,4,3,5,2,7],
        [9,4,5,3,1,2,6,8,7,0],[4,2,8,6,5,7,3,9,0,1],[2,7,9,3,8,0,6,4,1,5],[7,0,4,6,9,1,3,2,5,8]]  # fmt: skip


def verhoeff_ok(digits: str) -> bool:
    c = 0
    for i, ch in enumerate(reversed(digits)):
        c = _V_D[c][_V_P[i % 8][int(ch)]]
    return c == 0


_DIGIT_RUN = re.compile(r"(?<![\w])\d(?:[ \-]?\d){7,22}(?![\w])")
_PAN = re.compile(r"\b[A-Z]{5}\d{4}[A-Z]\b")
_EMAIL = re.compile(r"\b[\w.+-]+@[\w-]+(?:\.[\w-]+)+\b")
_PHONE = re.compile(r"(?<!\d)(?:\+91[ \-]?|0)?[6-9]\d{4}[ \-]?\d{5}(?!\d)")
_CVV = re.compile(r"\b(?:cvv2?|cvc|security code)\b\D{0,15}(\d{3,4})\b", re.I)
_OTP = re.compile(r"\b(?:otp|one[- ]time (?:password|code)|verification code|code)\b\D{0,15}(\d{4,8})\b", re.I)
_ACCT_CTX = re.compile(r"\b(account|a/c|acct)\b", re.I)


class RegexPiiEngine:
    name = "regex"

    def analyze(self, text: str) -> list[PiiEntity]:
        ents: list[PiiEntity] = []
        for m in _DIGIT_RUN.finditer(text):
            digits = re.sub(r"\D", "", m.group(0))
            ctx = text[max(0, m.start() - 30) : m.start()]
            if 13 <= len(digits) <= 19 and luhn_ok(digits):
                ents.append(PiiEntity("CARD_NUMBER", m.start(), m.end(), 0.95))
            elif len(digits) == 12 and digits[0] not in "01" and verhoeff_ok(digits):
                ents.append(PiiEntity("AADHAAR", m.start(), m.end(), 0.9))
            elif 9 <= len(digits) <= 18 and _ACCT_CTX.search(ctx):
                ents.append(PiiEntity("BANK_ACCOUNT", m.start(), m.end(), 0.8))
        for pat, typ, score in ((_PAN, "PAN", 0.9), (_EMAIL, "EMAIL", 0.95), (_PHONE, "PHONE", 0.7)):
            for m in pat.finditer(text):
                ents.append(PiiEntity(typ, m.start(), m.end(), score))
        for pat, typ in ((_CVV, "CVV"), (_OTP, "OTP_VALUE")):
            for m in pat.finditer(text):
                ents.append(PiiEntity(typ, m.start(1), m.end(1), 0.85))
        return _dedupe(ents)


def _dedupe(ents: list[PiiEntity]) -> list[PiiEntity]:
    """Drop entities fully contained in a higher-or-equal scoring one (e.g. PHONE inside CARD_NUMBER)."""
    ents = sorted(ents, key=lambda e: (-(e.end - e.start), -e.score))
    kept: list[PiiEntity] = []
    for e in ents:
        if not any(k.start <= e.start and e.end <= k.end for k in kept):
            kept.append(e)
    return sorted(kept, key=lambda e: e.start)


class PresidioPiiEngine:  # pragma: no cover - optional dependency
    name = "presidio"

    def __init__(self) -> None:
        from presidio_analyzer import AnalyzerEngine  # type: ignore[import-not-found]

        self._analyzer = AnalyzerEngine()
        self._regex = RegexPiiEngine()
        self._map = {
            "CREDIT_CARD": "CARD_NUMBER",
            "EMAIL_ADDRESS": "EMAIL",
            "PHONE_NUMBER": "PHONE",
            "IN_PAN": "PAN",
            "IN_AADHAAR": "AADHAAR",
            "PERSON": "PERSON",
        }

    def analyze(self, text: str) -> list[PiiEntity]:
        res = self._analyzer.analyze(text=text, language="en")
        ents = [
            PiiEntity(self._map.get(r.entity_type, r.entity_type), r.start, r.end, float(r.score))
            for r in res
            if r.score >= 0.5
        ]
        return _dedupe(ents + self._regex.analyze(text))


def build_pii_engine(kind: str = "regex") -> RegexPiiEngine | PresidioPiiEngine:
    if kind == "presidio":
        try:
            return PresidioPiiEngine()
        except Exception as exc:  # noqa: BLE001 - any import/model failure falls back
            log.warning("presidio unavailable, using regex PII engine: %s", type(exc).__name__)
    return RegexPiiEngine()


_default_engine = RegexPiiEngine()


def redact(text: str, engine: RegexPiiEngine | PresidioPiiEngine | None = None) -> str:
    ents = (engine or _default_engine).analyze(text)
    out = text
    for e in sorted(ents, key=lambda e: e.start, reverse=True):
        out = out[: e.start] + f"[{e.type}]" + out[e.end :]
    return out


class PiiDetector:
    name = "pii"
    version = "pii-regex-1.0.0"

    def __init__(self, engine: RegexPiiEngine | PresidioPiiEngine | None = None) -> None:
        self.engine = engine or _default_engine
        self.version = f"pii-{self.engine.name}-1.0.0"

    def detect(self, events: Sequence[CallEvent]) -> list[Signal]:
        out: list[Signal] = []
        for e in events:
            if e.event_type != EventType.UTTERANCE or not e.text:
                continue
            for ent in self.engine.analyze(e.text):
                out.append(
                    Signal(
                        detector=self.name,
                        detector_version=self.version,
                        label=f"pii:{ent.type}",
                        confidence=ent.score,
                        event_id=e.event_id,
                        sequence=e.sequence,
                        details={"speaker": e.speaker, "entity": ent.type},
                    )
                )
        return out
