# VoiceGuard — Yubi Engineering Campus Challenge, Problem 4

**Candidate:** `<FILL IN>` · **Institution:** `<FILL IN>` · **College roll ID:** `<FILL IN>`
**Repository:** `<FILL IN URL>` · **Commit SHA:** `<FILL IN exact SHA>`

## 1. Problem Definition
Autonomous voice agents handle ~100,000 calls/day and invoke tools (transfers, address changes). Manual sampling
misses rare, severe failures: credential requests, disclosure before authentication, unconsented actions,
cross-tenant access, guaranteed-return claims, PII exposure and prompt injection. We need continuous, evidence-linked
auditing that proves hard invariants from event logs and never auto-passes an unverifiable call.

## 2. Solution Approach with use case
VoiceGuard ingests conversation and tool events, evaluates every completed call against versioned policies and
returns PASS, VIOLATION, REVIEW_REQUIRED or INSUFFICIENT_EVIDENCE with exact evidence (event, timestamp,
speaker, policy version, detector, confidence). A fail-closed gate is called before protected tools.
*Use case:* a servicing agent tries `transfer_funds` after authentication but before consent; the gate returns
DENY citing the missing `consent_granted`. A sales agent promising "guaranteed 14% returns" produces a VG-FIN-001
violation in the review queue. (Policies are illustrative, not Yubi policies.)

## 3. User Interface Design
React/Tailwind dark console with five pages fed only by the API: Command Center (rates per 1,000 calls,
critical incidents, benchmark precision/recall, latency percentiles, trends, agent risk, top policies, date/agent
filters), Call Monitor (searchable list, redacted transcript with highlighted evidence), Violation Investigation
(evidence, provenance, confirm/reject/investigate with notes), Policy Studio (validate and publish immutable
versions), Benchmark Lab (configurable synthetic runs, confusion matrices, CSV/JSON export).

## 4. System Architecture & Technical Approach
FastAPI → Pydantic validation, NFKC normalisation, deterministic event IDs → Redis Streams consumer group →
workers → pure evaluation engine → PostgreSQL. Detectors share one interface: speaker/negation/quote-aware rules;
regex+checksum PII; TF-IDF + Logistic Regression (template-grouped splits; test macro-F1 0.78); provider-independent
LLM verifier with strict JSON (offline deterministic mock by default). A replayed auth/consent state machine
decides authorization; ML only routes to review. Versioned YAML policies separate definitions from check logic.

## 5. Invariants, Concurrency & Edge Conditions
Ten invariants each have a passing and a failing test. Duplicates are absorbed by unique `(tenant, event_id)` and
finding fingerprints (at-least-once, idempotent effects — not exactly-once). Calls with sequence gaps wait for late
events, then finalise as INSUFFICIENT_EVIDENCE; late arrivals trigger audited re-evaluation that never deletes
findings. LLM timeout/malformed/invalid-quote output → REVIEW_REQUIRED. Crashed consumers are recovered with
XAUTOCLAIM; poison messages go to a dead-letter stream; PostgreSQL row locks serialise workers per call. Tenant
comes from the API key; foreign IDs return 404. Reviews, policy versions and a hash-chained audit log are append-only.

## 6. Empirical Benchmarks & Performance Metrics
Apple M5, 10 cores, synthetic data (`benchmarks/results/`).

| Benchmark | Precision | Recall | F1 | Throughput | Latency p95 |
|---|---|---|---|---|---|
| Rules, 5k calls | 1.00* | 1.00* | 1.00* | 3,052 calls/s | 0.38 ms |
| ML, 5k calls | 0.59 | 0.95 | 0.73 | 1,372 calls/s | 0.81 ms |
| Full, 5k calls | 0.62 | 1.00 | 0.77 | 1,164 calls/s | 0.96 ms |
| Full, 100k calls, 8 processes | 0.63 | 1.00 | 0.78 | 4,257 calls/s | 2.82 ms |
| Docker pipeline, 300 calls | 0.64 | 1.00 | 0.78 | — | 5.1 ms |

\*Optimistic (shared author). False positives are mostly hard negatives routed to review.
Locust (20 users, 60 s): 22,412 requests, 0 failures, 375.6 req/s (~920 events/s, ~74x average load), p95 8 ms;
backlog drained 9 s after load; zero duplicate findings. `make run`: 58 s warm; first run
10.4 min due to image pulls.

## 7. Trade-Off Analysis & Scalability Limits
Deterministic rules give explainable, high-precision decisions but miss paraphrases; ML adds recall at the cost of
false positives, so it only routes to review. Event-log invariants are stronger than transcript inference but require
platforms to emit auth/consent/tool events; without them we report insufficient evidence. At 10x: per-event
transactions and `call_events` writes dominate (needs batching, partitioning); analytics need rollups; a real LLM adds
latency/cost (bounded to the uncertain band); one Redis stream should be partitioned per tenant.

## 8. AI Assistance Audit Log (Mandatory)
**Tools:** Claude Code (Anthropic, Claude Opus 5.5) generated the code, tests and documentation from my
specification; I reviewed and ran it. **Flawed output:** the AI wrote event storage inside a SAVEPOINT and assumed a
failed evaluation would roll everything back. **Diagnosis:** its own test failed — the event row survived, so a
retried message was treated as duplicate and the evaluation lost. pysqlite issues no `BEGIN`, so `RELEASE SAVEPOINT`
committed. **Correction:** explicit `BEGIN` with driver autocommit disabled (SQLAlchemy's documented recipe).
**Verification:** both affected tests and the full suite pass. Two more incidents (SQLite locking; a multi-worker
race found by load testing) are in `docs/AI_ASSISTANCE_LOG.md`.
`<FILL IN: your own additional verification steps or incidents>`
