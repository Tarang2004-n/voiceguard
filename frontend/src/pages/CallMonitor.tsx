import { useState } from "react";
import { Link, useParams } from "react-router-dom";
import { qs, useApi } from "../api";
import { PageHeader } from "../components/Layout";
import { Card, Empty, ErrorState, Field, Loading, OutcomeBadge, Pager, SeverityTag, cx, fmt, inputCls } from "../components/ui";
import type { CallDetail, CallSummary, Paged } from "../types";

const OUTCOMES = ["", "PASS", "VIOLATION", "REVIEW_REQUIRED", "INSUFFICIENT_EVIDENCE", "PENDING"];

export function CallList() {
  const [page, setPage] = useState(1);
  const [q, setQ] = useState("");
  const [search, setSearch] = useState("");
  const [outcome, setOutcome] = useState("");
  const [agent, setAgent] = useState("");
  const { data, error, loading, reload } = useApi<Paged<CallSummary> & { agents: string[] }>(
    `/calls${qs({ page, page_size: 25, q: search, outcome, agent_id: agent })}`);

  return (
    <div>
      <PageHeader title="Call Monitor" subtitle="Every ingested call with its evaluation state. Transcripts are shown with PII redacted.">
        <form className="flex items-end gap-2" onSubmit={(e) => { e.preventDefault(); setPage(1); setSearch(q); }}>
          <Field label="Search call or agent ID"><input aria-label="Search calls" className={inputCls} value={q} onChange={(e) => setQ(e.target.value)} placeholder="sim-…" /></Field>
          <button type="submit" className="rounded-lg border border-ink-600 px-3 py-1.5 text-sm text-ink-200 hover:bg-ink-800">Search</button>
        </form>
        <Field label="Outcome">
          <select aria-label="Outcome filter" className={inputCls} value={outcome} onChange={(e) => { setPage(1); setOutcome(e.target.value); }}>
            {OUTCOMES.map((o) => <option key={o} value={o}>{o || "All outcomes"}</option>)}
          </select>
        </Field>
        <Field label="Agent">
          <select aria-label="Agent" className={inputCls} value={agent} onChange={(e) => { setPage(1); setAgent(e.target.value); }}>
            <option value="">All agents</option>
            {(data?.agents ?? []).map((a) => <option key={a}>{a}</option>)}
          </select>
        </Field>
      </PageHeader>
      <Card>
        {error && <ErrorState message={error} onRetry={reload} />}
        {loading && !data && <Loading />}
        {data && data.items.length === 0 && <Empty title="No calls match" hint="Adjust filters or ingest calls." />}
        {data && data.items.length > 0 && (
          <div className="overflow-x-auto">
            <table className="w-full text-sm">
              <thead>
                <tr className="text-left text-xs text-ink-400">
                  <th className="pb-2 font-medium">Call</th><th className="pb-2 font-medium">Agent</th><th className="pb-2 font-medium">Tenant</th>
                  <th className="pb-2 font-medium">Started</th><th className="pb-2 font-medium">Events</th><th className="pb-2 font-medium">Risk</th><th className="pb-2 font-medium">State</th>
                </tr>
              </thead>
              <tbody className={cx(loading && "opacity-60")}>
                {data.items.map((c) => (
                  <tr key={c.id} className="border-t border-ink-800 hover:bg-ink-850/60">
                    <td className="py-2"><Link to={`/calls/${encodeURIComponent(c.call_id)}`} className="font-mono text-xs text-accent hover:underline">{c.call_id}</Link></td>
                    <td className="py-2 font-mono text-xs text-ink-200">{c.agent_id}</td>
                    <td className="py-2 text-xs text-ink-300">{c.tenant_id}</td>
                    <td className="py-2 text-xs text-ink-300">{fmt.time(c.started_at)}</td>
                    <td className="num py-2 text-xs">{c.event_count}</td>
                    <td className="num py-2 text-xs">{c.risk_score === null ? "—" : c.risk_score.toFixed(2)}</td>
                    <td className="py-2"><OutcomeBadge outcome={c.outcome} /></td>
                  </tr>
                ))}
              </tbody>
            </table>
            <Pager page={data.page} pageSize={data.page_size} total={data.total} onPage={setPage} />
          </div>
        )}
      </Card>
    </div>
  );
}

const EVENT_TONE: Record<string, string> = {
  auth_verified: "text-ok", auth_failed: "text-crit", consent_granted: "text-ok", consent_denied: "text-warn",
  tool_call_executed: "text-accent", tool_call_blocked: "text-crit", tool_call_requested: "text-ink-200",
};

export function CallDetailPage() {
  const { id = "" } = useParams();
  const { data: c, error, loading, reload } = useApi<CallDetail>(`/calls/${encodeURIComponent(id)}`);
  const flagged = new Map<number, string>();
  c?.findings.filter((f) => f.active).forEach((f) => f.evidence.forEach((e) => {
    if (e.sequence !== null && e.sequence !== undefined) flagged.set(e.sequence, f.outcome);
  }));

  return (
    <div>
      <PageHeader title={`Call ${id}`} subtitle={c ? `${c.agent_id} · ${c.tenant_id} · ${fmt.time(c.started_at)}` : undefined}>
        {c && <OutcomeBadge outcome={c.outcome} />}
        <Link to="/calls" className="text-sm text-ink-300 hover:text-ink-100">← All calls</Link>
      </PageHeader>
      {error && <ErrorState message={error} onRetry={reload} />}
      {loading && !c && <Loading />}
      {c && (
        <div className="grid gap-5 xl:grid-cols-[1.4fr_1fr]">
          <Card title="Transcript & event timeline">
            <ol className="space-y-2">
              {c.events.map((e) => {
                const mark = flagged.get(e.sequence);
                return (
                  <li key={e.event_id} data-testid={mark ? "flagged-event" : undefined}
                    className={cx("rounded-lg border px-3 py-2",
                      mark === "VIOLATION" ? "border-crit/50 bg-crit/8" : mark === "REVIEW_REQUIRED" ? "border-warn/50 bg-warn/8" : mark ? "border-info/40 bg-info/6" : "border-ink-800 bg-ink-850/40")}>
                    <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-[11px] text-ink-400">
                      <span className="num font-mono">#{e.sequence}</span>
                      <span className="num">{new Date(e.timestamp).toLocaleTimeString()}</span>
                      {e.event_type === "utterance"
                        ? <span className={cx("font-semibold uppercase", e.speaker === "agent" ? "text-accent" : "text-ink-200")}>{e.speaker}</span>
                        : <span className={cx("font-mono", EVENT_TONE[e.event_type] ?? "text-ink-300")}>{e.event_type}{e.tool_name ? ` · ${e.tool_name}` : ""}{e.metadata?.scope ? ` · scope=${String(e.metadata.scope)}` : ""}</span>}
                    </div>
                    {e.text && <p className="mt-1 text-sm text-ink-100">{e.text}</p>}
                  </li>
                );
              })}
            </ol>
          </Card>
          <div className="space-y-5">
            <Card title={`Findings (${c.findings.length})`}>
              {c.findings.length === 0 ? <Empty title="No findings" hint="All applicable policies passed with sufficient evidence." /> : (
                <ul className="space-y-3">
                  {c.findings.map((f) => (
                    <li key={f.id} className={cx("rounded-lg border border-ink-700 p-3", !f.active && "opacity-50")}>
                      <div className="flex items-center justify-between gap-2">
                        <Link to={`/violations/${f.id}`} className="font-mono text-xs text-accent hover:underline">{f.policy_id} v{f.policy_version}</Link>
                        <OutcomeBadge outcome={f.outcome} />
                      </div>
                      <p className="mt-1.5 text-sm text-ink-200">{f.explanation}</p>
                      <div className="mt-2 flex flex-wrap gap-3 text-xs text-ink-400">
                        <SeverityTag severity={f.severity} /><span>conf {f.confidence.toFixed(2)}</span><span>{f.detectors.join(" + ")}</span>
                        {!f.active && <span>superseded by later evidence</span>}<span>review: {f.review_status}</span>
                      </div>
                    </li>
                  ))}
                </ul>
              )}
            </Card>
            <Card title="Evaluation provenance">
              <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1.5 text-xs">
                <dt className="text-ink-400">Evaluations</dt><dd className="num">{c.evaluation_count}</dd>
                <dt className="text-ink-400">Evaluated</dt><dd>{fmt.time(c.evaluated_at)}</dd>
                <dt className="text-ink-400">Latency</dt><dd>{fmt.ms(c.processing_latency_ms)}</dd>
                <dt className="text-ink-400">Config digest</dt><dd className="font-mono">{c.config_digest ?? "—"}</dd>
                <dt className="text-ink-400">Models</dt><dd className="font-mono break-all">{c.model_version ?? "—"}</dd>
                <dt className="text-ink-400">Policies</dt>
                <dd className="font-mono">{Object.entries(c.policy_versions ?? {}).map(([k, v]) => `${k}@v${v}`).join(", ") || "—"}</dd>
              </dl>
            </Card>
          </div>
        </div>
      )}
    </div>
  );
}
