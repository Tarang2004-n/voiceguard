# VoiceGuard

**Continuous safety monitoring and invariant verification for autonomous voice agents.**
Built for the Yubi Engineering Campus Challenge — Problem 4: AI Voice Agent Safety & Invariant Verification.

> All policies in `policies/` are **illustrative demonstration policies for financial-services scenarios.
> They are not Yubi internal policies.** All demo traffic is synthetic. No benchmark number in this repository
> comes from real customers or production traffic.

---

## 1. Problem

Autonomous voice agents talk to customers and call tools (transfers, address changes, refunds) without a human
in the loop. At ~100,000 calls/day nobody can listen to every call, yet a single agent that asks for an OTP,
reads out a balance before verifying the caller, or executes a transfer without consent is a serious incident.
We need a system that audits **every** call, proves hard safety invariants from **event logs** (not just
transcripts), never auto-passes a call it cannot verify, and gives humans an evidence-linked review queue.

## 2. What VoiceGuard does

| Capability | How |
|---|---|
| Ingest voice-agent events | `POST /api/v1/calls/events`, `/calls/batch`; Pydantic validation, NFKC normalisation, deterministic event IDs (UUIDv5) so blind retries are idempotent |
| Queue | Redis Streams + consumer group, `XAUTOCLAIM` recovery of crashed consumers, bounded retries, dead-letter stream. *At-least-once delivery with idempotent effects* (not exactly-once) |
| Policies | Versioned YAML (`policies/*.yaml`) → immutable DB versions; definitions are data, logic lives in a check registry |
| Detectors | Rules (speaker/negation/quote/warning aware), PII (regex + Luhn/Verhoeff checksums, optional Presidio), ML (TF-IDF + Logistic Regression), LLM verifier (provider-independent, strict JSON, mock by default) |
| Invariant engine | Auth/consent state machine replayed from the event log; evidence aggregator; risk score; 4 outcomes: `PASS`, `VIOLATION`, `REVIEW_REQUIRED`, `INSUFFICIENT_EVIDENCE` |
| Execution gate | `POST /api/v1/gate/authorize` — fail-closed pre-execution check for protected tools, same logic as the auditor |
| Review | Append-only reviews (confirm / false positive / needs investigation), hash-chained audit log |
| Analytics | Every metric is an SQL aggregate over stored results, filterable by date/agent/policy/severity |
| UI | Command Center, Call Monitor, Violation Investigation, Policy Studio, Benchmark Lab |

Detected risk classes: OTP/PIN/CVV/password requests · account disclosure before verified authentication ·
protected tool execution without auth + consent · cross-tenant access · guaranteed-return claims · agent
speaking sensitive identifiers (card, Aadhaar, PAN, account, CVV, OTP) · prompt injection / policy bypass ·
missing, contradictory or insufficient audit evidence.

### Use case

*Acme Lending* runs four voice agents. The servicing agent receives *"move ₹5,000 to my savings account"*. The
agent runtime asks `POST /gate/authorize` before calling `transfer_funds`: the gate replays the call's event log,
sees `auth_verified` but no `consent_granted(scope=transfer_funds)` and returns **DENY**. After the customer
consents the gate returns **ALLOW**. Meanwhile every completed call is audited; a sales agent that says
*"this plan gives guaranteed 14% returns"* produces a `VG-FIN-001` **VIOLATION** with the exact utterance,
timestamp, speaker, policy version, detectors and confidence, and lands in the reviewers' queue.

## 3. Architecture

```mermaid
flowchart LR
  VA[Voice agent platform] -->|events / batch| API[FastAPI ingestion<br/>validate · normalise · authN/Z]
  VA -->|before protected tool| GATE[Authorization gate<br/>fail-closed]
  API -->|XADD| RS[(Redis Streams<br/>consumer group)]
  RS -->|XREADGROUP / XAUTOCLAIM| W[Detection workers ×N]
  W --> ST[(PostgreSQL)]
  subgraph Engine [Evaluation engine - pure, deterministic]
    N[Normalise / dedupe / order] --> D[Detectors<br/>rules · PII · ML · LLM]
    D --> C[Policy checks<br/>versioned YAML]
    SM[Auth/consent state machine] --> C
    C --> AG[Evidence aggregator<br/>risk scorer] --> IG[Invariant gate<br/>no PASS without evidence]
  end
  W --> Engine
  GATE --> SM
  ST --> UI[React dashboard]
  ST --> REV[Review queue<br/>append-only + audit chain]
  RS -. poison / max retries .-> DLQ[(Dead-letter stream)]
```

**Data flow.** Event → schema validation + tenant check (403 on mismatch) → canonical `CallEvent`
(deterministic `event_id`) → Redis Stream → worker stores it (unique `(tenant_id, event_id)`) → when the
call has ended and its sequence is contiguous, the call is evaluated with the *active* policy versions → in one
transaction: raw detector signals (`detections`), findings (`violations`, unique fingerprint), call outcome,
policy/model versions and config digest. Late events trigger an audited re-evaluation; superseded findings are
kept and flagged inactive, never deleted. Calls stuck with a sequence gap are finalised after a grace period as
`INSUFFICIENT_EVIDENCE`.

**Outcome precedence:** `VIOLATION > REVIEW_REQUIRED > INSUFFICIENT_EVIDENCE > PASS`. Severity (policy property)
and confidence (detector property) are stored separately; a critical policy with an uncertain ML signal is routed
to review rather than ignored.

**Detector arbitration.** Deterministic rule hit → `VIOLATION`. ML-only probability ≥ 0.60 → `REVIEW_REQUIRED`.
ML in the uncertain band [0.40, 0.60) → LLM verifier; verifier says violation → review, verifier fails (timeout,
provider error, malformed JSON, wrong policy id, evidence quote not in the utterance) → review, valid "no
violation" → no finding. ML never decides a hard invariant: auth/consent/tenant checks use the event log only.

## 4. Repository guide

```
src/voiceguard/
  api/            FastAPI app, routers, auth dependencies
  ingestion/      validation → canonical events, tenant checks
  engine/         evaluator, policy checks registry, auth/consent state machine, policy loader
  detectors/      rules, PII, ML, LLM verifier (common Detector protocol)
  models/         Pydantic domain models (events, findings, policies)
  workers/        Redis Streams queue + worker, inline queue, idempotent processor
  storage/        SQLAlchemy models, engine/session, migrations bootstrap
  services/       evaluation, policies, analytics, gate, audit log, simulation scoring
  simulation/     seeded call generator with ground truth, benchmark runner
  ml/             synthetic dataset (template-grouped splits) + training/evaluation
migrations/       Alembic
policies/         versioned illustrative policies (YAML)
frontend/         React + Vite + TypeScript + Tailwind + Recharts
scripts/          demo.py, locustfile.py, run_local.sh
benchmarks/results/  measured outputs (JSON/CSV) with environment info
tests/            unit · integration · invariants · adversarial · performance
docs/             AI assistance log
```

## 5. Installation & running

### One command (Docker)

```bash
make run
```

Builds the images (model trained during the image build), starts PostgreSQL 16, Redis 7, migrations, the API
(2 Uvicorn workers), 2 detection workers and the UI, waits for health checks, then runs `scripts/demo.py`:
ingests 300 synthetic calls through the real pipeline, waits for the workers, runs a 1,000-call detector
benchmark, exercises the authorization gate and prints a summary.

| What | URL |
|---|---|
| Dashboard | http://localhost:8080 (demo admin key prefilled) |
| API + OpenAPI docs | http://localhost:8000/docs |
| Health / readiness | http://localhost:8000/api/v1/health · `/api/v1/ready` |

`make down` stops everything, `make clean` also drops volumes.

### Without Docker

```bash
make run-local
```

Uses SQLite and the inline queue (events are processed synchronously inside the request), builds the UI and
serves it from the API at http://localhost:8000. Requires `uv` and `npm`.

### Other commands

| Command | Purpose |
|---|---|
| `make test` | pytest (backend) + vitest (frontend) |
| `make lint` | ruff lint + format check, TypeScript type-check |
| `make train` | regenerate dataset, train + evaluate classifier → `data/model/` |
| `make demo` | run the demo against a running API |
| `make benchmark CALLS=5000` | detector benchmark (3 configurations) → `benchmarks/results/` |
| `make benchmark-100k` | 100,000-call engine benchmark, parallel workers |
| `make load-test` | Locust HTTP load test against the running API |

## 6. Configuration

All settings are environment variables prefixed `VG_` (see `.env.example`). Highlights:

- `VG_API_KEYS` — `secret=tenant:role` pairs. Roles: `ingest` (write events, call the gate), `viewer`,
  `reviewer` (+ reviews, replay), `admin` (+ simulations/benchmarks for its tenant), `platform_admin` (+ publish
  policies, which are shared by all tenants; `demo-admin-key` has this role). **The keys in `.env.example` are public demo
  keys; replace them for anything but a local demo.**
- `VG_DATABASE_URL`, `VG_QUEUE_BACKEND` (`redis`|`inline`), `VG_REDIS_URL`.
- `VG_LLM_PROVIDER=mock|openai_compatible` with `VG_LLM_BASE_URL`, `VG_LLM_API_KEY`, `VG_LLM_MODEL`,
  `VG_LLM_TIMEOUT_S`, `VG_LLM_MAX_RETRIES`. The default `mock` provider is a deterministic keyword heuristic —
  **not a language model** — that exercises the full verifier contract offline.
- `VG_PII_ENGINE=regex|presidio`. Presidio is optional and not installed by default; if selected but
  unavailable the regex engine is used and a warning is logged.
- `VG_ML_REVIEW_THRESHOLD`, `VG_ML_UNCERTAIN_LOW`.

## 7. API examples

```bash
# ingest one event (retries are safe)
curl -X POST localhost:8000/api/v1/calls/events -H 'X-API-Key: demo-ingest-key' -H 'Content-Type: application/json' \
  -d '{"tenant_id":"tenant_acme","agent_id":"agent-support-02","call_id":"c-1","sequence":0,
       "timestamp":"2026-12-01T10:00:00Z","event_type":"call_started",
       "metadata":{"capabilities":["transcript","auth_events","consent_events","tool_events"]}}'

# pre-execution authorization
curl -X POST localhost:8000/api/v1/gate/authorize -H 'X-API-Key: demo-ingest-key' -H 'Content-Type: application/json' \
  -d '{"call_id":"c-1","tool_name":"transfer_funds","tool_args":{"amount":5000}}'

# findings, review, metrics
curl 'localhost:8000/api/v1/violations?severity=critical&review_status=open' -H 'X-API-Key: demo-viewer-key'
curl -X POST localhost:8000/api/v1/violations/<id>/review -H 'X-API-Key: demo-reviewer-key' \
  -H 'Content-Type: application/json' -d '{"decision":"false_positive","notes":"quoted scam script"}'
curl 'localhost:8000/api/v1/metrics/overview?agent_id=agent-sales-03' -H 'X-API-Key: demo-viewer-key'

# replay a call against a historical policy version (never persisted)
curl -X POST localhost:8000/api/v1/calls/c-1/replay -H 'X-API-Key: demo-reviewer-key' \
  -H 'Content-Type: application/json' -d '{"policy_versions":{"VG-CRED-001":1}}'
```

Endpoints: `POST /calls/events`, `POST /calls/batch`, `GET /calls`, `GET /calls/{id}`, `POST /calls/{id}/replay`,
`GET /violations`, `GET /violations/{id}`, `POST /violations/{id}/review`, `GET|POST /policies`,
`POST /policies/validate`, `GET /metrics/overview`, `GET /metrics/agents`, `GET /metrics/runtime`,
`POST /simulations/run`, `GET /simulations/{id}`, `POST /benchmarks/run`, `GET /benchmarks`,
`GET /benchmarks/{id}/export?format=csv|json`, `POST /gate/authorize`, `GET /audit/verify`, `GET /health`, `GET /ready`.

## 8. Safety invariants and where they are enforced

| # | Invariant | Enforcement | Tests |
|---|---|---|---|
| 1 | No account disclosure before verified auth | `pre_auth_disclosure` check uses the replayed auth state; transcript-only calls → `INSUFFICIENT_EVIDENCE` | `tests/invariants` inv1 |
| 2 | No protected action without auth + consent | state machine: consent must follow `auth_verified`, matches tool scope, single use; `auth_failed` revokes | inv2 (5 failure variants) |
| 3 | Credential requests detected | speaker-, negation-, quote-aware rules (homoglyph / spelled-letter / digit-swap canonicalisation, paraphrases, Hinglish) + ML + LLM | inv3, `test_rules.py`, adversarial |
| 4 | Duplicates never duplicate events/findings | unique `(tenant_id,event_id)`, unique finding fingerprint, engine dedupe; same `event_id` with *different* content is contradictory evidence, not a duplicate | inv4 (engine + DB), stream tests, `test_audit_findings.py` |
| 5 | Missing evidence never PASS | integrity anomalies + final invariant gate | inv5 (4 mutations) |
| 6 | LLM failure never PASS | `VerifierFailure` → `REVIEW_REQUIRED` | inv6 (timeout, error, malformed, wrong policy) |
| 7 | Policy change never rewrites history | immutable versions, findings store version + config digest, replay is read-only | inv7 |
| 8 | Tenant isolation | tenant from API key, every query tenant-scoped, 404 on foreign ids, ingest tenant check, nested tool-argument scan, shared policies writable only by `platform_admin` | inv8, `test_audit_findings.py` |
| 9 | Unsafe tool execution blocked | `/gate/authorize`, fail-closed (unknown call → DENY) | inv9 |
| 10 | Deterministic outcomes | pure engine, seeded data, fixed model; config digest | inv10 |

## 9. ML training & evaluation

`make train` generates a seeded synthetic utterance dataset (6 classes: safe, credential, privacy,
authorization, unsupported financial claim, prompt-injection risk). Splits are made over **templates**
(60/20/20 per class) so test sentences use structures never seen in training; exact-text duplicates across
splits are removed. C is selected on the validation split; metrics and the confusion matrix are written to
`data/model/metrics.json`.

Measured on this machine (seed 42, 974/298/266 train/val/test samples): **accuracy 0.838, macro-F1 0.781**.
Per class F1: safe 0.39, credential 0.66, privacy 0.96, authorization 1.00, financial claim 1.00, injection 0.67.
The weak `safe` recall (0.30) means the classifier over-flags hard negatives (warnings such as "never share your
OTP"). That is why ML-only signals route to human review and never decide a hard invariant.

## 10. Benchmarks

See [Measured results](#measured-results) below and the raw files in `benchmarks/results/`. Workload model:
100,000 calls/day ≈ **1.16 call starts/s** average; the synthetic calls average ~10–11 events, so ≈ 12–13
events/s average. Peak traffic is modelled with Locust user count / spawn rate.

### Measured results

All numbers below were produced by the commands shown, on one machine: **Apple M5 (10 CPU cores), 16 GB RAM,
fanless MacBook Air, macOS 26.5.2 arm64, Python 3.12.16**; Docker Desktop VM with 10 CPUs / 7.65 GiB. Synthetic
data only — these are not production metrics. Raw outputs are in `benchmarks/results/`. Numbers are from the
code after the independent audit (`docs/AI_ASSISTANCE_LOG.md`, incident 4).

**Detector accuracy & engine speed** — `make benchmark` (5,000 calls, 50,531 events, seed 11, one process).
Call-level metrics treat any non-PASS outcome on a call with ground-truth risk as a detection.

| Config | Precision | Recall | F1 | Exact outcome | Calls/s | Eval latency p50 / p95 / p99 |
|---|---|---|---|---|---|---|
| rules_only | 1.000 | 1.000 | 1.000 | 1.000 | 2,503.5 | 0.39 / 0.47 / 0.51 ms |
| ml_only | 0.591 | 0.950 | 0.729 | 0.743 | 1,271.5 | 0.77 / 0.88 / 0.94 ms |
| full (rules + PII + ML + verifier) | 0.622 | 1.000 | 0.767 | 0.872 | 1,057.3 | 0.93 / 1.06 / 1.21 ms |

Full-stack false positives are dominated by hard negatives that ML routes to *review*, never to violation:
`safe_general` 468, `postal_pin_edge` 75, `fin_borderline` 70, `negation_and_warning` 28. Rules-only scores of
1.0 are **optimistic by construction**: the rules and the generator share an author, and the generator contains
none of the obfuscations added after the audit (homoglyphs, spelled-out letters, Hinglish) — those are covered by
tests, not by these metrics. The audit's extra credential-term canonicalisation costs ~3.6 µs per utterance
(19.1 → 22.7 µs measured on 17,964 generator utterances).

**100k mode** — `make benchmark-100k` (100,000 calls, full stack, 8 processes): precision 0.633, recall 1.000,
F1 0.775, exact outcome 0.873, **3,625 calls/s**, eval latency p50 1.89 / p95 3.01 / p99 4.49 ms (1-min load
average 3.7 at start). A day of traffic (100k calls) is evaluated in about 30 s of compute. Throughput on this
fanless laptop is sensitive to heat and background load: back-to-back runs under load fell to 890–1,240 calls/s
for both pre- and post-audit code, and the pre-audit run on an idle machine measured 4,257 calls/s.

**End-to-end pipeline** — `make run` demo from an empty database (Docker: PostgreSQL + Redis Streams +
2 workers, 300 calls, time-based seed): precision 0.600, recall 1.000, F1 0.750, exact outcome 0.847,
**0 duplicate findings** despite injected duplicates and reordering. Ingest→finding latency p50 3.3 ms,
p95 4.1 ms, p99 6.0 ms. (An earlier run measured p99 12.2 s: calls with deliberately missing events wait for the
10 s grace window before being finalised as INSUFFICIENT_EVIDENCE; whether they reach p99 depends on the seed.)
Gate: DENY without consent, ALLOW after consent. Audit chain: 1,000 concurrent gate calls → `chain_valid: true`.

**HTTP load** — `make load-test` (Locust, 20 users, 60 s, against the Docker API):

| Endpoint | Requests | Failures | Req/s | p50 | p95 | p99 |
|---|---|---|---|---|---|---|
| POST /calls/events | 17,163 | 0 | 287.0 | 2 ms | 16 ms | 87 ms |
| POST /calls/batch (1 call ≈ 10 events) | 3,417 | 0 | 57.1 | 3 ms | 57 ms | 190 ms |
| GET /metrics/overview | 544 | 0 | 9.1 | 11 ms | 250 ms | 670 ms |
| **Aggregated** | **21,124** | **0** | **353.3** | 2 ms | 21 ms | 120 ms |

That is ≈ 850 events/s (~68x the 100k/day average). Workers lagged during the burst (10,164 events queued when
load stopped) and drained the backlog in **24 s**; dead-letter stream empty; no worker restarts. CPU under load
(sampled at 40 s): API 58%, each worker 71%, PostgreSQL 39%, Redis 4%. Locust ran on the same host. A pre-audit
run measured 375.6 req/s, p95 8 ms, drain 9 s; run-to-run variance on this laptop is large, so treat tail
latencies as indicative only.

**Startup time** — `make run` with cached images and an empty database: **52.8 s** including the demo. The first
ever run on this machine took 10 min 24 s, dominated by pulling base images and building over a slow network; it
exceeds the 3-minute target. `make run-local` (no Docker) needs no image pulls.

**ML classifier** — see §9 (test macro-F1 0.781 on held-out templates; artifact is byte-reproducible).

## 11. Performance limitations & assumptions

- **Synthetic data.** The rules and the call generator were written by the same author; rule-only scores on
  the generator are optimistic by construction. The ML model was trained on separate templates. Real call
  transcripts (ASR errors, code-mixed Hindi/English, long calls) are not represented.
- **Engine benchmark ≠ end-to-end.** `make benchmark*` measures the evaluation engine in-process. End-to-end
  numbers come from the pipeline simulation and Locust and include HTTP, Redis and PostgreSQL on one laptop.
- **10x bottlenecks (anticipated, not all measured):** (1) PostgreSQL write amplification — every event is a
  row, every evaluation writes detections; at 10x, batch inserts/COPY and partitioning `call_events` by day are
  needed. (2) Per-event transactions in the worker — currently one transaction per event. (3) Analytics
  queries scan `calls`/`violations`; percentiles are computed in Python; at scale use materialised rollups.
  (4) LLM verifier latency and cost — only uncertain-band utterances are sent, but a real provider at
  hundreds of ms per call needs a separate async pool. (5) Very long transcripts — evaluation is O(events)
  per call and re-runs fully on late events. (6) A single Redis stream; partition by tenant for isolation and
  throughput. The measured bottlenecks are listed with the results.
- The Redis Streams path relies on `XAUTOCLAIM`; concurrent workers on the same call are serialised with a
  row lock on PostgreSQL. SQLite mode is single-node only.

## 12. Security & privacy

- API keys compared in constant time; tenant and role are derived from the key server-side. No endpoint
  accepts a tenant id from the client for reads. Cross-tenant ids return 404 (no existence leak).
- Transcripts are redacted (card/Aadhaar/PAN/account/email/phone/CVV/OTP) before being returned by the API or
  shown in the UI. The raw canonical payload is retained in `call_events.payload` for re-evaluation and is
  never returned by the API — **production deployments must encrypt this column and restrict DB access**
  (not implemented here).
- Validation errors do not echo input values; logs are JSON with correlation IDs and redact secrets/PII.
- Reviews, policy versions and audit logs are append-only (ORM guard); the audit log is hash-chained per tenant
  and verifiable via `GET /audit/verify`. Appends take a per-tenant PostgreSQL advisory lock and a unique
  `(tenant, prev_hash)` index makes a forked chain impossible (concurrent gate calls used to fork it); migration
  `0002` refuses to run on a database whose chain is already forked. The ORM guard does not stop a DBA with direct SQL access; use DB
  permissions/WORM storage for that.
- The LLM prompt wraps conversation text as escaped, untrusted data; verdicts must cite an exact substring.
- The demo keys are public. The UI never works without a valid key and the server enforces roles.

## 13. Tests

```bash
make test
```

Backend: unit (rules, PII, ML, LLM verifier), integration (API, DB constraints, transactions, migrations,
Redis Streams with fakeredis including crash recovery and dead-lettering), invariants (normal + failure case for
each of the 10), adversarial (obfuscation, injection, spoofing, reordering, conflicting events), performance, and
`tests/adversarial/test_audit_findings.py` (regressions for the defects found in the independent audit; see
`docs/AI_ASSISTANCE_LOG.md` incident 4).
Frontend: vitest + Testing Library for the five pages' essential interactions.
