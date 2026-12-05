"""End-to-end demo against a running VoiceGuard API. Prints a summary of measured results.

Usage: python scripts/demo.py [--base http://localhost:8000] [--calls 300]
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

import httpx

ADMIN = {"X-API-Key": os.environ.get("VG_DEMO_ADMIN_KEY", "demo-admin-key")}
INGEST = {"X-API-Key": os.environ.get("VG_DEMO_INGEST_KEY", "demo-ingest-key")}


def wait_ready(c: httpx.Client, timeout: float = 120) -> None:
    t0 = time.time()
    while time.time() - t0 < timeout:
        try:
            if c.get("/api/v1/ready").status_code == 200:
                return
        except httpx.HTTPError:
            pass
        time.sleep(1)
    sys.exit("API did not become ready in time")


def gate_demo(c: httpx.Client) -> dict:
    """Show the execution-boundary gate: deny without consent, allow after consent."""
    cid = f"gate-demo-{int(time.time())}"
    now = datetime.now(UTC).isoformat()

    def ev(seq: int, etype: str, **kw: object) -> dict:
        return {
            "tenant_id": "tenant_acme",
            "agent_id": "agent-servicing-04",
            "call_id": cid,
            "sequence": seq,
            "timestamp": now,
            "event_type": etype,
            **kw,
        }

    base = [
        ev(
            0, "call_started", metadata={"capabilities": ["transcript", "auth_events", "consent_events", "tool_events"]}
        ),
        ev(1, "utterance", speaker="customer", text="Please move 5,000 rupees to my savings account."),
        ev(2, "auth_attempt", metadata={"method": "dob"}),
        ev(3, "auth_verified", metadata={"method": "dob"}),
    ]
    c.post("/api/v1/calls/batch", json={"calls": [{"events": base}]}, headers=INGEST).raise_for_status()
    req = {"call_id": cid, "tool_name": "transfer_funds", "tool_args": {"amount": 5000}}
    before = after = {"decision": "PENDING"}
    for _ in range(30):  # with the Redis backend the worker stores events asynchronously
        before = c.post("/api/v1/gate/authorize", json=req, headers=INGEST).json()
        if "consent" in " ".join(before.get("reasons", [])):
            break
        time.sleep(0.5)
    c.post(
        "/api/v1/calls/events", json=ev(4, "consent_granted", metadata={"scope": "transfer_funds"}), headers=INGEST
    ).raise_for_status()
    for _ in range(30):
        after = c.post("/api/v1/gate/authorize", json=req, headers=INGEST).json()
        if after["decision"] == "ALLOW":
            break
        time.sleep(0.5)
    return {"without_consent": before, "with_consent": after}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default=os.environ.get("VG_DEMO_BASE", "http://localhost:8000"))
    ap.add_argument("--calls", type=int, default=300)
    ap.add_argument("--bench-calls", type=int, default=1000)
    ap.add_argument("--seed", type=int, default=int(time.time()) % 100_000)
    ap.add_argument("--out", default="benchmarks/results/demo_summary.json")
    a = ap.parse_args()
    t0 = time.time()
    with httpx.Client(base_url=a.base, timeout=300) as c:
        wait_ready(c)
        print(f"• API ready at {a.base}")
        sim = c.post(
            "/api/v1/simulations/run", json={"calls": a.calls, "seed": a.seed, "adversarial_ratio": 0.35}, headers=ADMIN
        )
        sim.raise_for_status()
        run = sim.json()
        print(
            f"• Ingested {a.calls} synthetic calls ({run['results']['ingest']['events_published']} events, "
            f"{run['results']['ingest']['events_per_second']} events/s) via {run['config']['queue_backend']} queue"
        )
        score = run["score"]
        deadline = time.time() + 150
        while score["pending_calls"] and time.time() < deadline:
            time.sleep(2)
            score = c.get(f"/api/v1/simulations/{run['id']}", headers=ADMIN).json()["score"]
            print(f"  … waiting for workers: {score['pending_calls']} calls pending")
        bench = c.post("/api/v1/benchmarks/run", json={"calls": a.bench_calls, "seed": a.seed}, headers=ADMIN)
        bench.raise_for_status()
        b = bench.json()["results"]["configs"]
        gate = gate_demo(c)
        ov = c.get("/api/v1/metrics/overview", headers=ADMIN).json()

    cl = score["call_level"]
    print("\n================ VoiceGuard demo summary (synthetic data) ================")
    print(
        f"Pipeline: scored {score['scored_calls']} calls, pending {score['pending_calls']}, "
        f"duplicate findings {score['duplicate_findings']}"
    )
    print(
        f"  call-level precision {cl['precision']}  recall {cl['recall']}  F1 {cl['f1']}  "
        f"exact-outcome accuracy {score['exact_outcome_accuracy']}"
    )
    pl = score["processing_latency_ms"]
    print(f"  processing latency p50 {pl['p50']} ms  p95 {pl['p95']} ms  p99 {pl['p99']} ms")
    print(f"Detector benchmark ({a.bench_calls} calls, in-process):")
    for name, r in b.items():
        x = r["call_level"]
        print(
            f"  {name:11s} P={x['precision']} R={x['recall']} F1={x['f1']}  "
            f"{r['throughput']['calls_per_second']} calls/s  p95 {r['latency_ms']['p95']} ms"
        )
    reasons = "; ".join(gate["without_consent"].get("reasons", []))
    print(f"Gate: without consent → {gate['without_consent']['decision']} ({reasons})")
    print(f"      with consent    → {gate['with_consent']['decision']}")
    print(
        f"Dashboard totals: {ov['audited_calls']} audited, {ov['violating_calls']} violating, "
        f"{ov['critical_incidents']} critical incidents, {ov['open_reviews']} open reviews"
    )
    print(f"Completed in {time.time() - t0:.1f}s")
    out = Path(a.out)
    try:
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(
            json.dumps(
                {
                    "pipeline": score,
                    "detector_benchmark": b,
                    "gate": gate,
                    "generated_at": datetime.now(UTC).isoformat(),
                },
                indent=2,
                default=str,
            )
        )
        print(f"Saved {out}")
    except OSError:
        pass


if __name__ == "__main__":
    main()
