"""Normalise validated inbound events into the canonical schema."""

from __future__ import annotations

import unicodedata

from voiceguard.models.events import CallEvent, EventIn, derive_event_id


def _clean(text: str | None) -> str | None:
    if text is None:
        return None
    text = unicodedata.normalize("NFKC", text)
    text = "".join(ch for ch in text if ch.isprintable() or ch in "\n\t")
    return " ".join(text.split())


def normalize_event(e: EventIn) -> CallEvent:
    data = e.model_dump()
    data["text"] = _clean(e.text)
    data["tool_name"] = e.tool_name.strip().lower() if e.tool_name else None
    data["event_id"] = e.event_id or derive_event_id(e)
    return CallEvent.model_validate(data)
