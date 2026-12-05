import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import App from "../App";

type Handler = (url: URL, init?: RequestInit) => unknown;
let routes: Record<string, Handler> = {};
let calls: { url: string; method: string; body?: unknown; key: string | null }[] = [];

function mockFetch() {
  vi.stubGlobal("fetch", vi.fn(async (input: string, init?: RequestInit) => {
    const url = new URL(input, "http://localhost");
    const method = init?.method ?? "GET";
    calls.push({ url: url.pathname + url.search, method, body: init?.body ? JSON.parse(String(init.body)) : undefined,
      key: new Headers(init?.headers).get("X-API-Key") });
    const key = `${method} ${url.pathname}`;
    const h = routes[key];
    if (!h) return new Response(JSON.stringify({ detail: "not found" }), { status: 404 });
    const out = h(url, init);
    if (out instanceof Response) return out;
    return new Response(JSON.stringify(out), { status: 200 });
  }));
}

const overview = {
  total_calls: 120, audited_calls: 118, pending_calls: 2, outcomes: { PASS: 80, VIOLATION: 25, REVIEW_REQUIRED: 13 },
  violating_calls: 25, violation_rate_per_1000: 211.86, findings_by_outcome: {}, critical_incidents: 17, open_reviews: 9,
  latency_ms: { p50: 1.5, p95: 3.2, p99: 9.9, samples: 118 }, queue_wait_ms: { p50: null, p95: null, p99: null },
  benchmark: { run_id: "b1", created_at: "2026-01-01", calls: 1000, precision: 0.913, recall: 0.987, f1: 0.95 },
  trend: [{ date: "2026-01-01", calls: 60, violations: 10, review: 5, insufficient: 2 }],
  top_policies: [{ policy_id: "VG-CRED-001", total: 12, VIOLATION: 12 }],
};

function renderAt(path: string) {
  return render(<MemoryRouter initialEntries={[path]}><App /></MemoryRouter>);
}

beforeEach(() => {
  routes = { "GET /api/v1/health": () => ({ status: "ok", version: "0.1.0" }) };
  calls = [];
  localStorage.setItem("voiceguard.apiKey", "test-key");
  mockFetch();
});

describe("Command Center", () => {
  it("renders metrics returned by the API (no hardcoded values)", async () => {
    routes["GET /api/v1/metrics/overview"] = () => overview;
    routes["GET /api/v1/metrics/agents"] = () => ({ items: [{ agent_id: "agent-x", calls: 10, avg_risk: 0.2, violations: 2, review: 1, insufficient: 0, pass: 7, critical_findings: 1, violation_rate_per_1000: 200 }] });
    renderAt("/");
    expect(await screen.findByText("211.9")).toBeInTheDocument();
    expect(screen.getByText("17")).toBeInTheDocument();
    expect(screen.getByText("91.3%")).toBeInTheDocument();
    expect(screen.getByText("98.7%")).toBeInTheDocument();
    expect(calls.find((c) => c.url.startsWith("/api/v1/metrics/overview"))?.key).toBe("test-key");
  });

  it("shows an empty state when nothing has been audited and sends agent filter", async () => {
    routes["GET /api/v1/metrics/overview"] = () => ({ ...overview, total_calls: 0, audited_calls: 0 });
    routes["GET /api/v1/metrics/agents"] = () => ({ items: [{ agent_id: "agent-x", calls: 0, avg_risk: 0, violations: 0, review: 0, insufficient: 0, pass: 0, critical_findings: 0, violation_rate_per_1000: null }] });
    renderAt("/");
    expect(await screen.findByText("No calls audited yet")).toBeInTheDocument();
    await userEvent.selectOptions(screen.getByLabelText("Agent filter"), "agent-x");
    await waitFor(() => expect(calls.some((c) => c.url.includes("agent_id=agent-x"))).toBe(true));
  });

  it("shows API errors", async () => {
    routes["GET /api/v1/metrics/overview"] = () => new Response(JSON.stringify({ detail: "invalid API key" }), { status: 401 });
    routes["GET /api/v1/metrics/agents"] = () => ({ items: [] });
    renderAt("/");
    expect(await screen.findByRole("alert")).toHaveTextContent("invalid API key");
  });
});

describe("Call Monitor", () => {
  it("searches calls and links to detail", async () => {
    routes["GET /api/v1/calls"] = (u) => ({
      items: u.searchParams.get("q") === "abc" ? [] : [{ id: "1", call_id: "sim-1", tenant_id: "t", agent_id: "agent-1", started_at: null, ended_at: null, outcome: "VIOLATION", risk_score: 0.9, event_count: 9, evaluation_count: 1, evaluated_at: null }],
      total: 1, page: 1, page_size: 25, agents: ["agent-1"],
    });
    renderAt("/calls");
    expect(await screen.findByRole("link", { name: "sim-1" })).toHaveAttribute("href", "/calls/sim-1");
    await userEvent.type(screen.getByLabelText("Search calls"), "abc");
    await userEvent.click(screen.getByRole("button", { name: "Search" }));
    expect(await screen.findByText("No calls match")).toBeInTheDocument();
  });

  it("highlights the offending event in the timeline", async () => {
    routes["GET /api/v1/calls/sim-1"] = () => ({
      id: "1", call_id: "sim-1", tenant_id: "t", agent_id: "a", started_at: null, ended_at: null, outcome: "VIOLATION", risk_score: 0.9,
      event_count: 2, evaluation_count: 1, evaluated_at: null, policy_versions: { "VG-CRED-001": 1 }, model_version: "m", config_digest: "d",
      processing_latency_ms: 1, detections: [],
      events: [
        { event_id: "e0", sequence: 0, event_type: "call_started", speaker: null, timestamp: "2026-01-01T00:00:00Z", text: null, tool_name: null, metadata: {} },
        { event_id: "e1", sequence: 1, event_type: "utterance", speaker: "agent", timestamp: "2026-01-01T00:00:05Z", text: "Tell me your OTP", tool_name: null, metadata: {} },
      ],
      findings: [{ id: "f1", policy_id: "VG-CRED-001", policy_version: 1, outcome: "VIOLATION", severity: "critical", confidence: 0.95, detectors: ["rules"], explanation: "matched", evidence: [{ sequence: 1 }], active: true, review_status: "open" }],
    });
    renderAt("/calls/sim-1");
    const flagged = await screen.findAllByTestId("flagged-event");
    expect(flagged).toHaveLength(1);
    expect(flagged[0]).toHaveTextContent("Tell me your OTP");
  });
});

describe("Violation investigation", () => {
  const detail = {
    id: "v1", call_id: "sim-1", call_uuid: "1", agent_id: "a", policy_id: "VG-CRED-001", policy_version: 1, category: "credential_request",
    outcome: "VIOLATION", severity: "critical", confidence: 0.95, detectors: ["rules"], explanation: "Rule matched OTP request",
    evidence: [{ event_id: "e1", sequence: 1, timestamp: "2026-01-01T00:00:05Z", speaker: "agent", event_type: "utterance", excerpt: "Tell me your OTP" }],
    review_status: "open", active: true, occurred_at: null, created_at: "2026-01-01", model_version: "m", config_digest: "d",
    reviews: [], context: [{ event_id: "e1", sequence: 1, event_type: "utterance", speaker: "agent", timestamp: "x", text: "Tell me your OTP", tool_name: null, metadata: {}, is_evidence: true }],
  };

  it("records a reviewer decision with notes", async () => {
    routes["GET /api/v1/violations/v1"] = () => detail;
    routes["POST /api/v1/violations/v1/review"] = () => ({ id: "r1", decision: "false_positive" });
    renderAt("/violations/v1");
    expect(await screen.findByTestId("evidence-event")).toHaveTextContent("Tell me your OTP");
    await userEvent.type(screen.getByLabelText("Review notes"), "customer quoted a scam");
    await userEvent.click(screen.getByRole("button", { name: "Reject (false positive)" }));
    await waitFor(() => expect(calls.find((c) => c.method === "POST")?.body).toEqual({ decision: "false_positive", notes: "customer quoted a scam" }));
    expect(await screen.findByText(/Recorded: false positive/)).toBeInTheDocument();
  });

  it("surfaces authorization errors from the API", async () => {
    routes["GET /api/v1/violations/v1"] = () => detail;
    routes["POST /api/v1/violations/v1/review"] = () => new Response(JSON.stringify({ detail: "role 'reviewer' required" }), { status: 403 });
    renderAt("/violations/v1");
    await userEvent.click(await screen.findByRole("button", { name: "Confirm violation" }));
    expect(await screen.findByText(/role 'reviewer' required/)).toBeInTheDocument();
  });
});

describe("Policy Studio", () => {
  it("validates a definition before publishing and shows errors", async () => {
    routes["GET /api/v1/policies"] = () => ({ disclaimer: "Illustrative", checks: ["prohibited_credential_request"], items: [
      { policy_id: "VG-CRED-001", name: "Creds", category: "credential_request", current_version: 1, updated_at: "x",
        versions: [{ version: 1, content_hash: "abcdef1234567", created_by: "system", change_note: null, created_at: "x",
          definition: { policy_id: "VG-CRED-001", severity: "critical", check: "prohibited_credential_request", detectors: ["rules"], params: {} } }] }] });
    routes["POST /api/v1/policies/validate"] = () => ({ valid: false, errors: ["severity: Input should be 'low'"] });
    renderAt("/policies");
    expect(await screen.findByText("Creds")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Validate" }));
    expect(await screen.findByText(/severity: Input should be/)).toBeInTheDocument();
    expect(calls.find((c) => c.url === "/api/v1/policies/validate")?.body).toMatchObject({ definition: { policy_id: "VG-CRED-001" } });
  });
});

describe("Benchmark Lab", () => {
  it("runs a detector benchmark and renders measured results", async () => {
    const block = { calls: 100, events: 900, call_level: { precision: 0.8, recall: 1, f1: 0.889, tp: 40, fp: 10, fn: 0 }, exact_outcome_accuracy: 0.85,
      confusion_matrix: { labels: ["PASS", "VIOLATION", "REVIEW_REQUIRED", "INSUFFICIENT_EVIDENCE"], matrix: [[50, 0, 10, 0], [0, 30, 0, 0], [0, 0, 0, 0], [0, 0, 0, 10]] },
      per_policy: { "VG-CRED-001": { precision: 1, recall: 1, f1: 1, tp: 5, fp: 0, fn: 0 } },
      throughput: { wall_seconds: 0.2, calls_per_second: 500, events_per_second: 4500 }, latency_ms: { p50: 1, p95: 2, p99: 3 } };
    routes["GET /api/v1/benchmarks"] = () => ({ items: [] });
    routes["POST /api/v1/benchmarks/run"] = () => ({ id: "b1", kind: "detector", config: { calls: 100, seed: 7 }, created_at: "x", created_by: "k",
      environment: { platform: "test", cpu_count: 4, python: "3.12" }, results: { configs: { rules_only: block, full: block } } });
    renderAt("/benchmarks");
    await userEvent.click(await screen.findByRole("button", { name: "Run detector benchmark" }));
    expect(await screen.findByText("Full stack")).toBeInTheDocument();
    expect(screen.getAllByText("88.9%").length).toBe(2);
    expect(screen.getAllByLabelText("Confusion matrix")).toHaveLength(2);
    expect(calls.find((c) => c.url === "/api/v1/benchmarks/run")?.body).toMatchObject({ calls: 1000, adversarial_ratio: 0.3 });
  });
});

