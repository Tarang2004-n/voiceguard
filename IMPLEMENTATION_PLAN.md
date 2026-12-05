# VoiceGuard — Implementation Plan

Status markers are updated as phases complete.

## Phase 0 — Environment (done)
- Host: macOS (Apple Silicon), uv-managed CPython 3.12, Node 24, Docker Desktop.
- No local Redis/Postgres binaries → Docker Compose for the full stack; SQLite + inline queue as a local fallback; `fakeredis` for stream tests.

## Phase 1 — Scaffold (done)
- `pyproject.toml` with exact pins, `uv.lock`, `.env.example`, `.gitignore`, ruff config.
- Package layout: `src/voiceguard/{api,ingestion,engine,detectors,models,workers,storage,simulation,services}`.

## Phase 2 — Domain core: pure, DB-free, deterministic (done)
- Canonical event schema (Pydantic) + normalisation + deterministic event IDs (uuid5 over content).
- Versioned YAML policies (`policies/*.yaml`) → `PolicyDefinition` model; evaluation logic lives in a check registry (definition ≠ logic).
- Detectors behind one `Detector` protocol: rules (speaker/negation/quote aware), PII (regex + Luhn/Verhoeff; Presidio optional), ML (TF-IDF+LR), LLM verifier (mock default, OpenAI-compatible HTTP optional, strict JSON, timeout, bounded retry, fail → REVIEW_REQUIRED).
- Call-state machine for auth/consent (event-log based, never transcript-only) used by both the offline evaluator and the online authorization gate.
- Evidence aggregator, risk scorer, invariant gate → outcomes PASS / VIOLATION / REVIEW_REQUIRED / INSUFFICIENT_EVIDENCE. Severity kept separate from confidence.

## Phase 3 — Storage (done)
- SQLAlchemy 2 models: tenants, agents, calls, call_events, policies, policy_versions, detections, violations, reviews, audit_logs, benchmark_runs.
- Alembic migration; unique constraints for idempotency (event_id, (call, sequence), finding fingerprint); append-only guards for reviews/audit_logs/policy_versions; hash-chained audit log.

## Phase 4 — Pipeline + API (done)
- Ingestion service → queue (Redis Streams consumer group, XAUTOCLAIM recovery, dead-letter) or inline backend.
- Worker: idempotent store → evaluate when call ends → transactional persist; late events trigger audited re-evaluation.
- FastAPI v1 routes (calls, violations, reviews, policies, metrics, simulations, benchmarks, gate, health/ready), API-key auth with tenant + role, tenant scoping in every query.

## Phase 5 — ML + simulation + benchmarks (done)
- Seeded synthetic dataset with template-group splits (no template leakage); train/val/test; metrics JSON + model artifact.
- Seeded call generator (safe, obvious, contextual, negation/quote, injection, missing/duplicate/reordered events, unauthorized tools, edge cases) with ground truth.
- Benchmark runner (engine-only for 100k, full pipeline for smaller runs), Locust file for HTTP load.

## Phase 6 — Frontend (done)
- React + Vite + TS + Tailwind + Recharts: Command Center, Call Monitor, Violation Investigation, Policy Studio, Benchmark Lab. All data from API. Vitest + Testing Library.

## Phase 7 — Ops + docs (done)
- Dockerfile(s), docker-compose (postgres, redis, api, worker, frontend) with health checks; Makefile (`run`, `test`, `lint`, `train`, `demo`, `benchmark`, `load-test`, `down`).
- README.md, SUBMISSION.md (≤800 words, 8 sections, placeholders), measured benchmark outputs only.

## Phase 8 — Verification (done)
- Full pytest + vitest, `make run` end-to-end, 100k engine benchmark, Locust run; record results and limitations.
- Result: 123 backend + 9 frontend tests pass; ruff and `tsc` clean. `make run` 57.7 s warm (first run 10 min 24 s
  because of image pulls). Load testing exposed a multi-worker finalisation race, now fixed and tested (see
  `docs/AI_ASSISTANCE_LOG.md`, incident 3). Measured numbers: README §10.

## Phase 9 — Independent audit against the challenge requirements (done)
- Probed the running stack and code paths; six confirmed defects fixed with regression tests that fail on the
  pre-audit code (`tests/adversarial/test_audit_findings.py`, `docs/AI_ASSISTANCE_LOG.md` incident 4).
- Re-verified: full test suite, lint, `make run` from an empty database, concurrency attack on the audit chain,
  Locust load test, benchmarks (README §10).
