// Thin typed client. Every metric shown in the UI comes from these calls — nothing is hardcoded.
import { useCallback, useEffect, useRef, useState } from "react";

export const KEY_STORAGE = "voiceguard.apiKey";
const DEFAULT_KEY = (import.meta.env.VITE_DEFAULT_API_KEY as string | undefined) ?? "";

export function getApiKey(): string {
  return localStorage.getItem(KEY_STORAGE) ?? DEFAULT_KEY;
}
export function setApiKey(k: string) {
  localStorage.setItem(KEY_STORAGE, k);
  window.dispatchEvent(new Event("voiceguard:key"));
}

export class ApiError extends Error {
  constructor(public status: number, message: string) {
    super(message);
  }
}

function detail(body: unknown): string {
  if (body && typeof body === "object" && "detail" in body) {
    const d = (body as { detail: unknown }).detail;
    if (typeof d === "string") return d;
    if (Array.isArray(d)) return d.map((e) => `${(e.loc ?? []).join(".")}: ${e.msg}`).join("; ");
    if (d && typeof d === "object" && "errors" in d) return ((d as { errors: string[] }).errors ?? []).join("; ");
  }
  return "Request failed";
}

export async function api<T>(path: string, init: RequestInit = {}): Promise<T> {
  const res = await fetch(`/api/v1${path}`, {
    ...init,
    headers: { "Content-Type": "application/json", "X-API-Key": getApiKey(), ...(init.headers ?? {}) },
  });
  const text = await res.text();
  const body = text ? (() => { try { return JSON.parse(text); } catch { return text; } })() : null;
  if (!res.ok) throw new ApiError(res.status, `${res.status}: ${detail(body)}`);
  return body as T;
}

export const post = <T,>(path: string, data: unknown) => api<T>(path, { method: "POST", body: JSON.stringify(data) });

export function qs(params: Record<string, string | number | undefined | null | boolean>): string {
  const p = new URLSearchParams();
  Object.entries(params).forEach(([k, v]) => {
    if (v !== undefined && v !== null && v !== "") p.set(k, String(v));
  });
  const s = p.toString();
  return s ? `?${s}` : "";
}

export function useApi<T>(path: string | null) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState<boolean>(!!path);
  const [tick, setTick] = useState(0);
  const seq = useRef(0);
  const reload = useCallback(() => setTick((t) => t + 1), []);

  useEffect(() => {
    const onKey = () => reload();
    window.addEventListener("voiceguard:key", onKey);
    return () => window.removeEventListener("voiceguard:key", onKey);
  }, [reload]);

  useEffect(() => {
    if (!path) return;
    const my = ++seq.current;
    setLoading(true);
    setError(null);
    api<T>(path)
      .then((d) => my === seq.current && setData(d))
      .catch((e: Error) => my === seq.current && setError(e.message))
      .finally(() => my === seq.current && setLoading(false));
  }, [path, tick]);

  return { data, error, loading, reload };
}

export async function download(path: string, filename: string) {
  const res = await fetch(`/api/v1${path}`, { headers: { "X-API-Key": getApiKey() } });
  if (!res.ok) throw new ApiError(res.status, `${res.status}: export failed`);
  const url = URL.createObjectURL(await res.blob());
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  a.click();
  URL.revokeObjectURL(url);
}
