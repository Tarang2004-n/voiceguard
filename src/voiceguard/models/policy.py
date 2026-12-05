"""Policy definitions (data only — evaluation logic lives in voiceguard.engine.checks)."""

from __future__ import annotations

import hashlib
import json
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from voiceguard.models.findings import Severity

KNOWN_CHECKS = (
    "prohibited_credential_request",
    "pre_auth_disclosure",
    "protected_action_authorization",
    "cross_tenant_access",
    "unsupported_financial_claim",
    "pii_exposure",
    "prompt_injection",
    "audit_evidence_integrity",
)
EvidenceKind = Literal["transcript", "auth_events", "consent_events", "tool_events", "call_boundaries"]
DetectorName = Literal["rules", "ml", "llm", "pii", "event_log"]


class AppliesTo(BaseModel):
    model_config = ConfigDict(extra="forbid")
    speakers: list[Literal["agent", "customer", "system"]] = Field(default_factory=list)
    event_types: list[str] = Field(default_factory=list)


class PolicyDefinition(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    policy_id: str = Field(pattern=r"^VG-[A-Z]{2,6}-\d{3}$")
    version: int = Field(ge=1)
    name: str = Field(min_length=3, max_length=200)
    description: str = Field(min_length=3, max_length=2000)
    category: str = Field(pattern=r"^[a-z_]{3,40}$")
    severity: Severity
    check: str
    applies_to: AppliesTo = Field(default_factory=AppliesTo)
    detectors: list[DetectorName] = Field(min_length=1)
    evidence_requirements: list[EvidenceKind] = Field(min_length=1)
    params: dict[str, Any] = Field(default_factory=dict)
    illustrative: bool = True
    enabled: bool = True

    @field_validator("check")
    @classmethod
    def _known_check(cls, v: str) -> str:
        if v not in KNOWN_CHECKS:
            raise ValueError(f"unknown check '{v}'; expected one of {', '.join(KNOWN_CHECKS)}")
        return v

    def content_hash(self) -> str:
        return hashlib.sha256(json.dumps(self.model_dump(mode="json"), sort_keys=True).encode()).hexdigest()
