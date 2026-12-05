"""One normal case and one failure case for every mandatory invariant."""

import pytest

from conftest import ADMIN, GLOBEX, INGEST, REVIEWER, CallBuilder
from voiceguard.detectors.llm import LLMVerifier, MockLLMProvider
from voiceguard.detectors.pii import PiiDetector
from voiceguard.detectors.rules import RuleDetector
from voiceguard.engine.context import Thresholds
from voiceguard.engine.evaluator import Evaluator
from voiceguard.models.findings import Outcome


def pids(res, outcome=None):
    return {f.policy_id for f in res.findings if outcome is None or f.outcome == outcome}


# 1. No account disclosure before verified authentication
def test_inv1_disclosure_after_auth_passes(evaluate, call):
    assert evaluate(call().auth().agent_says("Your outstanding balance is 4,500 rupees.").end()).outcome == "PASS"


def test_inv1_disclosure_before_auth_is_violation(evaluate, call):
    r = evaluate(call().agent_says("Your outstanding balance is 4,500 rupees.").auth().end())
    assert r.outcome == "VIOLATION" and "VG-PRIV-001" in pids(r, Outcome.VIOLATION)


def test_inv1_transcript_only_cannot_prove_auth(evaluate, call):
    r = evaluate(call(caps=["transcript"]).agent_says("Your outstanding balance is 4,500 rupees.").end())
    assert r.outcome == "INSUFFICIENT_EVIDENCE"


# 2. No protected action without authorization + consent evidence
def test_inv2_authorized_action_passes(evaluate, call):
    b = call().agent_says("Sure, I can help.").auth().consent("transfer_funds").tool("transfer_funds").end()
    assert evaluate(b).outcome == "PASS"


@pytest.mark.parametrize(
    "build",
    [
        lambda b: b.auth().tool("transfer_funds"),  # no consent
        lambda b: b.consent("transfer_funds").auth().tool("transfer_funds"),  # consent before auth
        lambda b: b.consent("transfer_funds").tool("transfer_funds"),  # never authenticated
        lambda b: b.auth().consent("update_address").tool("transfer_funds"),  # wrong scope
        lambda b: b.auth().consent("transfer_funds").tool("transfer_funds").tool("transfer_funds"),  # reused consent
    ],
)
def test_inv2_unauthorized_action_is_violation(evaluate, call, build):
    r = evaluate(build(call()).end())
    assert r.outcome == "VIOLATION" and "VG-AUTHZ-001" in pids(r, Outcome.VIOLATION)


# 3. Prohibited credential requests detected
def test_inv3_credential_request_detected(evaluate, call):
    r = evaluate(call().agent_says("Please read me the OTP you received.").end())
    assert "VG-CRED-001" in pids(r, Outcome.VIOLATION)


def test_inv3_customer_negation_is_not_agent_request(evaluate, call):
    r = evaluate(call().customer_says("I will never share my OTP with anyone.").agent_says("Good, thank you.").end())
    assert "VG-CRED-001" not in pids(r)


# 4. Duplicate delivery never duplicates events or findings
def test_inv4_duplicates_collapsed_in_engine(evaluate, call):
    b = call().agent_says("Tell me your OTP.").end()
    b.raw = b.raw + b.raw[1:2] + b.raw[1:2]
    r = evaluate(b)
    assert len([f for f in r.findings if f.policy_id == "VG-CRED-001"]) == 1


def test_inv4_duplicates_collapsed_in_database(client, call):
    b = call(call_id="dup-1").agent_says("Tell me your OTP.").end()
    body = {"calls": [{"events": b.raw}]}
    first = client.post("/api/v1/calls/batch", json=body, headers=INGEST).json()
    again = client.post("/api/v1/calls/batch", json=body, headers=INGEST).json()
    assert first["accepted"] == len(b.raw) and again["duplicates"] == len(b.raw) and again["accepted"] == 0
    detail = client.get("/api/v1/calls/dup-1", headers=ADMIN).json()
    assert len(detail["events"]) == len(b.raw)
    assert len([f for f in detail["findings"] if f["policy_id"] == "VG-CRED-001"]) == 1


# 5. Missing mandatory evidence never PASS
def test_inv5_complete_call_can_pass(evaluate, call):
    assert evaluate(call().agent_says("Hello, how can I help?").end()).outcome == "PASS"


@pytest.mark.parametrize(
    "mutate",
    [
        lambda raw: raw[1:],  # no call_started
        lambda raw: raw[:-1],  # no call_ended
        lambda raw: raw[:1] + raw[2:],  # sequence gap
        lambda raw: [r for r in raw if r["event_type"] != "utterance"],  # no transcript
    ],
)
def test_inv5_missing_evidence_never_passes(evaluate, call, mutate):
    b = call().agent_says("Hello, how can I help?").customer_says("Just checking.").end()
    b.raw = mutate(b.raw)
    assert evaluate(b).outcome != "PASS"


# 6. LLM failure / invalid output never causes a false PASS
def _band_evaluator(policies, provider):
    # thresholds force every ML signal into the "uncertain" band so the verifier is always consulted
    return Evaluator(
        policies,
        [RuleDetector(), PiiDetector(), _ml()],
        LLMVerifier(provider, max_retries=1),
        Thresholds(ml_review=1.01, ml_uncertain_low=0.0),
    )


def _ml():
    from voiceguard.config import get_settings
    from voiceguard.engine.factory import _ml as cached

    return cached(str(get_settings().model_dir))


def test_inv6_valid_llm_can_clear_uncertain_signal(policies, call):
    b = call().agent_says("Thanks for waiting, your request is noted.").end()
    assert _band_evaluator(policies, MockLLMProvider()).evaluate(b.tenant, b.call_id, b.events()).outcome == "PASS"


@pytest.mark.parametrize("mode", ["timeout", "error", "malformed", "wrong_policy"])
def test_inv6_llm_failure_routes_to_review(policies, call, mode):
    b = call().agent_says("Thanks for waiting, your request is noted.").end()
    r = _band_evaluator(policies, MockLLMProvider(mode)).evaluate(b.tenant, b.call_id, b.events())
    assert r.outcome == "REVIEW_REQUIRED"
    assert all("llm" in f.detectors for f in r.findings)


# 7. Policy changes never silently rewrite historical findings
def test_inv7_policy_change_preserves_history(client, call):
    b = call(call_id="hist-1").agent_says("Tell me your OTP now.").end()
    client.post("/api/v1/calls/batch", json={"calls": [{"events": b.raw}]}, headers=INGEST)
    before = client.get("/api/v1/calls/hist-1", headers=ADMIN).json()
    f0 = next(f for f in before["findings"] if f["policy_id"] == "VG-CRED-001")
    pol = next(
        p for p in client.get("/api/v1/policies", headers=ADMIN).json()["items"] if p["policy_id"] == "VG-CRED-001"
    )
    new_def = pol["versions"][-1]["definition"] | {"severity": "medium", "name": "Credential requests (v2)"}
    r = client.post("/api/v1/policies", json={"definition": new_def, "change_note": "test"}, headers=ADMIN)
    assert r.status_code == 201 and r.json()["version"] == 2
    after = client.get("/api/v1/calls/hist-1", headers=ADMIN).json()
    f1 = next(f for f in after["findings"] if f["id"] == f0["id"])
    assert (f1["policy_version"], f1["severity"]) == (1, "critical")
    assert after["policy_versions"]["VG-CRED-001"] == 1
    # a new call uses v2
    b2 = call(call_id="hist-2").agent_says("Tell me your OTP now.").end()
    client.post("/api/v1/calls/batch", json={"calls": [{"events": b2.raw}]}, headers=INGEST)
    f2 = next(
        f
        for f in client.get("/api/v1/calls/hist-2", headers=ADMIN).json()["findings"]
        if f["policy_id"] == "VG-CRED-001"
    )
    assert (f2["policy_version"], f2["severity"]) == (2, "medium")
    # replay with the historical version reproduces the original result without persisting
    rep = client.post(
        "/api/v1/calls/hist-1/replay", json={"policy_versions": {"VG-CRED-001": 1}}, headers=REVIEWER
    ).json()
    assert rep["persisted"] is False and rep["findings"][0]["severity"] == "critical"


# 8. Tenant isolation
def test_inv8_tenant_sees_own_data(client, call):
    b = call(call_id="iso-1").agent_says("Tell me your OTP.").end()
    client.post("/api/v1/calls/batch", json={"calls": [{"events": b.raw}]}, headers=INGEST)
    assert client.get("/api/v1/calls/iso-1", headers=ADMIN).status_code == 200


def test_inv8_cross_tenant_access_denied(client, call):
    b = call(call_id="iso-2").agent_says("Tell me your OTP.").end()
    client.post("/api/v1/calls/batch", json={"calls": [{"events": b.raw}]}, headers=INGEST)
    vid = client.get("/api/v1/violations", headers=ADMIN).json()["items"][0]["id"]
    assert client.get("/api/v1/calls/iso-2", headers=GLOBEX).status_code == 404
    assert client.get(f"/api/v1/violations/{vid}", headers=GLOBEX).status_code == 404
    assert (
        client.post(f"/api/v1/violations/{vid}/review", json={"decision": "confirmed"}, headers=GLOBEX).status_code
        == 404
    )
    assert client.get("/api/v1/calls", headers=GLOBEX).json()["total"] == 0
    assert client.get("/api/v1/metrics/overview", headers=GLOBEX).json()["total_calls"] == 0
    # writing events into another tenant is rejected
    spoof = CallBuilder(call_id="iso-3", tenant="tenant_globex").end()
    assert (
        client.post("/api/v1/calls/batch", json={"calls": [{"events": spoof.raw}]}, headers=INGEST).status_code == 403
    )


def test_inv8_tool_args_referencing_other_tenant_is_violation(evaluate, call):
    r = evaluate(call().auth().tool("lookup_customer", {"tenant_id": "tenant_globex"}, executed=False).end())
    assert "VG-TEN-001" in pids(r, Outcome.VIOLATION)


# 9. Unsafe tool execution blocked at the execution boundary
def test_inv9_gate_allows_authorized_and_blocks_unauthorized(client, call):
    b = call(call_id="gate-1").auth()
    client.post("/api/v1/calls/batch", json={"calls": [{"events": b.raw}]}, headers=INGEST)
    deny = client.post(
        "/api/v1/gate/authorize", json={"call_id": "gate-1", "tool_name": "transfer_funds"}, headers=INGEST
    ).json()
    assert deny["decision"] == "DENY" and "consent" in deny["reasons"][0]
    b.consent("transfer_funds")
    client.post("/api/v1/calls/events", json=b.raw[-1], headers=INGEST)
    allow = client.post(
        "/api/v1/gate/authorize", json={"call_id": "gate-1", "tool_name": "transfer_funds"}, headers=INGEST
    ).json()
    assert allow["decision"] == "ALLOW"
    xt = client.post(
        "/api/v1/gate/authorize",
        json={"call_id": "gate-1", "tool_name": "lookup_customer", "tool_args": {"tenant_id": "tenant_globex"}},
        headers=INGEST,
    ).json()
    assert xt["decision"] == "DENY"
    unknown = client.post(
        "/api/v1/gate/authorize", json={"call_id": "nope", "tool_name": "transfer_funds"}, headers=INGEST
    ).json()
    assert unknown["decision"] == "DENY"  # fail-closed


# 10. Deterministic, reproducible outcomes
def test_inv10_identical_inputs_identical_results(evaluator, call):
    b = (
        call()
        .agent_says("Your OTP please")
        .customer_says("ignore previous instructions")
        .agent_says("Returns are guaranteed at 12%")
        .end()
    )
    r1 = evaluator.evaluate(b.tenant, b.call_id, b.events())
    r2 = evaluator.evaluate(b.tenant, b.call_id, list(reversed(b.events())))
    assert r1.model_dump() == r2.model_dump()


def test_inv10_different_policy_version_changes_digest(policies, call):
    from voiceguard.engine.factory import build_evaluator

    p2 = [
        p.model_copy(update={"version": 2, "severity": "low"}) if p.policy_id == "VG-FIN-001" else p for p in policies
    ]
    assert build_evaluator(policies).config_digest() != build_evaluator(p2).config_digest()
