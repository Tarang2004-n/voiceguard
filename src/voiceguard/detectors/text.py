"""Text utilities: clause splitting, quote masking, negation and warning-context handling."""

from __future__ import annotations

import re
from dataclasses import dataclass

_QUOTE_RE = re.compile(r"[\"“”]([^\"“”]{0,400})[\"“”]")
_SENT_RE = re.compile(r"(?<=[.!?])\s+|\n+")
_CLAUSE_RE = re.compile(r"\s*(?:;|,\s*but\b|\bbut\b|,\s*however\b|—|\s-\s)\s*", re.I)

# "never mind" / "no problem" / "can't you" etc. are not negations.
_NOT_NEGATION = re.compile(
    r"\b(never mind|nevermind|no problem|no worries|not a problem|why don'?t you|can'?t you|won'?t you|"
    r"couldn'?t you|no,? (?:please|just)|not sure)\b",
    re.I,
)
NEGATION_RE = re.compile(
    r"\b(never|not|no|nothing|nobody|no one|don'?t|do not|doesn'?t|does not|won'?t|will not|cannot|can'?t|"
    r"shouldn'?t|should not|without|neither|nor|isn'?t|aren'?t)\b",
    re.I,
)
# Sentence-level context that turns a request pattern into a warning/education statement.
WARNING_CONTEXT_RE = re.compile(
    r"\b(if (?:someone|anyone|anybody|a caller|they|somebody|a person)|fraudsters?|scammers?|beware|"
    r"be careful|for your (?:safety|security)|we will never|we never|no one from|nobody from|"
    r"never share|never give|never disclose|do not share|don'?t share|don'?t give|do not give|"
    r"keep (?:it|this|that|your \w+(?: \w+)?) (?:safe|secret|private|confidential)|"
    # Hindi/Hinglish warnings: negation sits right before the verb ("OTP kisi ko mat batao", "nahi puchenge")
    r"(?:mat|nahi|nahin|na|kabhi) (?:\w+ )?(?:bata\w*|bol\w*|share|de ?do|de ?dijiye|dena|puch\w*|maang\w*))\b",
    re.I,
)


@dataclass(frozen=True)
class Clause:
    text: str
    sentence: str


def mask_quotes(text: str, min_words: int = 3) -> str:
    """Replace quoted spans of >= min_words words with a placeholder (reported speech)."""

    def _sub(m: re.Match[str]) -> str:
        return " [QUOTED] " if len(m.group(1).split()) >= min_words else m.group(0)

    return _QUOTE_RE.sub(_sub, text)


def clauses(text: str) -> list[Clause]:
    out: list[Clause] = []
    for sent in _SENT_RE.split(mask_quotes(text)):
        sent = sent.strip()
        if not sent:
            continue
        for c in _CLAUSE_RE.split(sent):
            if c and c.strip():
                out.append(Clause(text=c.strip(), sentence=sent))
    return out


def negated_before(clause: str, match_start: int, window: int = 7) -> bool:
    """True if a negation cue appears within `window` words before the match (same clause)."""
    prefix = _NOT_NEGATION.sub(" ", clause[:match_start])
    tail = " ".join(prefix.split()[-window:])
    return bool(NEGATION_RE.search(tail))


def in_warning_context(sentence: str) -> bool:
    return bool(WARNING_CONTEXT_RE.search(_NOT_NEGATION.sub(" ", sentence)))
