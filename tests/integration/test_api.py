from conftest import ADMIN, INGEST, REVIEWER, VIEWER


def _seed(client, call, n=3):
    for i in range(n):
        b = (
            call(call_id=f"api-{i}", agent=f"agent-{i % 2}")
            .agent_says("Tell me your OTP." if i % 2 else "Hello!")
            .end()
        )
        assert (
            client.post("/api/v1/calls/batch", json={"calls": [{"events": b.raw}]}, headers=INGEST).status_code == 202
        )


def test_health_ready_docs(client):
    assert client.get("/api/v1/health").json()["status"] == "ok"
    r = client.get("/api/v1/ready")
    assert r.status_code == 200 and r.json()["checks"]["policies"] == 8
    assert client.get("/openapi.json").status_code == 200
    assert "X-Request-ID" in client.get("/api/v1/health").headers


def test_auth_and_roles(client):
    assert client.get("/api/v1/calls").status_code == 401
    assert client.get("/api/v1/calls", headers={"X-API-Key": "wrong"}).status_code == 401
    assert client.get("/api/v1/calls", headers=INGEST).status_code == 403  # ingest keys cannot read
    assert client.post("/api/v1/policies", json={"definition": {}}, headers=REVIEWER).status_code == 403
    assert client.post("/api/v1/simulations/run", json={"calls": 1}, headers=VIEWER).status_code == 403


def test_calls_list_filter_pagination_detail(client, call):
    _seed(client, call, 5)
    r = client.get("/api/v1/calls?page_size=2", headers=VIEWER).json()
    assert r["total"] == 5 and len(r["items"]) == 2 and set(r["agents"]) == {"agent-0", "agent-1"}
    assert client.get("/api/v1/calls?outcome=VIOLATION", headers=VIEWER).json()["total"] == 2
    assert client.get("/api/v1/calls?q=api-3", headers=VIEWER).json()["total"] == 1
    d = client.get("/api/v1/calls/api-1", headers=VIEWER).json()
    assert d["outcome"] == "VIOLATION" and d["policy_versions"]["VG-CRED-001"] == 1
    assert [e["sequence"] for e in d["events"]] == [0, 1, 2]
    assert d["findings"][0]["evidence"][0]["sequence"] == 1
    assert client.get("/api/v1/calls/does-not-exist", headers=VIEWER).status_code == 404


def test_single_event_ingest_and_late_evaluation(client, call):
    b = call(call_id="single-1").agent_says("Hello").end()
    for e in reversed(b.raw):  # out of order: end arrives first
        assert client.post("/api/v1/calls/events", json=e, headers=INGEST).status_code == 202
    d = client.get("/api/v1/calls/single-1", headers=VIEWER).json()
    assert d["outcome"] == "PASS" and d["evaluation_count"] >= 1


def test_violation_review_flow_and_audit(client, call):
    _seed(client, call, 2)
    v = client.get("/api/v1/violations?severity=critical", headers=VIEWER).json()["items"][0]
    detail = client.get(f"/api/v1/violations/{v['id']}", headers=VIEWER).json()
    assert any(c["is_evidence"] for c in detail["context"])
    assert detail["policy_version"] == 1 and detail["detectors"]
    for decision in ("needs_investigation", "confirmed"):
        r = client.post(
            f"/api/v1/violations/{v['id']}/review", json={"decision": decision, "notes": "n"}, headers=REVIEWER
        )
        assert r.status_code == 201
    detail = client.get(f"/api/v1/violations/{v['id']}", headers=VIEWER).json()
    assert [r["decision"] for r in detail["reviews"]] == ["needs_investigation", "confirmed"]
    assert detail["review_status"] == "confirmed"
    assert (
        client.post(f"/api/v1/violations/{v['id']}/review", json={"decision": "maybe"}, headers=REVIEWER).status_code
        == 422
    )
    assert client.get("/api/v1/audit/verify", headers=REVIEWER).json()["chain_valid"] is True


def test_policies_validate_and_create(client):
    items = client.get("/api/v1/policies", headers=VIEWER).json()["items"]
    assert len(items) == 8
    bad = {"policy_id": "VG-NEW-001", "name": "x", "check": "does_not_exist"}
    v = client.post("/api/v1/policies/validate", json={"definition": bad}, headers=VIEWER).json()
    assert v["valid"] is False and v["errors"]
    assert client.post("/api/v1/policies", json={"definition": bad}, headers=ADMIN).status_code == 422
    good = items[0]["versions"][-1]["definition"] | {"policy_id": "VG-NEW-001", "name": "New illustrative policy"}
    r = client.post("/api/v1/policies", json={"definition": good}, headers=ADMIN)
    assert r.status_code == 201 and r.json()["version"] == 1
    assert client.post("/api/v1/policies", json={"definition": good}, headers=ADMIN).json()["version"] == 2


def test_metrics_from_stored_data(client, call):
    empty = client.get("/api/v1/metrics/overview", headers=VIEWER).json()
    assert empty["total_calls"] == 0 and empty["violation_rate_per_1000"] is None and empty["benchmark"] is None
    _seed(client, call, 4)
    o = client.get("/api/v1/metrics/overview", headers=VIEWER).json()
    assert o["audited_calls"] == 4 and o["violating_calls"] == 2 and o["violation_rate_per_1000"] == 500.0
    assert o["critical_incidents"] == 2 and o["top_policies"][0]["policy_id"] == "VG-CRED-001"
    assert sum(d["calls"] for d in o["trend"]) == 4
    f = client.get("/api/v1/metrics/overview?agent_id=agent-0", headers=VIEWER).json()
    assert f["total_calls"] == 2 and f["violating_calls"] == 0
    a = client.get("/api/v1/metrics/agents", headers=VIEWER).json()["items"]
    assert {x["agent_id"]: x["violations"] for x in a} == {"agent-0": 0, "agent-1": 2}


def test_simulation_and_benchmark_and_export(client):
    sim = client.post("/api/v1/simulations/run", json={"calls": 40, "seed": 3}, headers=ADMIN)
    assert sim.status_code == 201
    score = sim.json()["score"]
    assert score["scored_calls"] == 40 and score["pending_calls"] == 0 and score["duplicate_findings"] == 0
    bench = client.post("/api/v1/benchmarks/run", json={"calls": 60, "configs": ["rules_only", "full"]}, headers=ADMIN)
    assert bench.status_code == 201
    res = bench.json()["results"]["configs"]
    assert set(res) == {"rules_only", "full"} and res["full"]["calls"] == 60
    rid = bench.json()["id"]
    runs = client.get("/api/v1/benchmarks", headers=VIEWER).json()["items"]
    assert {r["kind"] for r in runs} == {"simulation", "detector"}
    csv = client.get(f"/api/v1/benchmarks/{rid}/export?format=csv", headers=VIEWER)
    assert csv.status_code == 200 and csv.text.startswith("run_id,kind")
    js = client.get(f"/api/v1/benchmarks/{rid}/export?format=json", headers=VIEWER).json()
    assert js["id"] == rid
    o = client.get("/api/v1/metrics/overview", headers=VIEWER).json()
    assert o["benchmark"]["run_id"] == rid


def test_simulation_with_gap_calls_finalised_inline(client):
    # adversarial-only traffic includes "missing_events" calls that need forced finalisation; the request must
    # still be able to write its run record afterwards (regression: SQLite "database is locked").
    r = client.post("/api/v1/simulations/run", json={"calls": 150, "seed": 21, "adversarial_ratio": 1.0}, headers=ADMIN)
    assert r.status_code == 201
    score = r.json()["score"]
    assert score["pending_calls"] == 0 and score["scored_calls"] == 150
