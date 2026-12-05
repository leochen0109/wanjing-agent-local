"use client";
import { useCallback, useEffect, useRef, useState } from "react";
import { currentLang } from "./i18n";

/** Same origin in production (FastAPI serves the static export). In `npm run dev`
 *  set NEXT_PUBLIC_API=http://127.0.0.1:8790 to talk to the backend. */
export const API = (process.env.NEXT_PUBLIC_API || "").replace(/\/$/, "");

export class ApiError extends Error {
  status: number;
  constructor(status: number, msg: string) { super(msg); this.status = status; }
}

export async function api<T = any>(path: string, opts: { method?: string; body?: any } = {}): Promise<T> {
  const r = await fetch(API + "/api" + path, {
    method: opts.method || (opts.body !== undefined ? "POST" : "GET"),
    headers: opts.body !== undefined ? { "Content-Type": "application/json" } : undefined,
    body: opts.body !== undefined ? JSON.stringify(opts.body) : undefined,
    cache: "no-store",
  });
  if (!r.ok) {
    let msg = r.statusText;
    try { const j = await r.json(); msg = typeof j.detail === "string" ? j.detail : JSON.stringify(j.detail ?? j); } catch {}
    throw new ApiError(r.status, msg);
  }
  return r.json();
}

export const fileUrl = (artifactId: string) => `${API}/api/artifacts/${artifactId}/file`;

/** Fetch on mount (and whenever `path` changes); optional polling interval in ms. */
export function useApi<T = any>(path: string | null, poll?: number | ((d: T | undefined) => number | false)) {
  const [data, setData] = useState<T>();
  const [error, setError] = useState<ApiError | Error>();
  const [loading, setLoading] = useState(!!path);
  const pathRef = useRef(path);
  pathRef.current = path;
  const dataRef = useRef<T | undefined>(data);
  dataRef.current = data;

  const reload = useCallback(async () => {
    const p = pathRef.current;
    if (!p) return;
    try {
      const d = await api<T>(p);
      if (pathRef.current === p) { setData(d); setError(undefined); }
    } catch (e: any) {
      if (pathRef.current === p) setError(e);
    } finally {
      if (pathRef.current === p) setLoading(false);
    }
  }, []);

  useEffect(() => {
    setLoading(!!path);
    setData(undefined);
    reload();
  }, [path, reload]);

  useEffect(() => {
    if (!path || !poll) return;
    let t: any;
    const tick = async () => {
      const ms = typeof poll === "function" ? poll(dataRef.current) : poll;
      if (ms === false) return;
      t = setTimeout(async () => { await reload(); tick(); }, ms);
    };
    tick();
    return () => clearTimeout(t);
  }, [path, poll, reload]);

  return { data, error, loading, reload, setData };
}

/** Read ?key= from the URL (static export: no dynamic routes). */
export function useQuery(): URLSearchParams & { ready?: boolean } {
  // start empty on both server and client so hydration matches, then read the real URL
  const [q, setQ] = useState<URLSearchParams & { ready?: boolean }>(() => new URLSearchParams(""));
  useEffect(() => {
    const on = () => { const n: URLSearchParams & { ready?: boolean } = new URLSearchParams(window.location.search); n.ready = true; setQ(n); };
    on();
    window.addEventListener("popstate", on);
    window.addEventListener("ldps:nav", on);
    return () => { window.removeEventListener("popstate", on); window.removeEventListener("ldps:nav", on); };
  }, []);
  return q;
}

export function setQuery(params: Record<string, string | null | undefined>, replace = false) {
  const u = new URL(window.location.href);
  for (const [k, v] of Object.entries(params)) {
    if (v === null || v === undefined || v === "") u.searchParams.delete(k);
    else u.searchParams.set(k, v);
  }
  if (replace) history.replaceState(null, "", u.toString());
  else history.pushState(null, "", u.toString());
  window.dispatchEvent(new Event("ldps:nav"));
}

// ------------------------------------------------------------------ formatting
export const pct = (v: number | null | undefined, d = 1) => (v === null || v === undefined || Number.isNaN(v) ? "–" : `${(v * 100).toFixed(d)}%`);
export const fx = (v: number | null | undefined, d = 2) => (v === null || v === undefined ? "–" : Number(v).toFixed(d));
export const usd = (v: number | null | undefined) => (v === null || v === undefined ? "–" : `$${Number(v).toFixed(v < 1 ? 3 : 2)}`);
export const secs = (v: number | null | undefined) => (v === null || v === undefined ? "–" : v >= 60 ? `${Math.floor(v / 60)}m ${Math.round(v % 60)}s` : `${Number(v).toFixed(1)}s`);
export function ago(ts?: number) {
  if (!ts) return "–";
  const zh = currentLang() === "zh";
  const d = Date.now() / 1000 - ts;
  if (d < 60) return zh ? "刚刚" : "just now";
  if (d < 3600) return zh ? `${Math.floor(d / 60)} 分钟前` : `${Math.floor(d / 60)} min ago`;
  if (d < 86400) return zh ? `${Math.floor(d / 3600)} 小时前` : `${Math.floor(d / 3600)} h ago`;
  return new Date(ts * 1000).toLocaleDateString(zh ? "zh-CN" : "en-US");
}
export const when = (ts?: number) => (ts ? new Date(ts * 1000).toLocaleString(currentLang() === "zh" ? "zh-CN" : "en-US") : "–");
export const short = (id?: string) => (id ? id.replace(/^[a-z]+_/, "").slice(-8) : "");

export const AGENT_COLOR: Record<string, string> = { V1: "var(--s1)", V2: "var(--s2)", V3: "var(--s3)", REAL: "var(--s7)" };
export const agentColor = (label: string) => AGENT_COLOR[label] || "var(--ink-3)";
