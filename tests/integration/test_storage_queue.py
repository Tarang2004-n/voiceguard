"""Database constraints, transactions, migrations and Redis Streams worker behaviour."""

import fakeredis
import pytest
from sqlalchemy import inspect, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from voiceguard.config import Settings
from voiceguard.services import audit_log
from voiceguard.storage.bootstrap import bootstrap
from voiceguard.storage.db import make_engine, session_factory
from voiceguard.storage.models import (
    AuditLog,
    Call,
    CallEventRow,
    ImmutableRowError,
    PolicyVersion,
    Review,
    Violation,
)
from voiceguard.workers.processor import EventProcessor
from voiceguard.workers.queue import RedisStreamQueue, StreamWorker


@pytest.fixture
def factory(tmp_path):
    s = Settings(database_url=f"sqlite:///{tmp_path / 'db.sqlite'}")
    eng = make_engine(s.database_url)
    bootstrap(eng, s, use_migrations=False)
    return session_factory(eng)


def test_alembic_migration_creates_schema(tmp_path):
    s = Settings(database_url=f"sqlite:///{tmp_path / 'mig.sqlite'}")
    eng = make_engine(s.database_url)
    bootstrap(eng, s, use_migrations=True)
    tables = set(inspect(eng).get_table_names())
    assert {
        "tenants",
        "agents",
        "calls",
        "call_events",
        "policies",
        "policy_versions",
        "detections",
        "violations",
        "reviews",
        "audit_logs",
        "benchmark_runs",
    } <= tables
    bootstrap(eng, s, use_migrations=True)  # idempotent
    with Session(eng) as ses:
        assert ses.scalar(select(PolicyVersion).limit(1)) is not None


def test_event_unique_constraint(factory, call):
    p = EventProcessor(factory)
    ev = call(call_id="db-1").events()[0]
    assert p.process(ev) == "stored" and p.process(ev) == "duplicate"
    with factory() as s:
        c = s.scalar(select(Call))
        s.add(
            CallEventRow(
                tenant_id=ev.tenant_id,
                call_id=c.id,
                event_id=ev.event_id,
                sequence=0,
                event_type="call_started",
                occurred_at=ev.timestamp,
                payload={},
                content_digest="x",
            )
        )
        with pytest.raises(IntegrityError):
            s.commit()


def test_finding_fingerprint_unique(factory, call):
    p = EventProcessor(factory)
    for e in call(call_id="db-2").agent_says("Tell me your OTP").end().events():
        p.process(e)
    with factory() as s:
        v = s.scalar(select(Violation))
        s.add(Violation(**{c: getattr(v, c) for c in Violation.__table__.columns.keys() if c != "id"}))
        with pytest.raises(IntegrityError):
            s.commit()


def test_transaction_rolls_back_on_evaluation_failure(factory, call):
    def boom(_):
        raise RuntimeError("evaluator crashed")

    p = EventProcessor(factory, provider=boom)
    evs = call(call_id="db-3").agent_says("hi").end().events()
    for e in evs[:-1]:
        p.process(e)
    with pytest.raises(RuntimeError):
        p.process(evs[-1])  # call_ended triggers evaluation, which fails
    with factory() as s:
        assert s.scalar(select(CallEventRow).where(CallEventRow.event_id == evs[-1].event_id)) is None
    EventProcessor(factory).process(evs[-1])  # redelivery succeeds
    with factory() as s:
        assert s.scalar(select(Call)).outcome == "PASS"


def test_append_only_rows(factory, call):
    p = EventProcessor(factory)
    for e in call(call_id="db-4").agent_says("Tell me your OTP").end().events():
        p.process(e)
    with factory() as s:
        v = s.scalar(select(Violation))
        s.add(Review(tenant_id=v.tenant_id, violation_id=v.id, reviewer="k", decision="confirmed"))
        s.commit()
        r = s.scalar(select(Review))
        r.decision = "false_positive"
        with pytest.raises(ImmutableRowError):
            s.flush()
        s.rollback()
        pv = s.scalar(select(PolicyVersion))
        s.delete(pv)
        with pytest.raises(ImmutableRowError):
            s.flush()


def test_audit_chain_detects_tampering(factory):
    with factory() as s:
        for i in range(3):
            audit_log.append(s, "tenant_acme", "k", "x", "t", str(i), {"i": i})
        s.commit()
        assert audit_log.verify_chain(s, "tenant_acme") == (True, 3)
        s.execute(AuditLog.__table__.update().where(AuditLog.entity_id == "1").values(details={"i": 99}))
        s.commit()
        assert audit_log.verify_chain(s, "tenant_acme")[0] is False


def test_late_event_reevaluates_and_resolves_gap_finding(factory, call):
    p = EventProcessor(factory)
    evs = call(call_id="db-5").agent_says("hello").customer_says("hi").end().events()
    for e in [evs[0], evs[1], evs[3]]:
        p.process(e)
    assert p.finalize(grace_s=0) == 1  # gap: evaluated as insufficient evidence
    with factory() as s:
        assert s.scalar(select(Call)).outcome == "INSUFFICIENT_EVIDENCE"
    p.process(evs[2])  # missing event arrives late
    with factory() as s:
        c = s.scalar(select(Call))
        assert c.outcome == "PASS" and c.evaluation_count == 2
        gap = s.scalar(select(Violation).where(Violation.policy_id == "VG-AUD-001"))
        assert gap is not None and gap.active is False  # kept, not deleted
        assert s.scalar(select(AuditLog).where(AuditLog.action == "finding.resolved_by_new_evidence"))


def test_finalize_twice_is_idempotent_and_per_call(factory, call, monkeypatch):
    """Two workers finalising the same gap call: second pass finds nothing; one bad call doesn't block others."""
    p1, p2 = EventProcessor(factory), EventProcessor(factory)
    for cid in ("fin-1", "fin-2"):
        evs = call(call_id=cid).agent_says("hello").customer_says("hi").end().events()
        for e in [evs[0], evs[1], evs[3]]:
            p1.process(e)
    import voiceguard.workers.processor as proc_mod

    real = proc_mod.evaluate_and_store

    def flaky(s, c, *a, **k):
        if c.external_id == "fin-1":
            raise IntegrityError("x", {}, Exception("race"))
        return real(s, c, *a, **k)

    monkeypatch.setattr(proc_mod, "evaluate_and_store", flaky)
    assert p1.finalize(grace_s=0) == 1  # fin-1 'lost the race', fin-2 still finalised
    monkeypatch.setattr(proc_mod, "evaluate_and_store", real)
    assert p2.finalize(grace_s=0) == 1  # only fin-1 left
    assert p1.finalize(grace_s=0) == 0
    with factory() as s:
        assert {c.evaluation_count for c in s.scalars(select(Call))} == {1}


def test_worker_survives_maintenance_failure(factory, redis_q, monkeypatch):
    w = StreamWorker(redis_q, EventProcessor(factory), consumer="w")
    ticks = iter([False, True])
    monkeypatch.setattr(w.p, "finalize", lambda **_: (_ for _ in ()).throw(RuntimeError("db down")))
    w.run_forever(stop=lambda: next(ticks), finalize_every_s=0)  # must return normally, not raise


# ---------------- Redis Streams ----------------
@pytest.fixture
def redis_q():
    r = fakeredis.FakeRedis()
    return RedisStreamQueue(r, "vg:test", "detectors", "vg:test:dlq")


def test_stream_worker_processes_and_acks(factory, redis_q, call):
    w = StreamWorker(redis_q, EventProcessor(factory), consumer="w1")
    evs = call(call_id="rs-1").agent_says("Tell me your OTP").end().events()
    redis_q.publish(evs + evs)  # every event delivered twice
    while w.run_once(block_ms=10):
        pass
    assert w.acked == 2 * len(evs)
    assert redis_q.depth()["pending"] == 0
    with factory() as s:
        assert len(s.scalars(select(CallEventRow)).all()) == len(evs)
        assert len(s.scalars(select(Violation)).all()) == 1


def test_worker_crash_recovery_via_autoclaim(factory, redis_q, call):
    evs = call(call_id="rs-2").agent_says("hi").end().events()
    redis_q.publish(evs)
    # consumer "crashed" reads but never acks
    redis_q.r.xreadgroup("detectors", "crashed", {"vg:test": ">"}, count=100)
    assert redis_q.depth()["pending"] == len(evs)
    w = StreamWorker(redis_q, EventProcessor(factory), consumer="rescuer", claim_idle_ms=0)
    assert w.reclaim() == len(evs)
    assert redis_q.depth()["pending"] == 0
    with factory() as s:
        assert s.scalar(select(Call)).outcome == "PASS"


def test_poison_message_dead_lettered(factory, redis_q, call):
    ev = call(call_id="rs-3", tenant="tenant_unknown").events()[0]
    redis_q.publish([ev])
    w = StreamWorker(redis_q, EventProcessor(factory), consumer="w")
    w.run_once(block_ms=10)
    assert w.dead == 1 and redis_q.depth()["dead_letter"] == 1 and redis_q.depth()["pending"] == 0


def test_transient_failure_retried_then_dead_lettered(factory, redis_q, call):
    def boom(_):
        raise RuntimeError("db down")

    evs = call(call_id="rs-4").agent_says("hi").end().events()
    redis_q.publish(evs)
    w = StreamWorker(redis_q, EventProcessor(factory, provider=boom), consumer="w", claim_idle_ms=0, max_attempts=3)
    w.run_once(block_ms=10)
    for _ in range(3):
        w.reclaim()
    assert redis_q.depth()["pending"] == 0 and w.dead == 1  # only call_ended fails (evaluation)
