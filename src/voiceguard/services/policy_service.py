"""Policy registry backed by the database (versions are immutable)."""

from __future__ import annotations

from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from voiceguard.engine.policy_loader import load_policy_dir
from voiceguard.models.policy import PolicyDefinition
from voiceguard.services import audit_log
from voiceguard.storage.models import Policy, PolicyVersion, utcnow


class PolicyConflictError(ValueError):
    pass


def _insert_version(session: Session, p: PolicyDefinition, actor: str, note: str | None) -> PolicyVersion:
    pol = session.get(Policy, p.policy_id)
    if pol is None:
        pol = Policy(id=p.policy_id, name=p.name, category=p.category, current_version=p.version)
        session.add(pol)
    elif p.version > pol.current_version:
        pol.current_version, pol.name, pol.category, pol.updated_at = p.version, p.name, p.category, utcnow()
    pv = PolicyVersion(
        policy_id=p.policy_id,
        version=p.version,
        definition=p.model_dump(mode="json"),
        content_hash=p.content_hash(),
        created_by=actor,
        change_note=note,
    )
    session.add(pv)
    session.flush()
    audit_log.append(
        session,
        None,
        actor,
        "policy.version_created",
        "policy_version",
        f"{p.policy_id}@v{p.version}",
        {"content_hash": pv.content_hash, "note": note},
    )
    return pv


def sync_from_dir(session: Session, directory: Path) -> int:
    """Insert YAML policy versions not yet in the DB. Same id+version with different content is an error."""
    added = 0
    for p in load_policy_dir(directory):
        existing = session.scalar(
            select(PolicyVersion).where(PolicyVersion.policy_id == p.policy_id, PolicyVersion.version == p.version)
        )
        if existing:
            if existing.content_hash != p.content_hash():
                raise PolicyConflictError(
                    f"{p.policy_id} v{p.version} differs from stored version; "
                    "publish a new version instead of editing an existing one"
                )
            continue
        _insert_version(session, p, "system:yaml", "loaded from policies/")
        added += 1
    return added


def create_version(session: Session, data: dict, actor: str, note: str | None = None) -> PolicyVersion:
    """Publish a new version. The version number is always assigned server-side (current + 1)."""
    pid = data.get("policy_id")
    pol = session.get(Policy, pid) if pid else None
    data = dict(data) | {"version": (pol.current_version + 1) if pol else 1}
    p = PolicyDefinition.model_validate(data)
    return _insert_version(session, p, actor, note)


def active_definitions(session: Session) -> list[PolicyDefinition]:
    rows = (
        session.execute(
            select(PolicyVersion)
            .join(Policy, Policy.id == PolicyVersion.policy_id)
            .where(PolicyVersion.version == Policy.current_version)
            .order_by(Policy.id)
        )
        .scalars()
        .all()
    )
    return [PolicyDefinition.model_validate(r.definition) for r in rows]


def get_definition(session: Session, policy_id: str, version: int) -> PolicyDefinition | None:
    row = session.scalar(
        select(PolicyVersion).where(PolicyVersion.policy_id == policy_id, PolicyVersion.version == version)
    )
    return PolicyDefinition.model_validate(row.definition) if row else None
