"""Small, fast performance smoke tests (the large runs live in `make benchmark` / `make load-test`)."""

from voiceguard.simulation.benchmark import run_detector_benchmark
from voiceguard.simulation.generator import generate_calls


def test_generator_is_deterministic():
    a = [c.events for c in generate_calls(30, seed=5)]
    b = [c.events for c in generate_calls(30, seed=5)]
    assert a == b and a != [c.events for c in generate_calls(30, seed=6)]


def test_benchmark_runs_and_reports_measured_values():
    r = run_detector_benchmark(calls=150, seed=2, configs=["rules_only", "full"])
    for cfg in ("rules_only", "full"):
        b = r["configs"][cfg]
        assert b["calls"] == 150 and b["throughput"]["calls_per_second"] > 0
        assert b["latency_ms"]["p50"] is not None and b["latency_ms"]["p99"] >= b["latency_ms"]["p50"]
        assert sum(map(sum, b["confusion_matrix"]["matrix"])) == 150
    # every adversarial scenario with a ground-truth violation must be caught by the full stack
    assert r["configs"]["full"]["call_level"]["fn"] == 0
