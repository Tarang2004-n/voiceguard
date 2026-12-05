import { useState } from "react";
import { NavLink, Outlet } from "react-router-dom";
import { getApiKey, setApiKey, useApi } from "../api";
import { cx, inputCls } from "./ui";

const NAV = [
  { to: "/", label: "Command Center", icon: "◎" },
  { to: "/calls", label: "Call Monitor", icon: "☰" },
  { to: "/violations", label: "Investigations", icon: "⚑" },
  { to: "/policies", label: "Policy Studio", icon: "§" },
  { to: "/benchmarks", label: "Benchmark Lab", icon: "∿" },
];

function SessionBox() {
  const [key, setKey] = useState(getApiKey());
  const [saved, setSaved] = useState(false);
  const health = useApi<{ status: string; version: string }>("/health");
  return (
    <div className="space-y-2 border-t border-ink-700/70 p-4">
      <div className="flex items-center gap-2 text-xs text-ink-300">
        <span className={cx("size-2 rounded-full", health.data ? "bg-ok" : health.error ? "bg-crit" : "bg-ink-500")} />
        {health.data ? `API online · v${health.data.version}` : health.error ? "API unreachable" : "Checking API…"}
      </div>
      <form className="flex gap-2" onSubmit={(e) => { e.preventDefault(); setApiKey(key.trim()); setSaved(true); setTimeout(() => setSaved(false), 1500); }}>
        <input aria-label="API key" type="password" className={inputCls} value={key} placeholder="X-API-Key"
          onChange={(e) => setKey(e.target.value)} />
        <button className="rounded-lg border border-ink-600 px-2 text-xs text-ink-200 hover:bg-ink-800" type="submit">
          {saved ? "Saved" : "Use"}
        </button>
      </form>
      <p className="text-[11px] leading-snug text-ink-400">Tenant and role come from the key; the server enforces both.</p>
    </div>
  );
}

export default function Layout() {
  return (
    <div className="flex min-h-full">
      <aside className="sticky top-0 hidden h-screen w-60 shrink-0 flex-col border-r border-ink-700/70 bg-ink-900/70 md:flex">
        <div className="px-5 pt-5 pb-6">
          <div className="flex items-center gap-2.5">
            <div className="grid size-8 place-items-center rounded-lg bg-gradient-to-br from-accent to-[#4058c8] text-sm font-bold text-white">VG</div>
            <div>
              <div className="text-sm font-semibold tracking-tight">VoiceGuard</div>
              <div className="text-[11px] text-ink-400">Voice agent safety audit</div>
            </div>
          </div>
        </div>
        <nav className="flex-1 space-y-0.5 px-3">
          {NAV.map((n) => (
            <NavLink key={n.to} to={n.to} end={n.to === "/"}
              className={({ isActive }) => cx("flex items-center gap-3 rounded-lg px-3 py-2 text-sm transition",
                isActive ? "bg-ink-800 text-ink-100 shadow-[inset_2px_0_0_var(--color-accent)]" : "text-ink-300 hover:bg-ink-850 hover:text-ink-100")}>
              <span className="w-4 text-center text-ink-400">{n.icon}</span>{n.label}
            </NavLink>
          ))}
        </nav>
        <SessionBox />
      </aside>
      <div className="flex min-w-0 flex-1 flex-col">
        <nav className="flex gap-1 overflow-x-auto border-b border-ink-700/70 bg-ink-900 px-3 py-2 md:hidden">
          {NAV.map((n) => (
            <NavLink key={n.to} to={n.to} end={n.to === "/"}
              className={({ isActive }) => cx("whitespace-nowrap rounded-md px-3 py-1.5 text-xs", isActive ? "bg-ink-800 text-ink-100" : "text-ink-300")}>
              {n.label}
            </NavLink>
          ))}
        </nav>
        <main className="mx-auto w-full max-w-[1400px] flex-1 px-4 py-6 md:px-8">
          <Outlet />
        </main>
        <footer className="px-8 pb-6 text-[11px] text-ink-400">
          Demonstration build. Policies are illustrative examples, not Yubi internal policies. All data shown is synthetic unless you ingest your own.
        </footer>
      </div>
    </div>
  );
}

export function PageHeader({ title, subtitle, children }: { title: string; subtitle?: string; children?: React.ReactNode }) {
  return (
    <div className="mb-6 flex flex-wrap items-end justify-between gap-4">
      <div>
        <h1 className="text-xl font-semibold tracking-tight">{title}</h1>
        {subtitle && <p className="mt-1 max-w-3xl text-sm text-ink-300">{subtitle}</p>}
      </div>
      <div className="flex flex-wrap items-end gap-3">{children}</div>
    </div>
  );
}
