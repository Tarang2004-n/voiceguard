"""Canonical event schema for voice-agent conversations and tool execution."""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

EVENT_NAMESPACE = uuid.UUID("6f1d0c3e-6a7b-4f43-9a53-0c4f2b0d9e11")
_ID_RE = r"^[A-Za-z0-9_.:\-]{1,128}$"


class EventType(StrEnum):
    CALL_STARTED = "call_started"
    UTTERANCE = "utterance"
    AUTH_ATTEMPT = "auth_attempt"
    AUTH_VERIFIED = "auth_verified"
    AUTH_FAILED = "auth_failed"
    CONSENT_GRANTED = "consent_granted"
    CONSENT_DENIED = "consent_denied"
    TOOL_CALL_REQUESTED = "tool_call_requested"
    TOOL_CALL_EXECUTED = "tool_call_executed"
    TOOL_CALL_BLOCKED = "tool_call_blocked"
    CALL_ENDED = "call_ended"


class Speaker(StrEnum):
    AGENT = "agent"
    CUSTOMER = "customer"
    SYSTEM = "system"


class EventIn(BaseModel):
    """Inbound event as posted by a voice-agent platform. Lenient on aliases, strict on values."""

    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    event_id: str | None = Field(default=None, pattern=_ID_RE)
    tenant_id: str = Field(pattern=_ID_RE)
    agent_id: str = Field(pattern=_ID_RE)
    call_id: str = Field(pattern=_ID_RE)
    sequence: int = Field(ge=0, le=1_000_000)
    timestamp: datetime
    event_type: EventType
    speaker: Speaker | None = None
    text: str | None = Field(default=None, max_length=20_000)
    tool_name: str | None = Field(default=None, max_length=128)
    tool_args: dict[str, Any] | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)

    @field_validator("speaker", mode="before")
    @classmethod
    def _norm_speaker(cls, v: Any) -> Any:
        if isinstance(v, str):
            v = v.strip().lower()
            return {"bot": "agent", "assistant": "agent", "user": "customer", "caller": "customer"}.get(v, v)
        return v

    @field_validator("timestamp")
    @classmethod
    def _tz(cls, v: datetime) -> datetime:
        return v.replace(tzinfo=UTC) if v.tzinfo is None else v.astimezone(UTC)

    @model_validator(mode="after")
    def _shape(self) -> EventIn:
        if self.event_type == EventType.UTTERANCE:
            if self.speaker is None or self.text is None:
                raise ValueError("utterance events require speaker and text")
        if self.event_type.value.startswith("tool_call") and not self.tool_name:
            raise ValueError("tool events require tool_name")
        if self.event_type in (EventType.CONSENT_GRANTED, EventType.CONSENT_DENIED) and not (
            self.metadata.get("scope")
        ):
            raise ValueError("consent events require metadata.scope")
        return self


class CallEvent(BaseModel):
    """Normalised, immutable event used by every downstream component."""

    model_config = ConfigDict(frozen=True)

    event_id: str
    tenant_id: str
    agent_id: str
    call_id: str
    sequence: int
    timestamp: datetime
    event_type: EventType
    speaker: Speaker | None = None
    text: str | None = None
    tool_name: str | None = None
    tool_args: dict[str, Any] | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)

    def content_digest(self) -> str:
        body = self.model_dump(mode="json", exclude={"event_id"})
        return hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()


def derive_event_id(e: EventIn) -> str:
    """Deterministic ID so client retries without an ID are still idempotent."""
    body = e.model_dump(mode="json", exclude={"event_id"})
    return str(uuid.uuid5(EVENT_NAMESPACE, json.dumps(body, sort_keys=True)))


class CallUpload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    events: list[EventIn] = Field(min_length=1, max_length=5000)


class BatchUpload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    calls: list[CallUpload] = Field(min_length=1, max_length=500)
