"""Locust load test: realistic voice-agent event ingestion plus dashboard reads.

Each simulated platform user uploads complete synthetic calls (batch endpoint) and posts individual events,
with a small share of dashboard queries. Run via `make load-test`.

Target workload: 100,000 calls/day ≈ 1.16 call starts/s on average. With ~12 events/call that is ≈ 14
events/s average; peak multipliers (e.g. 10x) are explored with the -u / -r Locust settings.
"""

from __future__ import annotations

import itertools
import os
import random

from locust import HttpUser, between, events, task

from voiceguard.simulation.generator import generate_calls

INGEST = {"X-API-Key": os.environ.get("VG_LOAD_INGEST_KEY", "demo-ingest-key")}
VIEWER = {"X-API-Key": os.environ.get("VG_LOAD_VIEWER_KEY", "demo-viewer-key")}
_counter = itertools.count()


@events.init_command_line_parser.add_listener
def _args(parser) -> None:  # noqa: ANN001
    parser.add_argument("--adversarial", type=float, default=0.3)


class VoicePlatform(HttpUser):
    wait_time = between(0.05, 0.3)

    def on_start(self) -> None:
        self.seed = random.randrange(1_000_000_000)

    def _call(self) -> list[dict]:
        n = next(_counter)
        c = next(
            generate_calls(
                1,
                seed=self.seed + n,
                adversarial_ratio=self.environment.parsed_options.adversarial,
                run_tag=f"load{self.seed}-{n}",
            )
        )
        return c.events

    @task(6)
    def upload_call(self) -> None:
        self.client.post(
            "/api/v1/calls/batch", json={"calls": [{"events": self._call()}]}, headers=INGEST, name="POST /calls/batch"
        )

    @task(3)
    def stream_events(self) -> None:
        for e in self._call():
            self.client.post("/api/v1/calls/events", json=e, headers=INGEST, name="POST /calls/events")

    @task(1)
    def dashboard(self) -> None:
        self.client.get("/api/v1/metrics/overview", headers=VIEWER, name="GET /metrics/overview")
