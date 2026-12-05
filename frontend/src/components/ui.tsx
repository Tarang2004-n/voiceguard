import type { ReactNode } from "react";
import type { Outcome, Severity } from "../types";

export function cx(...c: (string | false | null | undefined)[]) {
  return c.filter(Boolean).join(" ");
}

export function Card({ title, actions, children, className }: {
  title?: ReactNode; actions?: ReactNode; children: ReactNode; className?: string;
}) {
  return (
    <section className={cx("rounded-xl border border-ink-700/80 bg-ink-900/80 shadow-[0_1px_0_rgba(255,255,255,0.03)_inset]", className)}>
      {(title || actions) && (
        <header className="flex items-center justify-between gap-3 border-b border-ink-700/70 px-4 py-3">
          <h2 className="text-[13px] font-semibold tracking-wide text-ink-200 uppercase">{title}</h2>
          <div className="flex items-center gap-2">{actions}</div>
        </header>
      )}
      <div className="p-4">{children}</div>
    </section>
  );
}

export function Stat({ label, value, hint, tone = "default" }: {
  label: string; value: ReactNode; hint?: ReactNode; tone?: "default" | "crit" | "warn" | "ok";
}) {
  const color = { default: "text-ink-100", crit: "text-crit", warn: "text-warn", ok: "text-ok" }[tone];
  return (
    <div className="rounded-xl border border-ink-700/80 bg-gradient-to-b from-ink-850 to-ink-900 px-4 py-3.5">
      <div className="text-[11px] font-medium tracking-wider text-ink-300 uppercase">{label}</div>
      <div className={cx("num mt-1.5 text-2xl font-semibold", color)}>{value}</div>
      {hint && <div className="mt-1 text-xs text-ink-400">{hint}</div>}
    </div>
  );
}

const OUTCOME_STYLE: Record<string, string> = {
  PASS: "bg-ok/12 text-ok ring-ok/30",
  VIOLATION: "bg-crit/12 text-crit ring-crit/30",
  REVIEW_REQUIRED: "bg-warn/12 text-warn ring-warn/30",
  INSUFFICIENT_EVIDENCE: "bg-info/12 text-info ring-info/30",
  PENDING: "bg-ink-700/50 text-ink-300 ring-ink-600",
};
const OUTCOME_LABEL: Record<string, string> = {
  PASS: "Pass", VIOLATION: "Violation", REVIEW_REQUIRED: "Review required",
  INSUFFICIENT_EVIDENCE: "Insufficient evidence", PENDING: "Pending",
};

export function OutcomeBadge({ outcome }: { outcome: Outcome | string }) {
  return (
    <span className={cx("inline-flex items-center rounded-md px-2 py-0.5 text-[11px] font-medium ring-1 ring-inset whitespace-nowrap",
      OUTCOME_STYLE[outcome] ?? OUTCOME_STYLE.PENDING)}>
      {OUTCOME_LABEL[outcome] ?? outcome}
    </span>
  );
}

const SEV: Record<string, string> = {
  critical: "text-crit", high: "text-[#f57f5b]", medium: "text-warn", low: "text-ink-300",
};
export function SeverityTag({ severity }: { severity: Severity | string }) {
  return (
    <span className={cx("inline-flex items-center gap-1.5 text-xs font-medium capitalize", SEV[severity])}>
      <span className="size-1.5 rounded-full bg-current" />
      {severity}
    </span>
  );
}

export function Button({ children, onClick, variant = "primary", disabled, type = "button", title }: {
  children: ReactNode; onClick?: () => void; variant?: "primary" | "ghost" | "danger" | "ok" | "warn";
  disabled?: boolean; type?: "button" | "submit"; title?: string;
}) {
  const v = {
    primary: "bg-accent text-white hover:bg-accent/90",
    ghost: "border border-ink-600 text-ink-200 hover:bg-ink-800",
    danger: "bg-crit/90 text-white hover:bg-crit",
    ok: "bg-ok/90 text-ink-950 hover:bg-ok",
    warn: "bg-warn/90 text-ink-950 hover:bg-warn",
  }[variant];
  return (
    <button type={type} title={title} onClick={onClick} disabled={disabled}
      className={cx("inline-flex items-center justify-center gap-2 rounded-lg px-3 py-1.5 text-sm font-medium transition disabled:cursor-not-allowed disabled:opacity-50", v)}>
      {children}
    </button>
  );
}

export const inputCls =
  "w-full rounded-lg border border-ink-600 bg-ink-850 px-3 py-1.5 text-sm text-ink-100 placeholder:text-ink-400 focus:border-accent focus:outline-none";

export function Field({ label, children }: { label: string; children: ReactNode }) {
  return (
    <label className="flex flex-col gap-1 text-xs text-ink-300">
      <span className="font-medium tracking-wide">{label}</span>
      {children}
    </label>
  );
}

export function Loading({ label = "Loading…" }: { label?: string }) {
  return (
    <div role="status" className="flex items-center gap-3 py-8 text-sm text-ink-300">
      <span className="size-4 animate-spin rounded-full border-2 border-ink-600 border-t-accent" />
      {label}
    </div>
  );
}

export function ErrorState({ message, onRetry }: { message: string; onRetry?: () => void }) {
  return (
    <div role="alert" className="flex items-center justify-between gap-3 rounded-lg border border-crit/30 bg-crit/8 px-4 py-3 text-sm text-crit">
      <span>{message}</span>
      {onRetry && <Button variant="ghost" onClick={onRetry}>Retry</Button>}
    </div>
  );
}

export function Empty({ title, hint }: { title: string; hint?: ReactNode }) {
  return (
    <div className="flex flex-col items-center justify-center gap-1 rounded-lg border border-dashed border-ink-700 py-10 text-center">
      <div className="text-sm font-medium text-ink-200">{title}</div>
      {hint && <div className="max-w-md text-xs text-ink-400">{hint}</div>}
    </div>
  );
}

export function Pager({ page, pageSize, total, onPage }: { page: number; pageSize: number; total: number; onPage: (p: number) => void }) {
  const pages = Math.max(1, Math.ceil(total / pageSize));
  return (
    <div className="flex items-center justify-between pt-3 text-xs text-ink-300">
      <span className="num">{total.toLocaleString()} total · page {page} of {pages}</span>
      <div className="flex gap-2">
        <Button variant="ghost" disabled={page <= 1} onClick={() => onPage(page - 1)}>Previous</Button>
        <Button variant="ghost" disabled={page >= pages} onClick={() => onPage(page + 1)}>Next</Button>
      </div>
    </div>
  );
}

export const fmt = {
  pct: (v: number | null | undefined) => (v === null || v === undefined ? "—" : `${(v * 100).toFixed(1)}%`),
  num: (v: number | null | undefined, d = 0) => (v === null || v === undefined ? "—" : v.toLocaleString(undefined, { maximumFractionDigits: d })),
  ms: (v: number | null | undefined) => (v === null || v === undefined ? "—" : `${v < 10 ? v.toFixed(2) : v.toFixed(0)} ms`),
  time: (v: string | null | undefined) => (v ? new Date(v).toLocaleString() : "—"),
};
