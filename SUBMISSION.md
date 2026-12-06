# VoiceGuard

**Submission Header:** Problem 4 – AI Voice Agent Safety & Invariant Verification  
**Candidate Name:** Tarang Narayan  
**Institution & Roll Identifier:** Vellore Institute of Technology - Chennai | 23BDS1120  
**GitHub Repository Link:** https://github.com/Tarang2004-n/voiceguard  
**Target Commit Hash:** `0d5a3fd1a4a62dc5dc7364b7961c67813f635817`

## 1. Problem Definition
Autonomous voice agents handle ~100,000 calls/day and invoke tools (transfers, address changes). Sampling misses rare,
severe failures: credential requests, disclosure before authentication, unconsented actions,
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
Five React pages, all API-driven: Command Center (rates per 1,000 calls,
critical incidents, benchmark precision/recall, latency, trends, agent risk, filters), Call Monitor (searchable list, redacted transcript with highlighted evidence), Violation Investigation
(evidence, provenance, review decisions), Policy Studio (validate and publish immutable
versions), Benchmark Lab (configurable synthetic runs, confusion matrices, CSV/JSON export).

## 4. System Architecture & Technical Approach
FastAPI → Pydantic validation, NFKC normalisation, deterministic event IDs → Redis Streams consumer group →
workers → pure evaluation engine → PostgreSQL. Detectors: speaker/negation/quote/obfuscation-aware rules;
regex+checksum PII; TF-IDF + Logistic Regression (template-grouped splits; test macro-F1 0.78); provider-independent
LLM verifier with strict JSON (offline mock by default). A replayed auth/consent state machine
decides authorization; ML only routes to review. Versioned YAML policies separate definitions from check logic.

## 5. Invariants, Concurrency & Edge Conditions
Ten invariants each have a passing and a failing test. Duplicates are absorbed by unique `(tenant, event_id)` and
finding fingerprints (at-least-once, idempotent effects — not exactly-once); a reused event ID with different
content is flagged as contradictory evidence. Calls with sequence gaps wait for late
events, then finalise as INSUFFICIENT_EVIDENCE; late arrivals trigger audited re-evaluation that never deletes
findings. LLM timeout/malformed/invalid-quote output → REVIEW_REQUIRED. Crashed consumers are recovered with
XAUTOCLAIM; poison messages go to a dead-letter stream; PostgreSQL row locks serialise workers per call. Tenant
comes from the API key; foreign IDs return 404; only platform admins publish shared policies. Reviews, policy
versions and a hash-chained audit log (advisory-locked, fork-proof) are append-only.

## 6. Empirical Benchmarks & Performance Metrics
Apple M5 laptop, synthetic data (`benchmarks/results/`).

| Benchmark | Precision | Recall | F1 | Throughput | Latency p95 |
|---|---|---|---|---|---|
| Rules, 5k calls | 1.00* | 1.00* | 1.00* | 2,504 calls/s | 0.47 ms |
| ML, 5k calls | 0.59 | 0.95 | 0.73 | 1,272 calls/s | 0.88 ms |
| Full, 5k calls | 0.62 | 1.00 | 0.77 | 1,057 calls/s | 1.06 ms |
| Full, 100k calls, 8 processes | 0.63 | 1.00 | 0.78 | 3,625 calls/s | 3.01 ms |
| Docker pipeline, 300 calls | 0.60 | 1.00 | 0.75 | — | 4.1 ms |

\*Optimistic: rules and generator share an author.
Locust (20 users, 60 s): 21,124 requests, 0 failures, 353 req/s (~850 events/s, ~68x average load), p95 21 ms;
backlog drained 24 s after load; zero duplicate findings.
`make run`: 53 s with cached images; first run 10.4 min due to image pulls.

## 7. Trade-Off Analysis & Scalability Limits
Deterministic rules give explainable, high-precision decisions but miss paraphrases; ML adds recall at the cost of
false positives, so it only routes to review. Event-log invariants are stronger than transcript inference but require
platforms to emit auth/consent/tool events; without them we report insufficient evidence. At 10x: per-event
transactions and `call_events` writes dominate (needs batching, partitioning); analytics need rollups; a real LLM adds
latency/cost (bounded to the uncertain band); one Redis stream should be partitioned per tenant.

## 8. AI Assistance Audit Log (Mandatory)
**Tools:** Claude Code (Anthropic, Claude Opus 5.5) generated the code, tests and documentation from my
specification; I reviewed and ran it. **Flawed output:** event storage inside a SAVEPOINT, assuming a failed
evaluation rolled everything back. **Diagnosis:** its own test failed: pysqlite emits no `BEGIN`, so `RELEASE
SAVEPOINT` committed the event; the retry was treated as duplicate and the evaluation lost. **Correction:** explicit
`BEGIN` (SQLAlchemy's documented recipe). **Verification:** affected tests and full suite pass.
`docs/AI_ASSISTANCE_LOG.md` logs further incidents (SQLite locking, a load-test worker race, six audit defects).
**Final checks:** `make test` (152+9 tests), `make lint`, `make run` (demo completed; UI and `/api/v1/ready` HTTP 200) pass.
