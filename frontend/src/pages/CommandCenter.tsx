import { useState } from "react";
import { Link } from "react-router-dom";
import {
  Bar, BarChart, CartesianGrid, ComposedChart, Legend, Line, ResponsiveContainer, Tooltip, XAxis, YAxis,
} from "recharts";
import { qs, useApi } from "../api";
import { PageHeader } from "../components/Layout";
import { Card, Empty, ErrorState, Field, Loading, Stat, fmt, inputCls } from "../components/ui";
import type { AgentRisk, Overview } from "../types";

export const CHART = {
  grid: "#232931", axis: "#6b7584", crit: "#f0524f", warn: "#f2a93b", info: "#8aa4ff", ok: "#34c77b", accent: "#6d8dff",
};
export const tooltipStyle = {
  contentStyle: { background: "#14181d", border: "1px solid #2e3540", borderRadius: 8, fontSize: 12 },
  labelStyle: { color: "#b9c0cb" },
};

function toIso(d: string, end = false) {
  return d ? `${d}T${end ? "23:59:59" : "00:00:00"}Z` : undefined;
}

export default function CommandCenter() {
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");
  const [agent, setAgent] = useState("");
  const filter = qs({ date_from: toIso(from), date_to: toIso(to, true), agent_id: agent });
  const ov = useApi<Overview>(`/metrics/overview${filter}`);
  const ag = useApi<{ items: AgentRisk[] }>(`/metrics/agents${qs({ date_from: toIso(from), date_to: toIso(to, true) })}`);
  const o = ov.data;

  return (
    <div>
      <PageHeader title="Command Center" subtitle="Live safety posture computed from stored audit results.">
        <Field label="From"><input type="date" className={inputCls} value={from} onChange={(e) => setFrom(e.target.value)} /></Field>
        <Field label="To"><input type="date" className={inputCls} value={to} onChange={(e) => setTo(e.target.value)} /></Field>
        <Field label="Agent">
          <select aria-label="Agent filter" className={inputCls} value={agent} onChange={(e) => setAgent(e.target.value)}>
            <option value="">All agents</option>
            {(ag.data?.items ?? []).map((a) => <option key={a.agent_id} value={a.agent_id}>{a.agent_id}</option>)}
          </select>
        </Field>
      </PageHeader>

      {ov.error && <ErrorState message={ov.error} onRetry={ov.reload} />}
      {ov.loading && !o && <Loading />}
      {o && o.total_calls === 0 && (
        <Empty title="No calls audited yet"
          hint={<>Ingest events through the API or generate synthetic traffic in the <Link className="text-accent" to="/benchmarks">Benchmark Lab</Link>.</>} />
      )}
      {o && o.total_calls > 0 && (
        <div className="space-y-5">
          <div className="grid grid-cols-2 gap-3 lg:grid-cols-4 xl:grid-cols-8">
            <Stat label="Audited calls" value={fmt.num(o.audited_calls)} hint={o.pending_calls ? `${o.pending_calls} pending` : "all evaluated"} />
            <Stat label="Violating calls" value={fmt.num(o.violating_calls)} tone="crit" />
            <Stat label="Rate / 1,000" value={fmt.num(o.violation_rate_per_1000, 1)} tone="crit" hint="violating calls" />
            <Stat label="Critical incidents" value={fmt.num(o.critical_incidents)} tone="crit" hint="critical-severity violations" />
            <Stat label="Open reviews" value={fmt.num(o.open_reviews)} tone="warn" />
            <Stat label="Precision" value={fmt.pct(o.benchmark?.precision)} hint={o.benchmark ? `benchmark · ${o.benchmark.calls} synthetic calls` : "run a benchmark"} />
            <Stat label="Recall" value={fmt.pct(o.benchmark?.recall)} hint={o.benchmark ? "full detector stack" : "run a benchmark"} />
            <Stat label="Latency p50 / p95" value={<span className="text-lg">{fmt.ms(o.latency_ms.p50)} / {fmt.ms(o.latency_ms.p95)}</span>}
              hint={`p99 ${fmt.ms(o.latency_ms.p99)} · ${o.latency_ms.samples ?? 0} samples`} />
          </div>

          <div className="grid gap-5 xl:grid-cols-3">
            <Card title="Violation trend" className="xl:col-span-2">
              <div className="h-72" data-testid="trend-chart">
                <ResponsiveContainer>
                  <ComposedChart data={o.trend}>
                    <CartesianGrid stroke={CHART.grid} vertical={false} />
                    <XAxis dataKey="date" stroke={CHART.axis} fontSize={11} tickLine={false} />
                    <YAxis stroke={CHART.axis} fontSize={11} tickLine={false} axisLine={false} />
                    <Tooltip {...tooltipStyle} />
                    <Legend wrapperStyle={{ fontSize: 12 }} />
                    <Bar dataKey="violations" stackId="o" fill={CHART.crit} name="Violation" />
                    <Bar dataKey="review" stackId="o" fill={CHART.warn} name="Review required" />
                    <Bar dataKey="insufficient" stackId="o" fill={CHART.info} name="Insufficient evidence" radius={[3, 3, 0, 0]} />
                    <Line type="monotone" dataKey="calls" stroke={CHART.accent} dot={false} strokeWidth={2} name="Calls" />
                  </ComposedChart>
                </ResponsiveContainer>
              </div>
            </Card>
            <Card title="Outcome distribution">
              <ul className="space-y-3">
                {(["PASS", "VIOLATION", "REVIEW_REQUIRED", "INSUFFICIENT_EVIDENCE", "PENDING"] as const).map((k) => {
                  const n = o.outcomes[k] ?? 0;
                  const pct = o.total_calls ? (n / o.total_calls) * 100 : 0;
                  const c = { PASS: CHART.ok, VIOLATION: CHART.crit, REVIEW_REQUIRED: CHART.warn, INSUFFICIENT_EVIDENCE: CHART.info, PENDING: CHART.axis }[k];
                  return (
                    <li key={k}>
                      <div className="mb-1 flex justify-between text-xs"><span className="text-ink-200">{k.replace("_", " ").toLowerCase()}</span><span className="num text-ink-300">{n} · {pct.toFixed(1)}%</span></div>
                      <div className="h-1.5 rounded-full bg-ink-800"><div className="h-1.5 rounded-full" style={{ width: `${pct}%`, background: c }} /></div>
                    </li>
                  );
                })}
              </ul>
            </Card>
          </div>

          <div className="grid gap-5 xl:grid-cols-2">
            <Card title="Risk by agent">
              {ag.data && ag.data.items.length ? (
                <div className="h-72">
                  <ResponsiveContainer>
                    <BarChart data={ag.data.items} layout="vertical" margin={{ left: 40 }}>
                      <CartesianGrid stroke={CHART.grid} horizontal={false} />
                      <XAxis type="number" stroke={CHART.axis} fontSize={11} />
                      <YAxis type="category" dataKey="agent_id" stroke={CHART.axis} fontSize={11} width={130} />
                      <Tooltip {...tooltipStyle} />
                      <Legend wrapperStyle={{ fontSize: 12 }} />
                      <Bar dataKey="violations" stackId="a" fill={CHART.crit} name="Violation" />
                      <Bar dataKey="review" stackId="a" fill={CHART.warn} name="Review" />
                      <Bar dataKey="insufficient" stackId="a" fill={CHART.info} name="Insufficient" />
                      <Bar dataKey="pass" stackId="a" fill="#2b3a33" name="Pass" />
                    </BarChart>
                  </ResponsiveContainer>
                </div>
              ) : <Empty title="No agent data" />}
            </Card>
            <Card title="Most frequently triggered policies">
              {o.top_policies.length ? (
                <table className="w-full text-sm">
                  <thead><tr className="text-left text-xs text-ink-400"><th className="pb-2 font-medium">Policy</th><th className="pb-2 text-right font-medium">Violation</th><th className="pb-2 text-right font-medium">Review</th><th className="pb-2 text-right font-medium">Insufficient</th><th className="pb-2 text-right font-medium">Total</th></tr></thead>
                  <tbody>
                    {o.top_policies.map((p) => (
                      <tr key={p.policy_id} className="border-t border-ink-800">
                        <td className="py-2"><Link className="font-mono text-xs text-accent hover:underline" to={`/violations?policy_id=${p.policy_id}`}>{p.policy_id}</Link></td>
                        <td className="num py-2 text-right text-crit">{p.VIOLATION ?? 0}</td>
                        <td className="num py-2 text-right text-warn">{p.REVIEW_REQUIRED ?? 0}</td>
                        <td className="num py-2 text-right text-info">{p.INSUFFICIENT_EVIDENCE ?? 0}</td>
                        <td className="num py-2 text-right">{p.total}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              ) : <Empty title="No findings in this window" />}
              {ag.data && (
                <div className="mt-4 grid grid-cols-2 gap-2 text-xs text-ink-300 md:grid-cols-4">
                  {ag.data.items.map((a) => (
                    <div key={a.agent_id} className="rounded-lg bg-ink-850 px-3 py-2">
                      <div className="truncate font-mono text-[11px]">{a.agent_id}</div>
                      <div className="num mt-0.5 text-ink-100">{fmt.num(a.violation_rate_per_1000, 1)}<span className="text-ink-400"> /1k</span></div>
                      <div className="num text-ink-400">avg risk {a.avg_risk.toFixed(2)}</div>
                    </div>
                  ))}
                </div>
              )}
            </Card>
          </div>
          <p className="text-xs text-ink-400">Queue wait p50/p95: {fmt.ms(o.queue_wait_ms.p50)} / {fmt.ms(o.queue_wait_ms.p95)}. Precision/recall come from the latest stored benchmark run on synthetic calls, not from production traffic.</p>
        </div>
      )}
    </div>
  );
}
