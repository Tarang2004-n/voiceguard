"""Evaluation outcomes, evidence and findings."""

from __future__ import annotations

import hashlib
from datetime import datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, Field


class Outcome(StrEnum):
    PASS = "PASS"
    VIOLATION = "VIOLATION"
    REVIEW_REQUIRED = "REVIEW_REQUIRED"
    INSUFFICIENT_EVIDENCE = "INSUFFICIENT_EVIDENCE"


# Precedence used when collapsing findings into a call-level outcome. PASS only if nothing else.
OUTCOME_RANK = {
    Outcome.PASS: 0,
    Outcome.INSUFFICIENT_EVIDENCE: 1,
    Outcome.REVIEW_REQUIRED: 2,
    Outcome.VIOLATION: 3,
}


class Severity(StrEnum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"


SEVERITY_WEIGHT = {Severity.LOW: 0.25, Severity.MEDIUM: 0.5, Severity.HIGH: 0.8, Severity.CRITICAL: 1.0}


class Evidence(BaseModel):
    event_id: str | None = None
    sequence: int | None = None
    timestamp: datetime | None = None
    speaker: str | None = None
    event_type: str | None = None
    excerpt: str | None = None  # always redacted
    note: str | None = None


class Signal(BaseModel):
    """Raw output of one detector on one event (or the whole call)."""

    detector: str
    detector_version: str
    label: str  # e.g. credential_request, pii:CARD_NUMBER, no_violation
    confidence: float = Field(ge=0.0, le=1.0)
    event_id: str | None = None
    sequence: int | None = None
    details: dict[str, Any] = Field(default_factory=dict)


class Finding(BaseModel):
    policy_id: str
    policy_version: int
    category: str
    outcome: Outcome
    severity: Severity
    confidence: float = Field(ge=0.0, le=1.0)
    detectors: list[str]
    explanation: str
    evidence: list[Evidence] = Field(min_length=1)
    rule_key: str = "main"

    def fingerprint(self, tenant_id: str, call_id: str) -> str:
        anchor = self.evidence[0].event_id or self.evidence[0].note or "-"
        raw = "|".join(
            [tenant_id, call_id, self.policy_id, str(self.policy_version), self.rule_key, self.outcome, anchor]
        )
        return hashlib.sha256(raw.encode()).hexdigest()[:40]


class EvaluationResult(BaseModel):
    call_id: str
    tenant_id: str
    outcome: Outcome
    risk_score: float
    findings: list[Finding]
    signals: list[Signal]
    policy_versions: dict[str, int]
    model_version: str
    config_digest: str
