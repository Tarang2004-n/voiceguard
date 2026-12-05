import { useEffect, useState } from "react";
import { Bar, BarChart, CartesianGrid, Legend, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { download, post, useApi } from "../api";
import { PageHeader } from "../components/Layout";
import { Button, Card, Empty, ErrorState, Field, Loading, Stat, cx, fmt, inputCls } from "../components/ui";
import type { BenchmarkRun, ScoreBlock } from "../types";
import { CHART, tooltipStyle } from "./CommandCenter";

const CONFIG_LABEL: Record<string, string> = { rules_only: "Rules + PII + event log", ml_only: "ML + LLM + PII + event log", full: "Full stack" };

function Confusion({ cm }: { cm: ScoreBlock["confusion_matrix"] }) {
  const max = Math.max(1, ...cm.matrix.flat());
  const short = (l: string) => ({ PASS: "PASS", VIOLATION: "VIOL", REVIEW_REQUIRED: "REVIEW", INSUFFICIENT_EVIDENCE: "INSUFF" }[l] ?? l);
  return (
    <table className="text-xs" aria-label="Confusion matrix">
      <thead><tr><th className="p-1 text-left text-ink-400">expected ↓ / predicted →</th>{cm.labels.map((l) => <th key={l} className="p-1 font-mono font-medium text-ink-300">{short(l)}</th>)}</tr></thead>
      <tbody>
        {cm.matrix.map((row, i) => (
          <tr key={cm.labels[i]}>
            <th className="p-1 text-left font-mono font-medium text-ink-300">{short(cm.labels[i])}</th>
            {row.map((v, j) => (
              <td key={j} className={cx("num w-16 p-1 text-center", i === j ? "text-ink-100" : v ? "text-crit" : "text-ink-500")}
                style={{ background: `rgba(${i === j ? "52,199,123" : "240,82,79"}, ${v ? 0.08 + 0.5 * (v / max) : 0})` }}>{v}</td>
            ))}
          </tr>
        ))}
      </tbody>
    </table>
  );
}

function ScoreView({ name, s }: { name: string; s: ScoreBlock }) {
  return (
    <Card title={CONFIG_LABEL[name] ?? name}>
      <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
        <Stat label="Precision" value={fmt.pct(s.call_level.precision)} />
        <Stat label="Recall" value={fmt.pct(s.call_level.recall)} />
        <Stat label="F1" value={fmt.pct(s.call_level.f1)} />
        <Stat label="Exact outcome" value={fmt.pct(s.exact_outcome_accuracy)} />
      </div>
      <div className="mt-4 grid gap-4 lg:grid-cols-2">
        <div><div className="mb-2 text-xs text-ink-400">Outcome confusion matrix</div><Confusion cm={s.confusion_matrix} /></div>
        <div>
          <div className="mb-2 text-xs text-ink-400">Per policy</div>
          <table className="w-full text-xs">
            <thead><tr className="text-left text-ink-400"><th className="pb-1 font-medium">Policy</th><th className="pb-1 text-right font-medium">P</th><th className="pb-1 text-right font-medium">R</th><th className="pb-1 text-right font-medium">F1</th><th className="pb-1 text-right font-medium">TP/FP/FN</th></tr></thead>
            <tbody>
              {Object.entries(s.per_policy).map(([p, m]) => (
                <tr key={p} className="border-t border-ink-800"><td className="py-1 font-mono">{p}</td><td className="num py-1 text-right">{fmt.pct(m.precision)}</td><td className="num py-1 text-right">{fmt.pct(m.recall)}</td><td className="num py-1 text-right">{fmt.pct(m.f1)}</td><td className="num py-1 text-right text-ink-300">{m.tp}/{m.fp}/{m.fn}</td></tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
      <div className="mt-3 flex flex-wrap gap-4 text-xs text-ink-300">
        {s.throughput && <span>{fmt.num(s.throughput.calls_per_second, 1)} calls/s · {fmt.num(s.throughput.events_per_second, 0)} events/s</span>}
        {s.latency_ms && <span>latency p50 {fmt.ms(s.latency_ms.p50)} · p95 {fmt.ms(s.latency_ms.p95)} · p99 {fmt.ms(s.latency_ms.p99)}</span>}
        {s.processing_latency_ms && <span>pipeline latency p50 {fmt.ms(s.processing_latency_ms.p50)} · p95 {fmt.ms(s.processing_latency_ms.p95)}</span>}
        {s.duplicate_findings !== undefined && <span>duplicate findings: {s.duplicate_findings}</span>}
        {s.pending_calls ? <span className="text-warn">{s.pending_calls} calls still pending</span> : null}
      </div>
    </Card>
  );
}

export default function BenchmarkLab() {
  const runs = useApi<{ items: BenchmarkRun[] }>("/benchmarks");
  const [calls, setCalls] = useState(200);
  const [adv, setAdv] = useState(30);
  const [seed, setSeed] = useState(7);
  const [dup, setDup] = useState(5);
  const [benchCalls, setBenchCalls] = useState(1000);
  const [busy, setBusy] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [current, setCurrent] = useState<BenchmarkRun | null>(null);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const detail = useApi<BenchmarkRun>(selectedId ? `/simulations/${selectedId}` : null);

  useEffect(() => { if (detail.data) setCurrent(detail.data); }, [detail.data]);

  async function run(kind: "simulation" | "detector") {
    setBusy(kind); setErr(null);
    try {
      const r = kind === "simulation"
        ? await post<BenchmarkRun>("/simulations/run", { calls, seed, adversarial_ratio: adv / 100, duplicate_ratio: dup / 100, reorder_ratio: dup / 100 })
        : await post<BenchmarkRun>("/benchmarks/run", { calls: benchCalls, seed, adversarial_ratio: adv / 100, duplicate_ratio: dup / 100, reorder_ratio: dup / 100 });
      setCurrent(r); setSelectedId(null); runs.reload();
    } catch (e) { setErr((e as Error).message); } finally { setBusy(null); }
  }

  const blocks: [string, ScoreBlock][] = current
    ? current.kind === "detector" ? Object.entries(current.results.configs ?? {}) : current.score ? [["pipeline", current.score]] : []
    : [];
  const comparison = current?.kind === "detector"
    ? Object.entries(current.results.configs ?? {}).map(([k, v]) => ({ name: CONFIG_LABEL[k] ?? k, precision: v.call_level.precision ?? 0, recall: v.call_level.recall ?? 0, f1: v.call_level.f1 ?? 0 }))
    : [];

  return (
    <div>
      <PageHeader title="Benchmark Lab" subtitle="Seeded synthetic traffic with known ground truth. Results are measured on this machine at run time and are not production metrics." />
      <div className="grid gap-5 xl:grid-cols-[360px_1fr]">
        <div className="space-y-5">
          <Card title="Workload">
            <div className="grid grid-cols-2 gap-3">
              <Field label="Seed"><input type="number" className={inputCls} value={seed} onChange={(e) => setSeed(Number(e.target.value))} /></Field>
              <Field label={`Adversarial ${adv}%`}><input aria-label="Adversarial percentage" type="range" min={0} max={100} value={adv} onChange={(e) => setAdv(Number(e.target.value))} /></Field>
              <Field label={`Duplicate/reorder ${dup}%`}><input aria-label="Duplicate percentage" type="range" min={0} max={50} value={dup} onChange={(e) => setDup(Number(e.target.value))} /></Field>
            </div>
          </Card>
          <Card title="Generate & ingest calls">
            <p className="mb-3 text-xs text-ink-400">Pushes calls through the real ingestion → queue → detection → storage pipeline, then scores stored outcomes against ground truth. Populates the dashboards.</p>
            <Field label="Calls (max 2,000)"><input aria-label="Simulation calls" type="number" min={1} max={2000} className={inputCls} value={calls} onChange={(e) => setCalls(Number(e.target.value))} /></Field>
            <div className="mt-3"><Button disabled={!!busy} onClick={() => run("simulation")}>{busy === "simulation" ? "Running…" : "Run pipeline simulation"}</Button></div>
          </Card>
          <Card title="Compare detectors">
            <p className="mb-3 text-xs text-ink-400">Evaluates the same seeded calls in-process with three detector configurations. Nothing is written except the run record.</p>
            <Field label="Calls (max 20,000)"><input aria-label="Benchmark calls" type="number" min={10} max={20000} className={inputCls} value={benchCalls} onChange={(e) => setBenchCalls(Number(e.target.value))} /></Field>
            <div className="mt-3"><Button disabled={!!busy} onClick={() => run("detector")}>{busy === "detector" ? "Running…" : "Run detector benchmark"}</Button></div>
          </Card>
          {err && <ErrorState message={err} />}
          <Card title="History">
            {runs.loading && !runs.data && <Loading />}
            {runs.error && <ErrorState message={runs.error} onRetry={runs.reload} />}
            {runs.data && runs.data.items.length === 0 && <Empty title="No runs yet" />}
            <ul className="space-y-1">
              {runs.data?.items.map((r) => (
                <li key={r.id}>
                  <button onClick={() => setSelectedId(r.id)} className={cx("w-full rounded-lg px-3 py-2 text-left text-xs hover:bg-ink-850", current?.id === r.id && "bg-ink-800")}>
                    <div className="flex justify-between"><span className="font-medium text-ink-100">{r.kind === "detector" ? "Detector benchmark" : "Pipeline simulation"}</span><span className="num text-ink-400">{String(r.config.calls)} calls</span></div>
                    <div className="text-ink-400">{fmt.time(r.created_at)} · seed {String(r.config.seed)}</div>
                  </button>
                </li>
              ))}
            </ul>
          </Card>
        </div>
        <div className="space-y-5">
          {busy && <Card><Loading label={busy === "simulation" ? "Ingesting and evaluating calls…" : "Evaluating detector configurations…"} /></Card>}
          {!current && !busy && <Empty title="Run a workload or pick a past run" hint="Results include precision, recall, F1, confusion matrices, throughput and latency percentiles." />}
          {current && (
            <>
              <Card title="Run" actions={<>
                <Button variant="ghost" onClick={() => download(`/benchmarks/${current.id}/export?format=csv`, `voiceguard-${current.id}.csv`)}>CSV</Button>
                <Button variant="ghost" onClick={() => download(`/benchmarks/${current.id}/export?format=json`, `voiceguard-${current.id}.json`)}>JSON</Button>
              </>}>
                <div className="flex flex-wrap gap-x-6 gap-y-1 text-xs text-ink-300">
                  <span>{current.kind === "detector" ? "Detector benchmark" : "Pipeline simulation"}</span>
                  <span>config: <span className="font-mono">{JSON.stringify(current.config)}</span></span>
                  <span>env: {String(current.environment.platform ?? "")} · {String(current.environment.cpu_count ?? "")} CPUs · Python {String(current.environment.python ?? "")}</span>
                  {current.results.ingest && <span>ingest: {fmt.num(current.results.ingest.events_per_second, 0)} events/s over {current.results.ingest.wall_seconds}s</span>}
                </div>
                {current.results.notes && <p className="mt-2 text-xs text-ink-400">{current.results.notes}</p>}
              </Card>
              {comparison.length > 1 && (
                <Card title="Detector comparison (call level)">
                  <div className="h-64">
                    <ResponsiveContainer>
                      <BarChart data={comparison}>
                        <CartesianGrid stroke={CHART.grid} vertical={false} />
                        <XAxis dataKey="name" stroke={CHART.axis} fontSize={11} />
                        <YAxis domain={[0, 1]} stroke={CHART.axis} fontSize={11} />
                        <Tooltip {...tooltipStyle} />
                        <Legend wrapperStyle={{ fontSize: 12 }} />
                        <Bar dataKey="precision" fill={CHART.accent} />
                        <Bar dataKey="recall" fill={CHART.ok} />
                        <Bar dataKey="f1" fill={CHART.warn} />
                      </BarChart>
                    </ResponsiveContainer>
                  </div>
                </Card>
              )}
              {blocks.map(([name, s]) => <ScoreView key={name} name={name} s={s} />)}
            </>
          )}
        </div>
      </div>
    </div>
  );
}
