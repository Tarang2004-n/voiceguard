from __future__ import annotations

import csv
import io
import json
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from voiceguard.api.deps import Container, container, db, require
from voiceguard.config import ApiPrincipal
from voiceguard.services.simulation_service import run_simulation, score_simulation
from voiceguard.simulation.benchmark import CONFIGS, environment, run_detector_benchmark
from voiceguard.storage.models import BenchmarkRun

router = APIRouter(prefix="/api/v1", tags=["simulation & benchmarks"])


class SimulationIn(BaseModel):
    calls: int = Field(200, ge=1, le=2000)
    seed: int = Field(7, ge=0, le=2**31)
    adversarial_ratio: float = Field(0.3, ge=0, le=1)
    duplicate_ratio: float = Field(0.05, ge=0, le=1)
    reorder_ratio: float = Field(0.05, ge=0, le=1)
    days: int = Field(7, ge=1, le=90)


class BenchmarkIn(BaseModel):
    calls: int = Field(1000, ge=10, le=20000)
    seed: int = Field(11, ge=0, le=2**31)
    adversarial_ratio: float = Field(0.3, ge=0, le=1)
    duplicate_ratio: float = Field(0.05, ge=0, le=1)
    reorder_ratio: float = Field(0.05, ge=0, le=1)
    configs: list[Literal["rules_only", "ml_only", "full"]] = Field(default_factory=lambda: list(CONFIGS))


def _run_summary(r: BenchmarkRun) -> dict:
    res = {k: v for k, v in r.results.items() if k != "expected"}
    return {
        "id": r.id,
        "kind": r.kind,
        "config": r.config,
        "results": res,
        "environment": r.environment,
        "created_at": r.created_at,
        "created_by": r.created_by,
    }


@router.post("/simulations/run", status_code=status.HTTP_201_CREATED)
def simulate(
    body: SimulationIn,
    p: ApiPrincipal = Depends(require("admin")),
    c: Container = Depends(container),
    s: Session = Depends(db),
) -> dict:
    """Generate seeded synthetic calls and push them through the real ingestion pipeline."""
    run = run_simulation(
        s,
        c.queue,
        c.processor,
        p,
        body.calls,
        body.seed,
        body.adversarial_ratio,
        body.duplicate_ratio,
        body.reorder_ratio,
        body.days,
    )
    s.commit()
    return _run_summary(run) | {"score": score_simulation(s, run)}


@router.get("/simulations/{run_id}")
def get_simulation(run_id: str, p: ApiPrincipal = Depends(require("viewer")), s: Session = Depends(db)) -> dict:
    run = _get(s, p.tenant_id, run_id)
    return _run_summary(run) | ({"score": score_simulation(s, run)} if run.kind == "simulation" else {})


@router.post("/benchmarks/run", status_code=status.HTTP_201_CREATED)
def benchmark(body: BenchmarkIn, p: ApiPrincipal = Depends(require("admin")), s: Session = Depends(db)) -> dict:
    """In-process detector comparison on seeded synthetic calls (no DB writes except the run record)."""
    res = run_detector_benchmark(
        body.calls, body.seed, body.adversarial_ratio, body.duplicate_ratio, body.reorder_ratio, configs=body.configs
    )
    run = BenchmarkRun(
        tenant_id=p.tenant_id,
        kind="detector",
        config=body.model_dump(),
        results=res,
        environment=environment(),
        created_by=p.key_id,
    )
    s.add(run)
    s.flush()
    return _run_summary(run)


@router.get("/benchmarks")
def list_runs(p: ApiPrincipal = Depends(require("viewer")), s: Session = Depends(db), limit: int = 50) -> dict:
    rows = s.scalars(
        select(BenchmarkRun)
        .where(BenchmarkRun.tenant_id == p.tenant_id)
        .order_by(BenchmarkRun.created_at.desc())
        .limit(min(limit, 200))
    ).all()
    return {"items": [_run_summary(r) for r in rows]}


def _get(s: Session, tenant: str, run_id: str) -> BenchmarkRun:
    r = s.scalar(select(BenchmarkRun).where(BenchmarkRun.id == run_id, BenchmarkRun.tenant_id == tenant))
    if r is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "run not found")
    return r


@router.get("/benchmarks/{run_id}/export")
def export(
    run_id: str,
    format: Literal["json", "csv"] = "json",
    p: ApiPrincipal = Depends(require("viewer")),
    s: Session = Depends(db),
) -> Response:
    r = _get(s, p.tenant_id, run_id)
    summary = _run_summary(r)
    if r.kind == "simulation":
        summary["score"] = score_simulation(s, r)
    if format == "json":
        return Response(
            json.dumps(summary, default=str, indent=2),
            media_type="application/json",
            headers={"Content-Disposition": f'attachment; filename="voiceguard-{r.kind}-{r.id}.json"'},
        )
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(
        [
            "run_id",
            "kind",
            "config",
            "scope",
            "policy",
            "precision",
            "recall",
            "f1",
            "tp",
            "fp",
            "fn",
            "calls_per_second",
            "p50_ms",
            "p95_ms",
            "p99_ms",
        ]
    )
    blocks = summary["results"].get("configs", {}) if r.kind == "detector" else {"pipeline": summary["score"]}
    for name, b in blocks.items():
        thr = b.get("throughput", {})
        lat = b.get("latency_ms") or b.get("processing_latency_ms") or {}
        cl = b["call_level"]
        w.writerow(
            [
                r.id,
                r.kind,
                name,
                "call_level",
                "*",
                cl["precision"],
                cl["recall"],
                cl["f1"],
                cl["tp"],
                cl["fp"],
                cl["fn"],
                thr.get("calls_per_second"),
                lat.get("p50"),
                lat.get("p95"),
                lat.get("p99"),
            ]
        )
        for pid, m in b.get("per_policy", {}).items():
            w.writerow(
                [
                    r.id,
                    r.kind,
                    name,
                    "policy",
                    pid,
                    m["precision"],
                    m["recall"],
                    m["f1"],
                    m["tp"],
                    m["fp"],
                    m["fn"],
                    "",
                    "",
                    "",
                    "",
                ]
            )
    return Response(
        buf.getvalue(),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="voiceguard-{r.kind}-{r.id}.csv"'},
    )
