from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from voiceguard.api.deps import db, require
from voiceguard.config import ApiPrincipal
from voiceguard.engine.checks import REGISTRY
from voiceguard.models.policy import KNOWN_CHECKS, PolicyDefinition
from voiceguard.services import policy_service
from voiceguard.storage.models import Policy, PolicyVersion

router = APIRouter(prefix="/api/v1/policies", tags=["policies"])


def _version(v: PolicyVersion) -> dict:
    return {
        "version": v.version,
        "definition": v.definition,
        "content_hash": v.content_hash,
        "created_by": v.created_by,
        "change_note": v.change_note,
        "created_at": v.created_at,
    }


@router.get("")
def list_policies(_: ApiPrincipal = Depends(require("viewer")), s: Session = Depends(db)) -> dict:
    pols = s.scalars(select(Policy).order_by(Policy.id)).all()
    return {
        "items": [
            {
                "policy_id": p.id,
                "name": p.name,
                "category": p.category,
                "current_version": p.current_version,
                "updated_at": p.updated_at,
                "versions": [_version(v) for v in p.versions],
            }
            for p in pols
        ],
        "checks": list(KNOWN_CHECKS),
        "disclaimer": "Illustrative demo policies, not Yubi internal policies.",
    }


@router.get("/{policy_id}")
def get_policy(policy_id: str, _: ApiPrincipal = Depends(require("viewer")), s: Session = Depends(db)) -> dict:
    p = s.get(Policy, policy_id)
    if p is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "policy not found")
    return {
        "policy_id": p.id,
        "name": p.name,
        "current_version": p.current_version,
        "versions": [_version(v) for v in p.versions],
    }


class PolicyIn(BaseModel):
    definition: dict[str, Any]
    change_note: str | None = Field(default=None, max_length=500)


def _validate(defn: dict[str, Any]) -> list[str]:
    try:
        p = PolicyDefinition.model_validate(defn | {"version": defn.get("version") or 1})
    except ValidationError as exc:
        return [f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc.errors()]
    errors = []
    if p.check not in REGISTRY:
        errors.append(f"check '{p.check}' has no registered implementation")
    if p.check == "protected_action_authorization" and not p.params.get("protected_tools"):
        errors.append("params.protected_tools must list at least one tool")
    if p.check == "pii_exposure" and not p.params.get("entities"):
        errors.append("params.entities must list at least one entity type")
    return errors


@router.post("/validate")
def validate_policy(body: PolicyIn, _: ApiPrincipal = Depends(require("viewer"))) -> dict:
    errors = _validate(body.definition)
    return {"valid": not errors, "errors": errors}


@router.post("", status_code=status.HTTP_201_CREATED)
def create_policy_version(
    body: PolicyIn, p: ApiPrincipal = Depends(require("platform_admin")), s: Session = Depends(db)
) -> dict:
    """Publish a new immutable version. Past findings keep the version they were evaluated with.

    Policies are shared by all tenants, so publishing requires the platform_admin role (not a tenant admin)."""
    errors = _validate(body.definition)
    if errors:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, {"errors": errors})
    v = policy_service.create_version(s, body.definition, actor=p.key_id, note=body.change_note)
    return {
        "policy_id": v.policy_id,
        "version": v.version,
        "content_hash": v.content_hash,
        "note": "Applies to calls evaluated from now on; historical findings are unchanged.",
    }
