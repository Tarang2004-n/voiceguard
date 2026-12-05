import { useEffect, useState } from "react";
import { post, useApi } from "../api";
import { PageHeader } from "../components/Layout";
import { Button, Card, Empty, ErrorState, Field, Loading, SeverityTag, cx, fmt, inputCls } from "../components/ui";
import type { PolicyView } from "../types";

interface PolicyList { items: PolicyView[]; checks: string[]; disclaimer: string }

const TEMPLATE = {
  policy_id: "VG-NEW-001", name: "New illustrative policy", description: "Describe the rule.", category: "credential_request",
  severity: "high", check: "prohibited_credential_request", applies_to: { speakers: ["agent"], event_types: ["utterance"] },
  detectors: ["rules", "ml"], evidence_requirements: ["transcript"], params: { ml_label: "credential_violation" }, illustrative: true,
};

export default function PolicyStudio() {
  const { data, error, loading, reload } = useApi<PolicyList>("/policies");
  const [selected, setSelected] = useState<string | null>(null);
  const [draft, setDraft] = useState("");
  const [note, setNote] = useState("");
  const [result, setResult] = useState<{ ok: boolean; text: string; errors?: string[] } | null>(null);
  const [busy, setBusy] = useState(false);
  const policy = data?.items.find((p) => p.policy_id === selected) ?? null;

  useEffect(() => {
    if (data && !selected && data.items.length) setSelected(data.items[0].policy_id);
  }, [data, selected]);
  useEffect(() => {
    if (policy) setDraft(JSON.stringify(policy.versions[policy.versions.length - 1].definition, null, 2));
    setResult(null);
  }, [policy]);

  function parse(): Record<string, unknown> | null {
    try { return JSON.parse(draft); } catch (e) { setResult({ ok: false, text: `Invalid JSON: ${(e as Error).message}` }); return null; }
  }
  async function validate() {
    const d = parse(); if (!d) return;
    setBusy(true);
    try {
      const r = await post<{ valid: boolean; errors: string[] }>("/policies/validate", { definition: d });
      setResult(r.valid ? { ok: true, text: "Definition is valid." } : { ok: false, text: "Validation failed", errors: r.errors });
    } catch (e) { setResult({ ok: false, text: (e as Error).message }); } finally { setBusy(false); }
  }
  async function publish() {
    const d = parse(); if (!d) return;
    setBusy(true);
    try {
      const r = await post<{ policy_id: string; version: number }>("/policies", { definition: d, change_note: note || null });
      setResult({ ok: true, text: `Published ${r.policy_id} v${r.version}. Historical findings keep their original version.` });
      setNote(""); setSelected(r.policy_id); reload();
    } catch (e) { setResult({ ok: false, text: (e as Error).message }); } finally { setBusy(false); }
  }

  return (
    <div>
      <PageHeader title="Policy Studio" subtitle={data?.disclaimer ?? "Versioned, immutable policy definitions."}>
        <Button variant="ghost" onClick={() => { setSelected(null); setDraft(JSON.stringify(TEMPLATE, null, 2)); setResult(null); }}>New policy</Button>
      </PageHeader>
      {error && <ErrorState message={error} onRetry={reload} />}
      {loading && !data && <Loading />}
      {data && (
        <div className="grid gap-5 xl:grid-cols-[minmax(280px,1fr)_2fr]">
          <Card title={`Policies (${data.items.length})`}>
            {data.items.length === 0 ? <Empty title="No policies loaded" /> : (
              <ul className="space-y-1">
                {data.items.map((p) => {
                  const d = p.versions[p.versions.length - 1].definition as { severity: string; check: string };
                  return (
                    <li key={p.policy_id}>
                      <button onClick={() => setSelected(p.policy_id)} className={cx("w-full rounded-lg px-3 py-2 text-left transition",
                        selected === p.policy_id ? "bg-ink-800 ring-1 ring-ink-600" : "hover:bg-ink-850")}>
                        <div className="flex items-center justify-between"><span className="font-mono text-xs text-accent">{p.policy_id}</span><span className="text-[11px] text-ink-400">v{p.current_version}</span></div>
                        <div className="mt-0.5 text-sm text-ink-100">{p.name}</div>
                        <div className="mt-1 flex gap-3 text-[11px] text-ink-400"><SeverityTag severity={d.severity} /><span className="font-mono">{d.check}</span></div>
                      </button>
                    </li>
                  );
                })}
              </ul>
            )}
          </Card>
          <div className="space-y-5">
            {policy && (
              <Card title="Current definition">
                {(() => {
                  const d = policy.versions[policy.versions.length - 1].definition as Record<string, any>;
                  return (
                    <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1.5 text-sm">
                      <dt className="text-ink-400">Severity</dt><dd><SeverityTag severity={d.severity} /></dd>
                      <dt className="text-ink-400">Check</dt><dd className="font-mono text-xs">{d.check}</dd>
                      <dt className="text-ink-400">Detectors</dt><dd>{(d.detectors ?? []).join(", ")}</dd>
                      <dt className="text-ink-400">Applies to</dt><dd className="text-xs">{JSON.stringify(d.applies_to)}</dd>
                      <dt className="text-ink-400">Evidence required</dt><dd>{(d.evidence_requirements ?? []).join(", ")}</dd>
                      <dt className="text-ink-400">Conditions</dt><dd className="font-mono text-xs break-all">{JSON.stringify(d.params)}</dd>
                    </dl>
                  );
                })()}
              </Card>
            )}
            <Card title={policy ? `Publish new version of ${policy.policy_id}` : "Create policy"}>
              <p className="mb-2 text-xs text-ink-400">Versions are immutable: publishing creates v{policy ? policy.current_version + 1 : 1}. Calls evaluated earlier keep the version they were judged with. Available checks: {data.checks.join(", ")}.</p>
              <textarea aria-label="Policy definition JSON" spellCheck={false} className={cx(inputCls, "h-80 font-mono text-xs leading-relaxed")} value={draft} onChange={(e) => setDraft(e.target.value)} />
              <div className="mt-3 flex flex-wrap items-end gap-3">
                <div className="min-w-64 flex-1"><Field label="Change note"><input className={inputCls} value={note} onChange={(e) => setNote(e.target.value)} placeholder="Why is this changing?" /></Field></div>
                <Button variant="ghost" disabled={busy} onClick={validate}>Validate</Button>
                <Button disabled={busy} onClick={publish}>Publish version</Button>
              </div>
              {result && (
                <div role="status" className={cx("mt-3 rounded-lg px-3 py-2 text-xs", result.ok ? "bg-ok/10 text-ok" : "bg-crit/10 text-crit")}>
                  {result.text}
                  {result.errors && <ul className="mt-1 list-disc pl-4">{result.errors.map((e) => <li key={e}>{e}</li>)}</ul>}
                </div>
              )}
            </Card>
            {policy && (
              <Card title="Version history">
                <ol className="space-y-2">
                  {[...policy.versions].reverse().map((v) => (
                    <li key={v.version} className="flex flex-wrap items-center justify-between gap-2 border-b border-ink-800 pb-2 text-xs last:border-0">
                      <span className="font-mono text-ink-100">v{v.version}</span>
                      <span className="text-ink-300">{v.change_note ?? "—"}</span>
                      <span className="font-mono text-ink-400">{v.content_hash.slice(0, 12)}</span>
                      <span className="text-ink-400">{v.created_by} · {fmt.time(v.created_at)}</span>
                    </li>
                  ))}
                </ol>
              </Card>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
