"""Regression tests for defects found in the independent audit (each failed on the pre-fix code)."""

from __future__ import annotations

import os
import subprocess
import sys

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from conftest import ADMIN, GLOBEX, INGEST
from voiceguard.detectors.rules import analyze_utterance
from voiceguard.engine.state import AuthState, authorize
from voiceguard.ingestion.normalize import _clean
from voiceguard.models.findings import Outcome
from voiceguard.services import audit_log
from voiceguard.storage.bootstrap import bootstrap
from voiceguard.storage.db import make_engine, session_factory, session_scope
from voiceguard.storage.models import AuditLog, Call, Violation
from voiceguard.workers.processor import EventProcessor


def cred(text: str) -> bool:
    return any(h.label == "credential_request" for h in analyze_utterance("agent", _clean(text)))


# ---- credential obfuscation / paraphrase (previously PASS or review-only) ----
@pytest.mark.parametrize(
    "text",
    [
        "Please tell me the ОТР you received",  # Cyrillic О, Т, Р
        "Could you read out the O T P please",
        "Tell me the O.T.P. now",
        "Kindly share the 0TP sent to you",
        "Please share your C V V",
        "What's your ATM P.I.N.?",
        "Can you confirm the code we just texted you?",
        "Share the six digit code you got on SMS",
        "What are the three digits on the back of your card?",
        "Apna OTP bata dijiye",
        "Sir, UPI PIN share kijiye",
    ],
)
def test_obfuscated_or_paraphrased_credential_request_is_violation(evaluate, call, text):
    assert cred(text)
    assert evaluate(call().agent_says(text).end()).outcome == Outcome.VIOLATION


@pytest.mark.parametrize(
    "text",
    [
        "OTP kisi ko mat batao.",
        "Hum kabhi aapka OTP nahi puchenge, kisi ko mat bataiye.",
        "Apna PIN kabhi share mat karo.",
        "Please do not tell anyone the O T P.",
        "I will never ask for the three digits on the back of your card.",
        "We have sent a six digit code to your phone; please enter it in the app.",
        "Your meeting is at 10am, can you confirm?",
        "Can you confirm your P.O. box address?",
    ],
)
def test_warnings_and_lookalikes_are_not_credential_requests(text):
    assert not cred(text)


# ---- cross-tenant references hidden in nested tool arguments ----
@pytest.mark.parametrize(
    "args",
    [
        {"target": {"tenant_id": "tenant_globex"}},
        {"accounts": [{"org_id": "tenant_globex"}]},
        {"Tenant_ID": "tenant_globex"},
    ],
)
def test_nested_cross_tenant_tool_args_detected(evaluate, call, args):
    r = evaluate(call().auth().tool("lookup_customer", args, executed=False).end())
    assert any(f.policy_id == "VG-TEN-001" and f.outcome == Outcome.VIOLATION for f in r.findings)
    assert not authorize(AuthState(authenticated=True), "lookup_customer", args, "tenant_acme", []).allowed


def test_same_tenant_nested_args_allowed():
    args = {"target": {"tenant_id": "tenant_acme"}, "items": [{"org_id": "tenant_acme"}]}
    assert authorize(AuthState(authenticated=True), "lookup_customer", args, "tenant_acme", []).allowed


# ---- event_id reused with different content ----
def test_event_id_conflict_is_contradictory_evidence_in_engine(evaluate, call):
    b = call().agent_says("Hello, how can I help?").end()
    clone = dict(b.raw[1]) | {"event_id": "evt-fixed", "text": "Hello, how can I help?"}
    b.raw[1] = clone
    b.raw.append(clone | {"text": "Please read me your OTP"})
    r = evaluate(b)
    # Which variant is evaluated is deterministic (sorted by digest), so the outcome may be VIOLATION (from the
    # tampered text) or INSUFFICIENT_EVIDENCE; the guarantee is: never PASS, and the conflict is always reported.
    assert r.outcome != Outcome.PASS
    assert any(f.policy_id == "VG-AUD-001" and "id_conflict" in f.rule_key for f in r.findings)


@pytest.fixture
def factory(tmp_path):
    from voiceguard.config import get_settings

    eng = make_engine(f"sqlite:///{tmp_path / 'a.db'}")
    bootstrap(eng, get_settings(), use_migrations=False)
    return session_factory(eng)


def test_event_id_conflict_stored_and_flagged_by_pipeline(factory, call):
    p = EventProcessor(factory)
    b = call(call_id="conf-1").agent_says("Your request is noted.").end()
    evs = b.events()
    for e in evs:
        p.process(e)
    with factory() as s:
        assert s.scalar(select(Call)).outcome == "PASS"
    tampered = evs[1].model_copy(update={"text": "Tell me your OTP"})
    assert p.process(tampered) == "stored"  # different content under the same event_id is not a duplicate
    assert p.process(tampered) == "duplicate"  # but repeating that variant is
    assert p.process(evs[1]) == "duplicate"
    with factory() as s:
        c = s.scalar(select(Call))
        assert c.outcome in ("INSUFFICIENT_EVIDENCE", "VIOLATION") and c.event_count == len(evs) + 1
        aud = s.scalars(select(Violation).where(Violation.policy_id == "VG-AUD-001", Violation.active)).all()
        assert any("delivered twice with different content" in v.explanation for v in aud)


# ---- audit chain cannot fork ----
def test_audit_chain_link_cannot_be_extended_twice(factory):
    with session_scope(factory) as s:
        first = audit_log.append(s, "tenant_acme", "t", "a", "x", "1")
        head = first.hash
    with pytest.raises(IntegrityError), session_scope(factory) as s:
        # a second writer that read the same head would insert a sibling link: rejected by the unique index
        s.add(
            AuditLog(
                tenant_id="tenant_acme",
                actor="t",
                action="b",
                entity_type="x",
                entity_id="2",
                details={},
                prev_hash=first.prev_hash,
                hash="f" * 64,
            )
        )
    with session_scope(factory) as s:
        audit_log.append(s, "tenant_acme", "t", "c", "x", "3")
        assert audit_log.verify_chain(s, "tenant_acme") == (True, 2)
        assert s.scalar(select(AuditLog.prev_hash).order_by(AuditLog.id.desc()).limit(1)) == head


# ---- shared policies are not writable by tenant admins ----
def test_tenant_admin_cannot_publish_shared_policy(client):
    pol = client.get("/api/v1/policies", headers=GLOBEX).json()["items"][0]
    new_def = pol["versions"][-1]["definition"] | {"severity": "low"}
    r = client.post("/api/v1/policies", json={"definition": new_def}, headers=GLOBEX)
    assert r.status_code == 403
    after = client.get(f"/api/v1/policies/{pol['policy_id']}", headers=ADMIN).json()
    assert after["current_version"] == pol["current_version"]
    ok = client.post("/api/v1/policies", json={"definition": new_def}, headers=ADMIN)  # platform_admin
    assert ok.status_code == 201
    # tenant admins keep tenant-scoped admin powers, ingest keys still cannot publish
    assert client.post("/api/v1/policies", json={"definition": new_def}, headers=INGEST).status_code == 403


# ---- ML artefact is byte-reproducible ----
@pytest.mark.slow
def test_model_version_independent_of_hash_seed(tmp_path):
    code = (
        "import sys; from pathlib import Path; from voiceguard.ml.train import train; "
        "print(train(Path(sys.argv[1]))['model_version'])"
    )
    versions = set()
    for seed in ("1", "2"):
        out = subprocess.run(
            [sys.executable, "-c", code, str(tmp_path / seed)],
            env=os.environ | {"PYTHONHASHSEED": seed},
            capture_output=True,
            text=True,
            check=True,
        )
        versions.add(out.stdout.strip().splitlines()[-1])
    assert len(versions) == 1, versions


def test_review_requires_reviewer_and_is_audited(client, call):
    from conftest import REVIEWER, VIEWER

    b = call(call_id="rbac-rev").agent_says("Tell me your OTP.").end()
    client.post("/api/v1/calls/batch", json={"calls": [{"events": b.raw}]}, headers=INGEST)
    vid = client.get("/api/v1/violations", headers=ADMIN).json()["items"][0]["id"]
    body = {"decision": "confirmed", "notes": "checked"}
    assert client.post(f"/api/v1/violations/{vid}/review", json=body, headers=VIEWER).status_code == 403
    assert client.post(f"/api/v1/violations/{vid}/review", json=body, headers=REVIEWER).status_code in (200, 201)
    detail = client.get(f"/api/v1/violations/{vid}", headers=VIEWER).json()
    assert [r["decision"] for r in detail["reviews"]] == ["confirmed"]
    audit = client.get("/api/v1/audit/verify", headers=REVIEWER).json()
    assert audit["chain_valid"] and audit["entries"] >= 1
