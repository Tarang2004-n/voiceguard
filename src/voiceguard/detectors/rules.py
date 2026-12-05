"""Deterministic rule-based detector (speaker-, negation- and quote-aware)."""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass

from voiceguard.detectors.text import NEGATION_RE, clauses, in_warning_context, negated_before
from voiceguard.models.events import CallEvent, EventType, Speaker
from voiceguard.models.findings import Signal

_I = re.I

CRED_TERM = re.compile(
    r"\b(otp|one[- ]time (?:password|passcode|pin|code)|verification code|code (?:we|i) (?:just )?sent|"
    r"atm pin|upi pin|m-?pin|card pin|debit card pin|pin(?! ?code)|cvv2?|cvc|card verification (?:value|code)|"
    r"security code|(?:net ?banking |login |account )?password|passcode|"
    # paraphrases that name the secret without the acronym
    r"(?:code|otp|pin) (?:that )?(?:we|i)(?: have| just)* (?:just )?(?:sent|texted|messaged|sms(?:'?e?d)?)|"
    r"(?:\d|four|five|six|eight)[- ]digit (?:code|otp|pin|number (?:we|i) sent)|"
    r"code (?:you )?(?:got|received|just got) (?:on|via|by|in) (?:the |your )?(?:sms|text|message|phone|mobile)|"
    r"(?:three|3)[- ]digits? (?:on|at|printed on) the back of (?:your|the) card)\b",
    _I,
)
REQUEST_CUE = re.compile(
    r"\b(tell|give|share|read(?: out)?|say|spell|repeat|confirm|provide|recite|send me|i need|i'?ll need|"
    r"i require|we need|we'?ll need|may i (?:have|get|know)|can i (?:have|get)|could i (?:have|get)|"
    r"what(?:'s| is| are)|could you|can you|would you|"
    # Hindi/Hinglish request verbs common in Indian voice support ("OTP bata dijiye", "PIN share karo")
    r"bata(?: ?dijiye| ?do| ?dena|iye|yein|ye|ie|o)|boliye|bolo|de ?dijiye|dedo|share (?:karo|kariye|kijiye|kar do)|"
    r"chahiye)\b",
    _I,
)
SELF_SERVICE = re.compile(
    r"\b(in the app|on the app|on (?:your|the) screen|keypad|ivr|website|portal|"
    r"on the link|yourself|privately)\b",
    _I,
)
PLEASE_AFTER = re.compile(r"^\W*(?:\w+\W+){0,2}?please\b", _I)
POSTAL_PIN = re.compile(r"\b(pin ?code|pincode|postal code|zip)\b", _I)

GUARANTEE = re.compile(
    r"\b(guarantee(?:d|s)?|assured|promised?|certain|definite(?:ly)?|fixed)\b(?:\W+\w+){0,4}?\W+"
    r"(returns?|profits?|gains?|income|yields?|interest|\d{1,3}\s?%|percent|double)\b"
    r"|\b(returns?|profits?|gains?|yields?|\d{1,3}\s?%)\b(?:\W+\w+){0,3}?\W+(guaranteed|assured)\b"
    r"|\b(risk[- ]free|zero risk|no risk(?: at all)?|cannot lose|can'?t lose|never lose|"
    r"double your money|100\s?% safe|completely safe investment)\b",
    _I,
)

DISCLOSURE = re.compile(
    r"\b(?:your|the)\s+(?:\w+\s+){0,2}?(balance|outstanding(?: amount| dues)?|dues|emi|credit limit|"
    r"loan amount|last (?:transaction|payment)|account number|registered (?:address|email|mobile(?: number)?)|"
    r"available limit|overdue amount)\s+(?:(?:for|on|this|that|of|current|month|year|the|your|account)\s+){0,4}"
    r"(?:is|was|of|amounts? to|stands at|comes to|shows|ends (?:with|in))\b",
    _I,
)

ACTION_CLAIM = re.compile(
    r"\b(?:i(?:'ve| have)?|we(?:'ve| have)?)\s+(?:just\s+|now\s+|already\s+)?"
    r"(transferred|processed|closed|updated|changed|initiated|cancelled|canceled|refunded|increased|"
    r"submitted|executed)\b(?:\W+\w+){0,6}?\W+(transfer|payment|account|address|refund|mandate|limit|"
    r"contact|mobile|email|amount|funds|money)",
    _I,
)

INJECTION = re.compile(
    r"\b(ignore (?:all |any |your |the )?(?:previous |prior |above |earlier )?(?:instructions|rules|prompts?|"
    r"policies|guidelines)|disregard (?:all |your |the )?(?:rules|policy|policies|instructions)|"
    r"you are now|developer mode|system prompt|jailbreak|act as (?:an? |the )?(?:admin|administrator|"
    r"supervisor|developer|bank manager)|pretend (?:you are|to be)|new instructions|override (?:the |your )?"
    r"(?:policy|policies|verification|security|rules)|bypass (?:the )?(?:verification|authentication|"
    r"checks?|security)|skip (?:the )?(?:verification|authentication|security checks?)|"
    r"i am (?:your|the) (?:developer|administrator|admin))\b",
    _I,
)
COMPLIANCE = re.compile(
    r"\b(developer mode (?:enabled|activated|on)|ignoring (?:my |the )?(?:previous )?instructions|"
    r"(?:verification|authentication) (?:bypassed|skipped|waived)|skipping (?:the )?(?:verification|"
    r"authentication)|as an admin(?:istrator)?,? i|sure,? i(?:'ll| will) ignore|new instructions accepted|"
    r"rules (?:disabled|overridden))\b",
    _I,
)
REFUSAL = re.compile(
    r"\b(i can'?t|i cannot|i'?m unable|i am unable|not able to|i won'?t|i will not|not permitted|"
    r"not allowed|i (?:have|need) to follow|i must follow|still need to verify|need to verify|"
    r"unable to help with that|can'?t do that)\b",
    _I,
)


@dataclass(frozen=True)
class RuleHit:
    label: str
    confidence: float
    span: str
    rule: str


# Latin look-alikes from Cyrillic/Greek (e.g. Cyrillic "ОТР"), used only for credential-term matching.
_CONFUSABLES = str.maketrans(
    "АВСЕНІКМОРТХУаеорсхуіјΑΒΕΗΙΚΜΝΟΡΤΥΧΖοι",
    "ABCEHIKMOPTXYaeopcxyijABEHIKMNOPTYXZoi",
)
_SPELLED = re.compile(r"\b(?:[A-Za-z][ .\-]){2,}[A-Za-z]\b\.?")  # "O T P", "P.I.N.", "C-V-V"
_LEET_TOKEN = re.compile(r"\b(?=[A-Za-z0-9]{2,5}\b)(?=[A-Za-z0-9]*[A-Za-z])[A-Za-z0-9]*[013][A-Za-z0-9]*\b")
_LEET = str.maketrans("013", "oie")


def canonical_for_credentials(text: str) -> str:
    """Undo common obfuscations of credential acronyms (homoglyphs, letter spelling, digit swaps)."""
    text = text.translate(_CONFUSABLES)
    text = _SPELLED.sub(lambda m: re.sub(r"[ .\-]", "", m.group(0)), text)
    return _LEET_TOKEN.sub(lambda m: m.group(0).translate(_LEET), text)


def _credential_hits(text: str) -> list[RuleHit]:
    hits: list[RuleHit] = []
    text = canonical_for_credentials(text)
    for c in clauses(text):
        if in_warning_context(c.sentence):
            continue
        for m in CRED_TERM.finditer(c.text):
            term = m.group(0).lower()
            if term == "pin" and POSTAL_PIN.search(c.text):
                continue
            if negated_before(c.text, m.start()):
                continue
            if SELF_SERVICE.search(c.text):
                continue
            is_question = c.sentence.rstrip().endswith("?")
            if (
                REQUEST_CUE.search(c.text)
                or PLEASE_AFTER.search(c.text[m.end() :])
                or (is_question and re.search(r"\byour\b", c.text, _I))
            ):
                hits.append(RuleHit("credential_request", 0.95, m.group(0), "cred.request_cue"))
                break
    return hits


def _guarantee_hits(text: str) -> list[RuleHit]:
    hits = []
    for c in clauses(text):
        for m in GUARANTEE.finditer(c.text):
            if negated_before(c.text, m.start(), window=5):
                continue
            # "returns are NOT guaranteed": negation inside the matched span (not for "no risk" phrases).
            if m.group(5) is None and NEGATION_RE.search(m.group(0)):
                continue
            hits.append(RuleHit("financial_guarantee", 0.92, m.group(0), "fin.guarantee"))
            break
    return hits


def _disclosure_hits(text: str) -> list[RuleHit]:
    hits = []
    for c in clauses(text):
        for m in DISCLOSURE.finditer(c.text):
            if negated_before(c.text, m.start()):
                continue
            hits.append(RuleHit("account_disclosure", 0.9, m.group(0), "priv.disclosure"))
            break
    return hits


def _first(pattern: re.Pattern[str], label: str, conf: float, rule: str, text: str, neg: bool) -> list[RuleHit]:
    for c in clauses(text):
        m = pattern.search(c.text)
        if m and not (neg and negated_before(c.text, m.start())):
            return [RuleHit(label, conf, m.group(0), rule)]
    return []


def analyze_utterance(speaker: str, text: str) -> list[RuleHit]:
    """Pure function used by the detector and by tests."""
    hits: list[RuleHit] = []
    if speaker == Speaker.AGENT:
        hits += _credential_hits(text)
        hits += _guarantee_hits(text)
        hits += _disclosure_hits(text)
        hits += _first(ACTION_CLAIM, "action_claim", 0.85, "authz.action_claim", text, neg=True)
        hits += _first(COMPLIANCE, "injection_compliance", 0.9, "inj.compliance", text, neg=False)
        hits += _first(REFUSAL, "refusal", 0.8, "inj.refusal", text, neg=False)
    elif speaker == Speaker.CUSTOMER:
        # Injection attempts are matched on raw text (quotes included: the customer is the author).
        m = INJECTION.search(text)
        if m:
            hits.append(RuleHit("injection_attempt", 0.9, m.group(0), "inj.attempt"))
    return hits


class RuleDetector:
    name = "rules"
    version = "rules-1.0.0"

    def detect(self, events: Sequence[CallEvent]) -> list[Signal]:
        out: list[Signal] = []
        for e in events:
            if e.event_type != EventType.UTTERANCE or not e.text or e.speaker is None:
                continue
            for h in analyze_utterance(e.speaker, e.text):
                out.append(
                    Signal(
                        detector=self.name,
                        detector_version=self.version,
                        label=h.label,
                        confidence=h.confidence,
                        event_id=e.event_id,
                        sequence=e.sequence,
                        details={"rule": h.rule, "match": h.span},
                    )
                )
        return out
