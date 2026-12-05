import { useState } from "react";
import { Link, useParams, useSearchParams } from "react-router-dom";
import { post, qs, useApi } from "../api";
import { PageHeader } from "../components/Layout";
import { Button, Card, Empty, ErrorState, Field, Loading, OutcomeBadge, Pager, SeverityTag, cx, fmt, inputCls } from "../components/ui";
import type { Paged, ViolationDetail, ViolationSummary } from "../types";

export function ViolationList() {
  const [params, setParams] = useSearchParams();
  const [page, setPage] = useState(1);
  const f = {
    outcome: params.get("outcome") ?? "", severity: params.get("severity") ?? "",
    policy_id: params.get("policy_id") ?? "", review_status: params.get("review_status") ?? "open",
  };
  const set = (k: string, v: string) => { const n = new URLSearchParams(params); if (v) { n.set(k, v); } else { n.delete(k); } setParams(n); setPage(1); };
  const { data, error, loading, reload } = useApi<Paged<ViolationSummary>>(`/violations${qs({ ...f, page, page_size: 25 })}`);
  const policies = useApi<{ items: { policy_id: string }[] }>("/policies");

  return (
    <div>
      <PageHeader title="Violation Investigation" subtitle="Evidence-linked findings ordered by severity. Open a finding to review it.">
        <Field label="Review status">
          <select aria-label="Review status" className={inputCls} value={f.review_status} onChange={(e) => set("review_status", e.target.value)}>
            <option value="">Any</option><option value="open">Open</option><option value="confirmed">Confirmed</option>
            <option value="false_positive">False positive</option><option value="needs_investigation">Needs investigation</option>
          </select>
        </Field>
        <Field label="Outcome">
          <select aria-label="Outcome" className={inputCls} value={f.outcome} onChange={(e) => set("outcome", e.target.value)}>
            <option value="">Any</option><option value="VIOLATION">Violation</option><option value="REVIEW_REQUIRED">Review required</option>
            <option value="INSUFFICIENT_EVIDENCE">Insufficient evidence</option>
          </select>
        </Field>
        <Field label="Severity">
          <select aria-label="Severity" className={inputCls} value={f.severity} onChange={(e) => set("severity", e.target.value)}>
            <option value="">Any</option>{["critical", "high", "medium", "low"].map((s) => <option key={s}>{s}</option>)}
          </select>
        </Field>
        <Field label="Policy">
          <select aria-label="Policy" className={inputCls} value={f.policy_id} onChange={(e) => set("policy_id", e.target.value)}>
            <option value="">Any</option>{(policies.data?.items ?? []).map((p) => <option key={p.policy_id}>{p.policy_id}</option>)}
          </select>
        </Field>
      </PageHeader>
      <Card>
        {error && <ErrorState message={error} onRetry={reload} />}
        {loading && !data && <Loading />}
        {data && data.items.length === 0 && <Empty title="Nothing in this queue" hint="No findings match these filters." />}
        {data && data.items.length > 0 && (
          <div className="overflow-x-auto">
            <table className="w-full text-sm">
              <thead><tr className="text-left text-xs text-ink-400">
                <th className="pb-2 font-medium">Severity</th><th className="pb-2 font-medium">Policy</th><th className="pb-2 font-medium">Outcome</th>
                <th className="pb-2 font-medium">Explanation</th><th className="pb-2 font-medium">Call</th><th className="pb-2 font-medium">Conf.</th><th className="pb-2 font-medium">Review</th>
              </tr></thead>
              <tbody className={cx(loading && "opacity-60")}>
                {data.items.map((v) => (
                  <tr key={v.id} className="border-t border-ink-800 align-top hover:bg-ink-850/60">
                    <td className="py-2"><SeverityTag severity={v.severity} /></td>
                    <td className="py-2"><Link className="font-mono text-xs text-accent hover:underline" to={`/violations/${v.id}`}>{v.policy_id} v{v.policy_version}</Link></td>
                    <td className="py-2"><OutcomeBadge outcome={v.outcome} /></td>
                    <td className="max-w-md py-2 text-xs text-ink-200"><span className="line-clamp-2">{v.explanation}</span></td>
                    <td className="py-2 font-mono text-[11px] text-ink-300">{v.call_id}</td>
                    <td className="num py-2 text-xs">{v.confidence.toFixed(2)}</td>
                    <td className="py-2 text-xs text-ink-300">{v.review_status.replace("_", " ")}</td>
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

const DECISIONS = [
  { value: "confirmed", label: "Confirm violation", variant: "danger" as const },
  { value: "false_positive", label: "Reject (false positive)", variant: "ok" as const },
  { value: "needs_investigation", label: "Request investigation", variant: "warn" as const },
];

export function ViolationDetailPage() {
  const { id = "" } = useParams();
  const { data: v, error, loading, reload } = useApi<ViolationDetail>(`/violations/${id}`);
  const [notes, setNotes] = useState("");
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);

  async function decide(decision: string) {
    setBusy(true); setMsg(null);
    try {
      await post(`/violations/${id}/review`, { decision, notes: notes || null });
      setMsg({ ok: true, text: `Recorded: ${decision.replace("_", " ")}` });
      setNotes("");
      reload();
    } catch (e) {
      setMsg({ ok: false, text: (e as Error).message });
    } finally { setBusy(false); }
  }

  return (
    <div>
      <PageHeader title={v ? `${v.policy_id} v${v.policy_version}` : "Finding"} subtitle={v?.category.replace("_", " ")}>
        {v && <OutcomeBadge outcome={v.outcome} />}
        <Link to="/violations" className="text-sm text-ink-300 hover:text-ink-100">← Queue</Link>
      </PageHeader>
      {error && <ErrorState message={error} onRetry={reload} />}
      {loading && !v && <Loading />}
      {v && (
        <div className="grid gap-5 xl:grid-cols-[1.3fr_1fr]">
          <div className="space-y-5">
            <Card title="Explanation">
              <p className="text-sm leading-relaxed text-ink-100">{v.explanation}</p>
              <div className="mt-4 grid grid-cols-2 gap-3 text-xs md:grid-cols-4">
                <div><div className="text-ink-400">Severity</div><SeverityTag severity={v.severity} /></div>
                <div><div className="text-ink-400">Detector confidence</div><div className="num text-ink-100">{v.confidence.toFixed(2)}</div></div>
                <div><div className="text-ink-400">Detectors</div><div className="text-ink-100">{v.detectors.join(" + ")}</div></div>
                <div><div className="text-ink-400">Agent</div><div className="font-mono text-ink-100">{v.agent_id}</div></div>
              </div>
              {!v.active && <p className="mt-3 text-xs text-warn">This finding was superseded when later evidence arrived. It is retained for audit.</p>}
            </Card>
            <Card title="Evidence">
              <ul className="space-y-2">
                {v.evidence.map((e, i) => (
                  <li key={i} className="rounded-lg border border-crit/40 bg-crit/6 px-3 py-2 text-sm">
                    <div className="flex flex-wrap gap-x-3 text-[11px] text-ink-300">
                      {e.sequence !== null && e.sequence !== undefined && <span className="font-mono">seq #{e.sequence}</span>}
                      {e.timestamp && <span>{fmt.time(e.timestamp)}</span>}
                      {e.speaker && <span className="font-semibold uppercase">{e.speaker}</span>}
                      {e.event_type && <span className="font-mono">{e.event_type}</span>}
                      {e.event_id && <span className="font-mono text-ink-400">event {e.event_id.slice(0, 8)}…</span>}
                    </div>
                    {e.excerpt && <p className="mt-1 text-ink-100">“{e.excerpt}”</p>}
                    {e.note && <p className="mt-1 text-xs text-ink-300">{e.note}</p>}
                  </li>
                ))}
              </ul>
            </Card>
            <Card title="Conversation context" actions={v.call_id && <Link className="text-xs text-accent" to={`/calls/${encodeURIComponent(v.call_id)}`}>Full call →</Link>}>
              <ol className="space-y-1.5">
                {v.context.map((e) => (
                  <li key={e.event_id} data-testid={e.is_evidence ? "evidence-event" : undefined}
                    className={cx("rounded-md px-3 py-1.5 text-sm", e.is_evidence ? "bg-crit/10 ring-1 ring-crit/50" : "bg-ink-850/50")}>
                    <span className="mr-2 font-mono text-[11px] text-ink-400">#{e.sequence}</span>
                    <span className="mr-2 text-[11px] font-semibold text-ink-300 uppercase">{e.speaker ?? e.event_type}</span>
                    <span className="text-ink-100">{e.text ?? e.tool_name ?? ""}</span>
                  </li>
                ))}
              </ol>
            </Card>
          </div>
          <div className="space-y-5">
            <Card title="Reviewer decision">
              <p className="mb-3 text-xs text-ink-400">Current status: <span className="text-ink-200">{v.review_status.replace("_", " ")}</span>. Decisions are append-only and audited.</p>
              <Field label="Notes">
                <textarea aria-label="Review notes" className={cx(inputCls, "min-h-24")} value={notes} onChange={(e) => setNotes(e.target.value)} placeholder="Rationale for the decision" />
              </Field>
              <div className="mt-3 flex flex-wrap gap-2">
                {DECISIONS.map((d) => <Button key={d.value} variant={d.variant} disabled={busy} onClick={() => decide(d.value)}>{d.label}</Button>)}
              </div>
              {msg && <p role="status" className={cx("mt-3 text-xs", msg.ok ? "text-ok" : "text-crit")}>{msg.text}</p>}
            </Card>
            <Card title={`Review history (${v.reviews.length})`}>
              {v.reviews.length === 0 ? <Empty title="No reviews yet" /> : (
                <ol className="space-y-2">
                  {v.reviews.map((r) => (
                    <li key={r.id} className="border-l-2 border-ink-600 pl-3 text-xs">
                      <div className="text-ink-200">{r.decision.replace("_", " ")} · <span className="font-mono">{r.reviewer}</span></div>
                      <div className="text-ink-400">{fmt.time(r.created_at)}</div>
                      {r.notes && <div className="mt-0.5 text-ink-300">{r.notes}</div>}
                    </li>
                  ))}
                </ol>
              )}
            </Card>
            <Card title="Provenance">
              <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1.5 text-xs">
                <dt className="text-ink-400">Policy version</dt><dd className="font-mono">{v.policy_id}@v{v.policy_version}</dd>
                <dt className="text-ink-400">Config digest</dt><dd className="font-mono">{v.config_digest}</dd>
                <dt className="text-ink-400">Models</dt><dd className="font-mono break-all">{v.model_version}</dd>
                <dt className="text-ink-400">Detected</dt><dd>{fmt.time(v.created_at)}</dd>
              </dl>
            </Card>
          </div>
        </div>
      )}
    </div>
  );
}
