"use client";
import Link from "next/link";
import { usePathname } from "next/navigation";
import React, { useEffect, useState } from "react";
import { useApi } from "@/lib/api";
import { LangProvider, useLang, useT } from "@/lib/i18n";

const NAV: { group: string; items: [string, string, string][] }[] = [
  { group: "Evaluate", items: [["/", "Overview", "M3 3h4v4H3zM9 3h4v4H9zM3 9h4v4H3zM9 9h4v4H9z"], ["/playground/", "Live Playground", "M5 3l8 5-8 5z"]] },
  { group: "Build data", items: [
    ["/requirements/", "Requirements", "M4 2.5h6l2.5 2.5v8.5h-8.5zM6 7h4M6 9.5h4"],
    ["/tasks/", "Task Explorer", "M3 4h10M3 8h10M3 12h6"],
    ["/taxonomy/", "Taxonomy", "M8 2.5v3M8 5.5L4 9M8 5.5l4 3.5M4 9v4M12 9v4"],
    ["/rubrics/", "Rubric Editor", "M3 3.5h10v9H3zM5.5 6.5l1.2 1.2 2.3-2.4M5.5 10h5"],
  ] },
  { group: "Observe", items: [
    ["/executions/", "Executions", "M3 8h3l2-4 2 8 2-4h1"],
    ["/reviews/", "Video Review", "M2.5 4h8v8h-8zM10.5 7l3-2v6l-3-2"],
  ] },
  { group: "Benchmark", items: [
    ["/datasets/", "Datasets", "M3 4.5c0-1 2.2-1.8 5-1.8s5 .8 5 1.8v7c0 1-2.2 1.8-5 1.8s-5-.8-5-1.8zM3 4.5c0 1 2.2 1.8 5 1.8s5-.8 5-1.8M3 8c0 1 2.2 1.8 5 1.8S13 9 13 8"],
    ["/benchmarks/", "Benchmarks", "M3 13V8M6.5 13V4M10 13V7M13.5 13V2.5"],
    ["/failures/", "Failure Analysis", "M8 2.5l6 10.5H2zM8 6.5v3M8 11v.2"],
    ["/improvements/", "Improvements", "M3 11l3.5-3.5 2.5 2.5L13.5 5M10 5h3.5v3.5"],
  ] },
];

function NavIcon({ d }: { d: string }) {
  return <svg width="16" height="16" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.4" strokeLinejoin="round" strokeLinecap="round"><path d={d} /></svg>;
}

export function Shell({ children }: { children: React.ReactNode }) {
  return <LangProvider><ShellInner>{children}</ShellInner></LangProvider>;
}

function ShellInner({ children }: { children: React.ReactNode }) {
  const { lang, setLang } = useLang();
  const tr = useT();
  const path = usePathname() || "/";
  const [theme, setTheme] = useState<"light" | "dark">("light");
  const meta = useApi("/meta", 15000);
  const reviews = useApi<any[]>("/reviews", 10000);

  useEffect(() => {
    const t = (localStorage.getItem("ldps-theme") as any) || (matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light");
    setTheme(t);
  }, []);
  useEffect(() => {
    document.documentElement.dataset.theme = theme;
    try { localStorage.setItem("ldps-theme", theme); } catch {}
  }, [theme]);

  const active = (href: string) => (href === "/" ? path === "/" : path.startsWith(href.replace(/\/$/, "")));
  const m = meta.data;
  const agentOk = m?.video_agent?.ok;

  return (
    <div className="min-h-screen flex">
      <aside className="w-[232px] shrink-0 border-r hair sticky top-0 h-screen flex flex-col" style={{ background: "var(--panel)" }}>
        <div className="px-4 h-14 flex items-center gap-2.5 border-b hair">
          <div className="w-7 h-7 rounded-lg grid place-items-center text-white text-[13px] font-bold" style={{ background: "linear-gradient(135deg,var(--accent),var(--s7))" }}>E</div>
          <div className="leading-tight">
            <div className="text-[13.5px] font-semibold tracking-[-0.01em]">Agent Eval Studio</div>
            <div className="text-[11px] faint">LLM Data Processing Solution</div>
          </div>
        </div>
        <nav className="flex-1 overflow-y-auto scroll-thin px-2.5 py-3 space-y-4">
          {NAV.map((g) => (
            <div key={g.group}>
              <div className="px-2 mb-1 text-[11px] font-medium uppercase tracking-[.06em] faint">{tr(g.group)}</div>
              {g.items.map(([href, label, d]) => (
                <Link key={href} href={href} className="flex items-center gap-2.5 px-2 h-8 rounded-md text-[13px] transition-colors"
                  style={active(href) ? { background: "var(--accent-soft)", color: "var(--accent)", fontWeight: 600 } : { color: "var(--ink-2)" }}>
                  <NavIcon d={d} />
                  <span className="flex-1">{tr(label)}</span>
                  {label === "Video Review" && (reviews.data?.length ?? 0) > 0 && (
                    <span className="text-[11px] num px-1.5 rounded-full" style={{ background: "var(--warn-soft)", color: "var(--warn)" }}>{reviews.data!.length}</span>
                  )}
                </Link>
              ))}
            </div>
          ))}
        </nav>
        <div className="p-3 border-t hair space-y-2 text-[12px]">
          <div className="flex items-center gap-2" title={m?.video_agent?.url}>
            <span className="dot" style={{ background: agentOk ? "var(--good)" : "var(--ink-3)" }} />
            <span className="muted">{tr("Real agent (万镜)")}</span>
            <span className="ml-auto faint">{tr(agentOk ? "online" : "offline")}</span>
          </div>
          <div className="flex items-center gap-2">
            <span className="dot" style={{ background: m?.llm_available ? "var(--good)" : "var(--ink-3)" }} />
            <span className="muted">{tr("Qwen LLM / VLM judge")}</span>
            <span className="ml-auto faint">{m ? tr(m.llm_available ? "on" : m.offline ? "offline" : "no key") : "…"}</span>
          </div>
          <div className="flex items-center justify-between pt-1">
            <span className="faint mono text-[11px]">{m?.database ?? ""} · {m?.versions?.SCORING_VERSION ?? ""}</span>
            <span className="flex items-center gap-1">
              <button className="btn btn-sm btn-ghost" onClick={() => setLang(lang === "zh" ? "en" : "zh")} title={tr("Language")} aria-label={tr("Language")}>
                {lang === "zh" ? "EN" : "中文"}
              </button>
            <button className="btn btn-sm btn-ghost" onClick={() => setTheme(theme === "dark" ? "light" : "dark")} title={tr("Toggle theme")} aria-label={tr("Toggle theme")}>
              {theme === "dark" ? "☀" : "☾"}
            </button>
            </span>
          </div>
        </div>
      </aside>
      <main className="flex-1 min-w-0">
        <div className="max-w-[1440px] mx-auto px-7 py-6">{children}</div>
      </main>
    </div>
  );
}
