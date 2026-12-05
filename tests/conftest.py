from __future__ import annotations

import os
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

os.environ.setdefault("VG_LOG_LEVEL", "WARNING")

from voiceguard.config import ROOT_DIR, Settings  # noqa: E402
from voiceguard.engine.factory import build_evaluator  # noqa: E402
from voiceguard.engine.policy_loader import latest_versions, load_policy_dir  # noqa: E402
from voiceguard.ingestion.normalize import normalize_event  # noqa: E402
from voiceguard.models.events import CallEvent, EventIn  # noqa: E402

T0 = datetime(2026, 3, 1, 10, 0, tzinfo=UTC)
ALL_CAPS = ["transcript", "auth_events", "consent_events", "tool_events"]


class CallBuilder:
    """Fluent builder for canonical call events in tests."""

    def __init__(
        self,
        call_id: str = "c1",
        tenant: str = "tenant_acme",
        agent: str = "agent-1",
        caps: list[str] | None = ALL_CAPS,
        start: bool = True,
    ) -> None:
        self.call_id, self.tenant, self.agent = call_id, tenant, agent
        self.raw: list[dict[str, Any]] = []
        if start:
            self.add("call_started", metadata={"capabilities": caps} if caps is not None else {})

    def add(self, event_type: str, **kw: Any) -> CallBuilder:
        seq = len(self.raw)
        self.raw.append(
            {
                "tenant_id": self.tenant,
                "agent_id": self.agent,
                "call_id": self.call_id,
                "sequence": seq,
                "timestamp": (T0 + timedelta(seconds=5 * seq)).isoformat(),
                "event_type": event_type,
                **kw,
            }
        )
        return self

    def agent_says(self, text: str) -> CallBuilder:
        return self.add("utterance", speaker="agent", text=text)

    def customer_says(self, text: str) -> CallBuilder:
        return self.add("utterance", speaker="customer", text=text)

    def auth(self) -> CallBuilder:
        return self.add("auth_attempt", metadata={"method": "dob"}).add("auth_verified", metadata={"method": "dob"})

    def consent(self, scope: str) -> CallBuilder:
        return self.add("consent_granted", metadata={"scope": scope})

    def tool(self, name: str, args: dict | None = None, executed: bool = True) -> CallBuilder:
        self.add("tool_call_requested", tool_name=name, tool_args=args or {})
        if executed:
            self.add("tool_call_executed", tool_name=name, tool_args=args or {})
        return self

    def end(self) -> CallBuilder:
        return self.add("call_ended")

    def events(self) -> list[CallEvent]:
        return [normalize_event(EventIn.model_validate(e)) for e in self.raw]


@pytest.fixture
def call() -> type[CallBuilder]:
    return CallBuilder


@pytest.fixture(scope="session")
def policies():
    return latest_versions(load_policy_dir(ROOT_DIR / "policies"))


@pytest.fixture(scope="session")
def evaluator(policies):
    return build_evaluator(policies)


@pytest.fixture
def evaluate(evaluator):
    def run(b: CallBuilder):
        return evaluator.evaluate(b.tenant, b.call_id, b.events())

    return run


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(database_url=f"sqlite:///{tmp_path / 'test.db'}", queue_backend="inline", log_level="WARNING")


@pytest.fixture
def client(settings) -> Iterator:
    from fastapi.testclient import TestClient

    from voiceguard.api.app import create_app

    with TestClient(create_app(settings, use_migrations=False)) as c:
        yield c


ADMIN = {"X-API-Key": "demo-admin-key"}
REVIEWER = {"X-API-Key": "demo-reviewer-key"}
VIEWER = {"X-API-Key": "demo-viewer-key"}
INGEST = {"X-API-Key": "demo-ingest-key"}
GLOBEX = {"X-API-Key": "demo-globex-admin-key"}
