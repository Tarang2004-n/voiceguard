export type Outcome = "PASS" | "VIOLATION" | "REVIEW_REQUIRED" | "INSUFFICIENT_EVIDENCE" | "PENDING";
export type Severity = "low" | "medium" | "high" | "critical";

export interface Paged<T> { items: T[]; total: number; page: number; page_size: number }

export interface CallSummary {
  id: string; call_id: string; tenant_id: string; agent_id: string; started_at: string | null;
  ended_at: string | null; outcome: Outcome; risk_score: number | null; event_count: number;
  evaluation_count: number; evaluated_at: string | null;
}

export interface Evidence {
  event_id?: string | null; sequence?: number | null; timestamp?: string | null; speaker?: string | null;
  event_type?: string | null; excerpt?: string | null; note?: string | null;
}

export interface Finding {
  id: string; policy_id: string; policy_version: number; outcome: Outcome; severity: Severity;
  confidence: number; detectors: string[]; explanation: string; evidence: Evidence[]; active: boolean;
  review_status: string;
}

export interface CallEventView {
  event_id: string; sequence: number; event_type: string; speaker: string | null; timestamp: string;
  text: string | null; tool_name: string | null; metadata: Record<string, unknown>;
}

export interface CallDetail extends CallSummary {
  policy_versions: Record<string, number>; model_version: string | null; config_digest: string | null;
  processing_latency_ms: number | null; events: CallEventView[]; findings: Finding[];
  detections: { detector: string; label: string; confidence: number; sequence: number | null }[];
}

export interface ViolationSummary extends Omit<Finding, "id"> {
  id: string; call_id: string | null; call_uuid: string; agent_id: string; category: string;
  occurred_at: string | null; created_at: string; model_version: string; config_digest: string;
}

export interface ViolationDetail extends ViolationSummary {
  reviews: { id: string; reviewer: string; decision: string; notes: string | null; created_at: string }[];
  context: (CallEventView & { is_evidence: boolean })[];
}

export interface Percentiles { p50: number | null; p95: number | null; p99: number | null; samples?: number }

export interface Overview {
  total_calls: number; audited_calls: number; pending_calls: number; outcomes: Record<string, number>;
  violating_calls: number; violation_rate_per_1000: number | null; findings_by_outcome: Record<string, number>;
  critical_incidents: number; open_reviews: number; latency_ms: Percentiles; queue_wait_ms: Percentiles;
  benchmark: { run_id: string; created_at: string; calls: number; precision: number | null; recall: number | null;
    f1: number | null } | null;
  trend: { date: string; calls: number; violations: number; review: number; insufficient: number }[];
  top_policies: ({ policy_id: string; total: number } & Record<string, number | string>)[];
}

export interface AgentRisk {
  agent_id: string; calls: number; avg_risk: number; violations: number; review: number; insufficient: number;
  pass: number; critical_findings: number; violation_rate_per_1000: number | null;
}

export interface PolicyVersionView {
  version: number; definition: Record<string, unknown>; content_hash: string; created_by: string;
  change_note: string | null; created_at: string;
}
export interface PolicyView {
  policy_id: string; name: string; category: string; current_version: number; updated_at: string;
  versions: PolicyVersionView[];
}

export interface PRF { precision: number | null; recall: number | null; f1: number | null; tp: number; fp: number; fn: number }
export interface ScoreBlock {
  calls?: number; scored_calls?: number; events?: number; call_level: PRF; exact_outcome_accuracy: number | null;
  confusion_matrix: { labels: string[]; matrix: number[][] }; per_policy: Record<string, PRF>;
  throughput?: { wall_seconds: number; calls_per_second: number | null; events_per_second: number | null };
  latency_ms?: Percentiles & { max?: number | null }; processing_latency_ms?: Percentiles;
  pending_calls?: number; duplicate_findings?: number; errors_by_scenario?: Record<string, number>;
}
export interface BenchmarkRun {
  id: string; kind: "detector" | "simulation"; config: Record<string, unknown>; created_at: string; created_by: string;
  environment: Record<string, unknown>;
  results: { configs?: Record<string, ScoreBlock>; resources?: Record<string, number>; notes?: string;
    ingest?: { events_published: number; wall_seconds: number; events_per_second: number } };
  score?: ScoreBlock;
}
