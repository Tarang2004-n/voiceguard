from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.orm import Session

from voiceguard import __version__
from voiceguard.api.deps import Container, container, db, require
from voiceguard.config import ApiPrincipal
from voiceguard.services import audit_log
from voiceguard.services.gate import authorize_tool

router = APIRouter(prefix="/api/v1", tags=["system"])


@router.get("/health")
def health() -> dict:
    """Liveness: the process is up."""
    return {"status": "ok", "version": __version__}


@router.get("/ready")
def ready(c: Container = Depends(container)) -> JSONResponse:
    """Readiness: database reachable, policies loaded, queue reachable."""
    checks: dict[str, Any] = {}
    try:
        with c.factory() as s:
            s.execute(text("SELECT 1"))
            checks["database"] = "ok"
            checks["policies"] = s.execute(text("SELECT COUNT(*) FROM policies")).scalar_one()
    except Exception as exc:  # noqa: BLE001
        checks["database"] = f"error: {type(exc).__name__}"
    depth = c.queue.depth()
    checks["queue"] = {"backend": c.queue.backend, "ok": depth.get("pending", 0) >= 0}
    ok = checks.get("database") == "ok" and bool(checks.get("policies")) and checks["queue"]["ok"]
    return JSONResponse({"status": "ready" if ok else "not_ready", "checks": checks}, status_code=200 if ok else 503)


class GateIn(BaseModel):
    call_id: str = Field(max_length=128)
    tool_name: str = Field(max_length=128)
    tool_args: dict[str, Any] | None = None


@router.post("/gate/authorize")
def gate(body: GateIn, p: ApiPrincipal = Depends(require("ingest")), s: Session = Depends(db)) -> dict:
    """Pre-execution check for the voice agent's tool runtime. Fail-closed: deny unless evidence allows."""
    d = authorize_tool(s, p.tenant_id, body.call_id, body.tool_name.strip().lower(), body.tool_args, p.key_id)
    return {"allowed": d.allowed, "decision": "ALLOW" if d.allowed else "DENY", "reasons": d.reasons}


@router.get("/audit/verify")
def verify_audit(p: ApiPrincipal = Depends(require("reviewer")), s: Session = Depends(db)) -> dict:
    ok, n = audit_log.verify_chain(s, p.tenant_id)
    return {"tenant_id": p.tenant_id, "chain_valid": ok, "entries": n}
