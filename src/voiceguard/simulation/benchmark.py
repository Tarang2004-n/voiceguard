"""Detector-quality and throughput benchmarks on seeded synthetic calls (measured, never fabricated)."""

from __future__ import annotations

import os
import platform
import time
from collections import Counter
from collections.abc import Iterable
from concurrent.futures import ProcessPoolExecutor
from typing import Any

import psutil

from voiceguard.config import get_settings
from voiceguard.detectors.llm import build_verifier
from voiceguard.detectors.pii import PiiDetector
from voiceguard.detectors.rules import RuleDetector
from voiceguard.engine.evaluator import Evaluator
from voiceguard.engine.factory import _ml
from voiceguard.engine.policy_loader import latest_versions, load_policy_dir
from voiceguard.ingestion.normalize import normalize_event
from voiceguard.models.events import EventIn
from voiceguard.models.findings import Outcome
from voiceguard.models.policy import PolicyDefinition
from voiceguard.simulation.generator import SimCall, generate_calls

OUTCOMES = [o.value for o in Outcome]
CONFIGS = ("rules_only", "ml_only", "full")


def environment() -> dict[str, Any]:
    vm = psutil.virtual_memory()
    return {
        "python": platform.python_version(),
        "platform": platform.platform(),
        "machine": platform.machine(),
        "processor": platform.processor() or platform.machine(),
        "cpu_count": os.cpu_count(),
        "memory_gb": round(vm.total / 2**30, 1),
    }


def build_config(name: str, policies: list[PolicyDefinition]) -> Evaluator:
    s = get_settings()
    from voiceguard.engine.context import Thresholds

    th = Thresholds(s.ml_review_threshold, s.ml_uncertain_low)
    if name == "rules_only":
        return Evaluator(policies, [RuleDetector(), PiiDetector()], None, th)
    if name == "ml_only":
        return Evaluator(policies, [PiiDetector(), _ml(str(s.model_dir))], build_verifier(s), th)
    return Evaluator(policies, [RuleDetector(), PiiDetector(), _ml(str(s.model_dir))], build_verifier(s), th)


def _prf(tp: int, fp: int, fn: int) -> dict[str, float | None]:
    p = tp / (tp + fp) if tp + fp else None
    r = tp / (tp + fn) if tp + fn else None
    f1 = 2 * p * r / (p + r) if p and r else (0.0 if p is not None and r is not None else None)
    return {
        "precision": None if p is None else round(p, 4),
        "recall": None if r is None else round(r, 4),
        "f1": None if f1 is None else round(f1, 4),
        "tp": tp,
        "fp": fp,
        "fn": fn,
    }


class Scorer:
    def __init__(self) -> None:
        self.cm: Counter[tuple[str, str]] = Counter()
        self.pol: Counter[tuple[str, str]] = Counter()  # (policy, tp/fp/fn)
        self.latencies: list[float] = []
        self.events = 0
        self.scenario_errors: Counter[str] = Counter()

    def add(self, call: SimCall, outcome: str, policies: set[str], ms: float, n_events: int) -> None:
        self.cm[(call.expected_outcome, outcome)] += 1
        exp = set(call.expected_policies)
        for p in exp | policies:
            self.pol[(p, "tp" if p in exp and p in policies else "fn" if p in exp else "fp")] += 1
        self.latencies.append(ms)
        self.events += n_events
        if outcome != call.expected_outcome:
            self.scenario_errors[call.scenario.split("+")[0]] += 1

    def merge(self, other: Scorer) -> None:
        self.cm.update(other.cm)
        self.pol.update(other.pol)
        self.latencies += other.latencies
        self.events += other.events
        self.scenario_errors.update(other.scenario_errors)

    def report(self, wall_s: float) -> dict[str, Any]:
        from voiceguard.services.analytics import percentile

        n = sum(self.cm.values())
        tp = sum(v for (e, p), v in self.cm.items() if e != "PASS" and p != "PASS")
        fp = sum(v for (e, p), v in self.cm.items() if e == "PASS" and p != "PASS")
        fn = sum(v for (e, p), v in self.cm.items() if e != "PASS" and p == "PASS")
        policies = sorted({p for p, _ in self.pol})
        return {
            "calls": n,
            "events": self.events,
            "call_level": _prf(tp, fp, fn) | {"definition": "positive = any non-PASS outcome"},
            "exact_outcome_accuracy": round(sum(v for (e, p), v in self.cm.items() if e == p) / n, 4) if n else None,
            "confusion_matrix": {"labels": OUTCOMES, "matrix": [[self.cm[(e, p)] for p in OUTCOMES] for e in OUTCOMES]},
            "per_policy": {p: _prf(self.pol[(p, "tp")], self.pol[(p, "fp")], self.pol[(p, "fn")]) for p in policies},
            "throughput": {
                "wall_seconds": round(wall_s, 3),
                "calls_per_second": round(n / wall_s, 1) if wall_s else None,
                "events_per_second": round(self.events / wall_s, 1) if wall_s else None,
            },
            "latency_ms": {
                "p50": percentile(self.latencies, 0.5),
                "p95": percentile(self.latencies, 0.95),
                "p99": percentile(self.latencies, 0.99),
                "max": round(max(self.latencies), 3) if self.latencies else None,
            },
            "errors_by_scenario": dict(self.scenario_errors.most_common()),
        }


def _evaluate_chunk(args: tuple[str, int, int, int, float, float, float]) -> Scorer:
    config, n, seed, offset, adv, dup, reorder = args
    policies = latest_versions(load_policy_dir(get_settings().policies_dir))
    ev = build_config(config, policies)
    sc = Scorer()
    calls = generate_calls(
        n,
        seed=seed + offset,
        adversarial_ratio=adv,
        duplicate_ratio=dup,
        reorder_ratio=reorder,
        run_tag=f"bench{seed}-{offset}",
    )
    for c in calls:
        t0 = time.perf_counter()
        events = [normalize_event(EventIn.model_validate(e)) for e in c.events]
        r = ev.evaluate(c.tenant_id, c.call_id, events)
        sc.add(c, r.outcome.value, {f.policy_id for f in r.findings}, (time.perf_counter() - t0) * 1000, len(events))
    return sc


def run_detector_benchmark(
    calls: int = 1000,
    seed: int = 11,
    adversarial_ratio: float = 0.3,
    duplicate_ratio: float = 0.05,
    reorder_ratio: float = 0.05,
    configs: Iterable[str] = CONFIGS,
    workers: int = 1,
) -> dict[str, Any]:
    proc = psutil.Process()
    psutil.cpu_percent(None)
    out: dict[str, Any] = {"configs": {}}
    for cfg in configs:
        if cfg not in CONFIGS:
            raise ValueError(f"unknown config {cfg}")
        t0 = time.perf_counter()
        if workers > 1:
            size = -(-calls // workers)
            chunks = [
                (
                    cfg,
                    min(size, calls - i * size),
                    seed,
                    i * 1_000_003,
                    adversarial_ratio,
                    duplicate_ratio,
                    reorder_ratio,
                )
                for i in range(workers)
                if calls - i * size > 0
            ]
            scorer = Scorer()
            with ProcessPoolExecutor(max_workers=workers) as pool:
                for part in pool.map(_evaluate_chunk, chunks):
                    scorer.merge(part)
        else:
            scorer = _evaluate_chunk((cfg, calls, seed, 0, adversarial_ratio, duplicate_ratio, reorder_ratio))
        out["configs"][cfg] = scorer.report(time.perf_counter() - t0)
    out["resources"] = {
        "cpu_percent_avg_host": psutil.cpu_percent(None),
        "rss_mb_main_process": round(proc.memory_info().rss / 2**20, 1),
    }
    out["notes"] = (
        "Synthetic, seeded calls with known ground truth. Rules and generator were written by the same "
        "team, so rule scores are optimistic; ML was trained on separate templates. Not production data."
    )
    return out
