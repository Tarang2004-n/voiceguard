"""Command-line entry points: api, worker, migrate, train, demo, benchmark."""

from __future__ import annotations

import argparse
import json
import signal
import sys
from pathlib import Path


def _api(args: argparse.Namespace) -> None:
    import uvicorn

    uvicorn.run("voiceguard.api.main:app", host=args.host, port=args.port, workers=args.workers, log_config=None)


def _worker(_: argparse.Namespace) -> None:
    from voiceguard.config import get_settings
    from voiceguard.observability import configure_logging, get_logger
    from voiceguard.storage.bootstrap import bootstrap
    from voiceguard.storage.db import make_engine, session_factory
    from voiceguard.workers.processor import EventProcessor
    from voiceguard.workers.queue import RedisStreamQueue, StreamWorker, build_queue

    s = get_settings()
    configure_logging(s.log_level)
    if s.queue_backend != "redis":
        sys.exit("worker requires VG_QUEUE_BACKEND=redis")
    engine = make_engine(s.database_url)
    if s.auto_migrate:
        bootstrap(engine, s)
    proc = EventProcessor(session_factory(engine))
    q = build_queue(s, proc)
    assert isinstance(q, RedisStreamQueue)
    stopping = {"v": False}
    signal.signal(signal.SIGTERM, lambda *_: stopping.update(v=True))
    signal.signal(signal.SIGINT, lambda *_: stopping.update(v=True))
    get_logger("voiceguard.worker").info("worker started")
    StreamWorker(q, proc, max_attempts=s.max_delivery_attempts, claim_idle_ms=s.claim_idle_ms).run_forever(
        stop=lambda: stopping["v"], heartbeat=s.worker_heartbeat_file
    )


def _migrate(_: argparse.Namespace) -> None:
    from voiceguard.config import get_settings
    from voiceguard.storage.bootstrap import bootstrap
    from voiceguard.storage.db import make_engine

    s = get_settings()
    bootstrap(make_engine(s.database_url), s)
    print("migrations applied and seed data loaded")


def _train(args: argparse.Namespace) -> None:
    from voiceguard.config import get_settings
    from voiceguard.ml.train import train

    m = train(get_settings().model_dir, seed=args.seed)
    print(
        json.dumps(
            {
                "model_version": m["model_version"],
                "sizes": m["sizes"],
                "test_accuracy": m["test"]["accuracy"],
                "test_macro_f1": m["test"]["macro_f1"],
            },
            indent=2,
        )
    )
    for lbl, v in m["test"]["per_class"].items():
        print(f"  {lbl:30s} P={v['precision']:.3f} R={v['recall']:.3f} F1={v['f1-score']:.3f} n={int(v['support'])}")


def _benchmark(args: argparse.Namespace) -> None:
    from voiceguard.config import get_settings
    from voiceguard.simulation.benchmark import environment, run_detector_benchmark

    res = run_detector_benchmark(
        args.calls, args.seed, args.adversarial, configs=args.configs.split(","), workers=args.workers
    )
    out = {
        "kind": "detector_benchmark",
        "config": vars(args) | {"func": None},
        "environment": environment(),
        "results": res,
        "workload_assumptions": {
            "daily_calls_target": 100_000,
            "avg_call_starts_per_second": round(100_000 / 86_400, 3),
            "events_per_call_avg": round(
                res["configs"][next(iter(res["configs"]))]["events"]
                / max(1, res["configs"][next(iter(res["configs"]))]["calls"]),
                2,
            ),
        },
    }
    path = Path(args.out or get_settings().benchmark_dir / f"detector_{args.calls}calls_seed{args.seed}.json")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(out, indent=2, default=str))
    for name, r in res["configs"].items():
        cl = r["call_level"]
        print(
            f"{name:11s} calls={r['calls']} P={cl['precision']} R={cl['recall']} F1={cl['f1']} "
            f"exact={r['exact_outcome_accuracy']} thr={r['throughput']['calls_per_second']} calls/s "
            f"p50={r['latency_ms']['p50']}ms p95={r['latency_ms']['p95']}ms p99={r['latency_ms']['p99']}ms"
        )
    print(f"saved {path}")


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="voiceguard")
    sub = ap.add_subparsers(required=True)
    a = sub.add_parser("api")
    a.add_argument("--host", default="0.0.0.0")  # noqa: S104 - container entrypoint
    a.add_argument("--port", type=int, default=8000)
    a.add_argument("--workers", type=int, default=1)
    a.set_defaults(func=_api)
    sub.add_parser("worker").set_defaults(func=_worker)
    sub.add_parser("migrate").set_defaults(func=_migrate)
    t = sub.add_parser("train")
    t.add_argument("--seed", type=int, default=42)
    t.set_defaults(func=_train)
    b = sub.add_parser("benchmark")
    b.add_argument("--calls", type=int, default=5000)
    b.add_argument("--seed", type=int, default=11)
    b.add_argument("--adversarial", type=float, default=0.3)
    b.add_argument("--configs", default="rules_only,ml_only,full")
    b.add_argument("--workers", type=int, default=1)
    b.add_argument("--out", default=None)
    b.set_defaults(func=_benchmark)
    args = ap.parse_args(argv)
    args.func(args)


if __name__ == "__main__":
    main()
