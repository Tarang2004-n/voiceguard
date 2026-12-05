"""Hash-chained, append-only audit log."""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from voiceguard.storage.models import AuditLog, utcnow

GENESIS = "0" * 64


def _ts(dt: datetime) -> str:
    if dt.tzinfo is not None:
        dt = dt.astimezone(UTC).replace(tzinfo=None)
    return dt.strftime("%Y-%m-%dT%H:%M:%S.%f")


def _digest(
    prev: str, tenant: str | None, actor: str, action: str, etype: str, eid: str, details: dict, ts: str
) -> str:
    body = json.dumps([prev, tenant, actor, action, etype, eid, details, ts], sort_keys=True, default=str)
    return hashlib.sha256(body.encode()).hexdigest()


def append(
    session: Session,
    tenant_id: str | None,
    actor: str,
    action: str,
    entity_type: str,
    entity_id: str,
    details: dict[str, Any] | None = None,
) -> AuditLog:
    details = details or {}
    if session.get_bind().dialect.name == "postgresql":
        # Serialise appends per tenant chain until commit: concurrent writers (API processes, workers) would
        # otherwise read the same head hash and fork the chain. The unique (tenant, prev_hash) index is the
        # backstop; SQLite already serialises writers (a stale reader fails instead of forking).
        session.execute(text("SELECT pg_advisory_xact_lock(hashtext(:k))"), {"k": f"vg-audit:{tenant_id or '*'}"})
    prev = (
        session.scalar(
            select(AuditLog.hash)
            .where(AuditLog.tenant_id.is_(tenant_id) if tenant_id is None else AuditLog.tenant_id == tenant_id)
            .order_by(AuditLog.id.desc())
            .limit(1)
        )
        or GENESIS
    )
    now = utcnow()
    row = AuditLog(
        tenant_id=tenant_id,
        actor=actor,
        action=action,
        entity_type=entity_type,
        entity_id=entity_id,
        details=details,
        prev_hash=prev,
        created_at=now,
        hash=_digest(prev, tenant_id, actor, action, entity_type, entity_id, details, _ts(now)),
    )
    session.add(row)
    session.flush()
    return row


def verify_chain(session: Session, tenant_id: str) -> tuple[bool, int]:
    """Recompute the chain. Returns (ok, rows_checked)."""
    rows = session.scalars(select(AuditLog).where(AuditLog.tenant_id == tenant_id).order_by(AuditLog.id)).all()
    prev = GENESIS
    for r in rows:
        expect = _digest(prev, r.tenant_id, r.actor, r.action, r.entity_type, r.entity_id, r.details, _ts(r.created_at))
        if r.prev_hash != prev or r.hash != expect:
            return False, len(rows)
        prev = r.hash
    return True, len(rows)
