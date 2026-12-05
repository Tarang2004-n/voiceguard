"""Ingestion gateway logic: identity checks, normalisation and publishing."""

from __future__ import annotations

from dataclasses import dataclass, field

from voiceguard.config import ApiPrincipal
from voiceguard.ingestion.normalize import normalize_event
from voiceguard.models.events import CallEvent, EventIn
from voiceguard.workers.queue import EventQueue


class TenantMismatchError(PermissionError):
    pass


@dataclass
class IngestResult:
    accepted: int = 0
    duplicates: int = 0
    event_ids: list[str] = field(default_factory=list)
    calls: list[str] = field(default_factory=list)
    backend: str = "inline"


def prepare(principal: ApiPrincipal, events: list[EventIn]) -> list[CallEvent]:
    out = []
    for e in events:
        if e.tenant_id != principal.tenant_id:
            raise TenantMismatchError("event tenant_id does not match the authenticated tenant")
        out.append(normalize_event(e))
    # one call must belong to one agent within a request
    owners: dict[str, str] = {}
    for e in out:
        if owners.setdefault(e.call_id, e.agent_id) != e.agent_id:
            raise ValueError(f"call {e.call_id} has events from more than one agent")
    return out


def ingest(queue: EventQueue, principal: ApiPrincipal, events: list[EventIn]) -> IngestResult:
    canon = prepare(principal, events)
    # Within-request duplicate IDs are collapsed here; cross-request duplicates are handled by the DB.
    seen: set[str] = set()
    unique = []
    for e in canon:
        if e.event_id not in seen:
            seen.add(e.event_id)
            unique.append(e)
    res = IngestResult(
        event_ids=[e.event_id for e in unique], backend=queue.backend, calls=sorted({e.call_id for e in unique})
    )
    outcomes = queue.publish(unique)
    res.duplicates = (len(canon) - len(unique)) + sum(1 for o in outcomes if o == "duplicate")
    res.accepted = len(canon) - res.duplicates
    return res
