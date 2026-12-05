"use client";
import Link from "next/link";
import { useRouter } from "next/navigation";
import React, { useMemo, useState } from "react";
import { Chart, agentHex, base, heatInk } from "@/components/Chart";
import { Agent, Card, Empty, ErrorBox, Icon, Kpi, Loading, Origin, PageHead, Score, Status, Tabs, Toast, useJudgeLabel, Verdict } from "@/components/ui";
import { agentFamily, api, ago, fx, pct, secs, setQuery, short, usd, useApi, useQuery } from "@/lib/api";
import { maskText, useT } from "@/lib/i18n";

export default function Benchmarks() {
  const q = useQuery();
  const id = q.get("id");
  const runs = useApi<any[]>("/benchmarks", (d) => (d?.some((r) => r.status === "running" || r.status === "pending") ? 1500 : 10000));
  if (runs.error) return <ErrorBox error={runs.error} />;
  if (!runs.data || !q.ready) return <Loading />;
  return id ? <RunDetail id={id} /> : <Compare runs={runs.data} ids={q.get("ids")} />;
}

function pickDefault(runs: any[]): string[] {
  const done = runs.filter((r) => r.status === "done");
  if (!done.length) return [];
  const dv = done[0].dataset_version_id; // newest first
  const latest: Record<string, any> = {};
  for (const r of done.filter((r) => r.dataset_version_id === dv)) if (!latest[r.label]) latest[r.label] = r;
  const order = ["V1", "V2", "V3", "REAL"];
  return Object.values(latest).sort((a: any, b: any) => order.indexOf(agentFamily(a.label)) - order.indexOf(agentFamily(b.label))).map((r: any) => r.id);
}

function Compare({ runs, ids }: { runs: any[]; ids: string | null }) {
  const tr = useT();
  const router = useRouter();
  const sel = ids ? ids.split(",") : pickDefault(runs);
  const cmp = useApi<any>(sel.length ? `/benchmarks/compare?ids=${sel.join(",")}` : null);
  const [only, setOnly] = useState<"all" | "diff" | "regress">("diff");
  const [filters, setFilters] = useState<{ category: string; difficulty: string; origin: string }>({ category: "", difficulty: "", origin: "" });
  const judge = useJudgeLabel();
  const toggle = (rid: string) => {
    const n = sel.includes(rid) ? sel.filter((x) => x !== rid) : [...sel, rid];
    setQuery({ ids: n.join(",") || null }, true);
  };
  const c = cmp.data;
  const labels: string[] = c?.labels || [];
  const R = c?.runs || [];
  const cats: string[] = useMemo(() => [...new Set<string>(R.flatMap((r: any) => Object.keys(r.metrics?.category_success || {})))].sort(), [R]);
  // taxonomy matches either level: a category or one of its subcategories
  const pool: any[] = useMemo(() => (c?.tasks || []).filter((t: any) =>
    (!filters.category || t.parent_category === filters.category || t.subcategory === filters.category) &&
    (!filters.difficulty || t.difficulty === filters.difficulty) && (!filters.origin || t.origin === filters.origin)), [c, filters]);
  const filtered = !!(filters.category || filters.difficulty || filters.origin);
  const rows = useMemo(() => {
    return pool.filter((t: any) => {
      const v = labels.map((l) => t.scores[l]?.success);
      if (only === "diff") return new Set(v.filter((x) => x !== undefined)).size > 1;
      if (only === "regress") return v.some((x, i) => i > 0 && v[i - 1] === true && x === false);
      return true;
    });
  }, [pool, only, labels]);
  const uniq = (key: string) => [...new Set<string>((c?.tasks || []).map((t: any) => t[key]).filter(Boolean))].sort();

  return (
    <div className="fade-in">
      <PageHead title={tr("Benchmark Comparison")} sub={tr("Agent versions on the same frozen dataset, rubric, judges and scoring version. Differences are attributable to the agent.")} right={<Link className="btn" href="/datasets/">{tr("Run a new benchmark")}</Link>} />

      <Card title={tr("Runs")} sub={tr("Tick runs to compare (default: latest run of each version on the newest dataset version)")} pad={false}>
        <div className="max-h-[220px] overflow-auto scroll-thin mt-2">
          <table className="tbl">
            <thead><tr><th></th><th>{tr("Run")}</th><th>{tr("Agent")}</th><th>{tr("Dataset")}</th><th>{tr("Status")}</th><th>{tr("Success")}</th><th>{tr("Quality")}</th><th>{tr("Regression")}</th><th>{tr("Versions")}</th><th>{tr("When")}</th></tr></thead>
            <tbody>
              {runs.map((r) => (
                <tr key={r.id} className="click" onClick={() => router.push(`/benchmarks/?id=${r.id}`)}>
                  <td onClick={(e) => e.stopPropagation()}><input type="checkbox" disabled={r.status !== "done"} checked={sel.includes(r.id)} onChange={() => toggle(r.id)} /></td>
                  <td className="font-medium">{r.name}</td>
                  <td><Agent label={r.label} keyName={r.agent_key} /></td>
                  <td className="mono text-[11.5px] faint">{r.dataset_version_id.slice(-6)}</td>
                  <td>{r.status === "running" ? <Progress p={r.progress} /> : <Status s={r.status} />}</td>
                  <td className="num">{pct(r.metrics?.success_rate)}</td>
                  <td className="num">{fx(r.metrics?.avg_quality)}</td>
                  <td className="num" style={{ color: r.metrics?.regression_rate ? "var(--bad)" : undefined }}>{r.metrics?.regression_rate === undefined ? "–" : pct(r.metrics.regression_rate)}</td>
                  <td className="mono text-[11px] faint">{r.rubric_version} · {judge(r.judge_version)} · {r.scoring_version}</td>
                  <td className="faint text-[12px]">{ago(r.created_at)}</td>
                </tr>
              ))}
            </tbody>
          </table>
          {!runs.length && <Empty>{tr("No benchmark runs yet. Seed data or run one from the Dataset Manager.")}</Empty>}
        </div>
      </Card>

      {!sel.length ? null : !c ? <Loading /> : (
        <>
          {c.warnings?.length > 0 && (
            <div className="card p-3 mt-3 text-[12.5px]" data-testid="compare-warnings" style={{ background: "var(--warn-soft)", color: "var(--warn)" }}>
              {c.warnings.map((w: any) => (
                <div key={w.type}><Icon k="warn" size={12} /> {tr(w.message)} <span className="mono">{w.values.map((v: string) => (w.type === "judge_version" ? judge(v) : short(v))).join(" | ")}</span></div>
              ))}
            </div>
          )}
          <div className="grid gap-3 mt-3" style={{ gridTemplateColumns: `repeat(${Math.max(1, R.length)}, minmax(0, 1fr))` }}>
            {R.map((r: any) => (
              <div key={r.id} className="card p-4">
                <div className="flex items-center gap-2"><Agent label={r.label} /><span className="faint text-[12px] truncate">{r.name}</span><Link href={`/benchmarks/?id=${r.id}`} className="ml-auto faint text-[12px] hover:underline">{tr("details →")}</Link></div>
                <div className="grid grid-cols-3 gap-2 mt-3">
                  <Metric l={tr("Success")} v={pct(r.metrics.success_rate, 1)} />
                  <Metric l={tr("Quality")} v={fx(r.metrics.avg_quality)} />
                  <Metric l={tr("Hard pass")} v={pct(r.metrics.hard_pass_rate, 0)} />
                  <Metric l={tr("Latency")} v={secs(r.metrics.avg_latency_s)} />
                  <Metric l={tr("Cost / task")} v={usd(r.metrics.cost_per_task_usd)} />
                  <Metric l={tr("Regression")} v={r.metrics.regression_rate === undefined ? "–" : pct(r.metrics.regression_rate)} bad={!!r.metrics.regression_rate} />
                </div>
              </div>
            ))}
          </div>

          <div className="grid grid-cols-1 xl:grid-cols-2 gap-3 mt-3">
            <Card title={tr("Version metrics")} sub={tr("Higher is better · same dataset, rubric, judges")}>
              <Chart height={260} option={(t) => {
                const b = base(t);
                const ms: [string, string][] = [["success_rate", "Success rate"], ["hard_pass_rate", "Hard-constraint pass"], ["avg_quality", "Avg quality"]];
                return {
                  ...b, legend: { ...b.legend, data: labels },
                  tooltip: { ...b.tooltip, trigger: "axis", axisPointer: { type: "shadow" }, valueFormatter: (v: number) => pct(v) },
                  xAxis: { type: "category", data: ms.map((m) => tr(m[1])), ...b.axis },
                  yAxis: { type: "value", min: 0, max: 1, ...b.axis, axisLabel: { ...b.axis.axisLabel, formatter: (v: number) => `${v * 100}%` } },
                  series: R.map((r: any) => ({ name: r.label, type: "bar", barGap: "8%", barMaxWidth: 26, itemStyle: { color: agentHex(t, r.label), borderRadius: [4, 4, 0, 0], borderColor: t.panel, borderWidth: 1 },
                    data: ms.map((m) => r.metrics[m[0]]), label: { show: R.length <= 3, position: "top", fontSize: 10.5, color: t["ink-2"], formatter: (p: any) => pct(p.value, 0) } })),
                };
              }} />
            </Card>
            <Card title={tr("Version trend")} sub={tr("Success rate across releases (all runs on this dataset version)")}>
              <Chart height={260} onClick={(p) => p.data?.id && router.push(`/benchmarks/?id=${p.data.id}`)} option={(t) => {
                const b = base(t);
                const dv = R[0]?.dataset_version_id;
                const hist = runs.filter((r) => r.status === "done" && r.dataset_version_id === dv).slice().reverse();
                return {
                  ...b, tooltip: { ...b.tooltip, trigger: "axis", valueFormatter: (v: number) => pct(v) }, legend: { ...b.legend, data: [tr("Success rate"), tr("Regression rate")] },
                  xAxis: { type: "category", data: hist.map((r) => `${r.label}\n${new Date(r.created_at * 1000).toLocaleDateString()}`), ...b.axis },
                  yAxis: { type: "value", min: 0, max: 1, ...b.axis, axisLabel: { ...b.axis.axisLabel, formatter: (v: number) => `${v * 100}%` } },
                  series: [
                    { name: tr("Success rate"), type: "line", data: hist.map((r) => ({ value: r.metrics.success_rate, id: r.id })), lineStyle: { width: 2, color: t.s1 }, itemStyle: { color: t.s1 }, symbolSize: 9 },
                    { name: tr("Regression rate"), type: "line", data: hist.map((r) => ({ value: r.metrics.regression_rate ?? null, id: r.id })), lineStyle: { width: 2, color: t.bad, type: "dashed" }, itemStyle: { color: t.bad }, symbolSize: 8 },
                  ],
                };
              }} />
            </Card>
            <Card title={tr("Category × version")} sub={tr("Success rate per task category · click a cell for its executions")}>
              <Chart height={Math.max(220, cats.length * 34 + 60)} onClick={(p) => router.push(`/failures/?agent=${labels[p.value[0]]}`)} option={(t) => {
                const b = base(t);
                const data: any[] = [];
                R.forEach((r: any, i: number) => cats.forEach((cname, j) => {
                  const v = r.metrics.category_success?.[cname];
                  if (v !== undefined) data.push({ value: [i, j, v, r.metrics.category_counts?.[cname]], label: { color: heatInk(t, v) } });
                }));
                return {
                  ...b, grid: { ...b.grid, top: 8, bottom: 40 },
                  tooltip: { ...b.tooltip, formatter: (p: any) => tr("{l} · {c}<br/><b>{p}</b> success ({n} tasks)", { l: labels[p.value[0]], c: tr(cats[p.value[1]]), p: pct(p.value[2], 0), n: p.value[3] }) },
                  xAxis: { type: "category", data: labels, ...b.axis, splitArea: { show: false } },
                  yAxis: { type: "category", data: cats.map((c) => tr(c)), ...b.axis },
                  visualMap: { min: 0, max: 1, dimension: 2, orient: "horizontal", left: "center", bottom: 0, itemWidth: 10, itemHeight: 120, text: ["100%", "0%"], textStyle: { color: t["ink-2"], fontSize: 11 },
                    inRange: { color: [t["seq-0"], t["seq-1"], t["seq-2"], t["seq-3"], t["seq-4"]] } },
                  series: [{ type: "heatmap", data, itemStyle: { borderColor: t.panel, borderWidth: 2, borderRadius: 4 },
                    label: { show: true, formatter: (p: any) => pct(p.value[2], 0), fontSize: 11 } }],
                };
              }} />
            </Card>
            <Card title={tr("Quality vs cost")} sub={tr("One point per version · bubble size = average latency")}>
              <Chart height={Math.max(220, cats.length * 34 + 60)} onClick={(p) => p.data?.[3] && router.push(`/benchmarks/?id=${p.data[3]}`)} option={(t) => {
                const b = base(t);
                return {
                  ...b, grid: { ...b.grid, top: 30, right: 30 }, legend: { ...b.legend, data: labels },
                  tooltip: { ...b.tooltip, trigger: "item", formatter: (p: any) => tr("{s}<br/>quality {q} · cost {c} / task<br/>latency {l} · success {r}", { s: p.seriesName, q: fx(p.data[1]), c: usd(p.data[0]), l: secs(p.data[2]), r: pct(p.data[4]) }) },
                  xAxis: { type: "value", name: tr("cost per task (USD)"), nameLocation: "middle", nameGap: 26, ...b.axis, scale: true },
                  yAxis: { type: "value", name: tr("avg quality"), min: 0, max: 1, ...b.axis },
                  series: R.map((r: any, i: number) => ({
                    name: r.label, type: "scatter",
                    itemStyle: { color: agentHex(t, r.label), opacity: 0.7, borderColor: t.panel, borderWidth: 2 },
                    symbolSize: (d: any) => 14 + Math.min(30, (d[2] || 0) / 2),
                    label: { show: true, position: (["right", "left", "top", "bottom"] as const)[i % 4], formatter: r.label, color: t.ink, fontSize: 11 },
                    data: [[r.metrics.cost_per_task_usd, r.metrics.avg_quality, r.metrics.avg_latency_s, r.id, r.metrics.success_rate]],
                  })),
                };
              }} />
            </Card>
          </div>

          <Card className="mt-3" pad={false} title={tr("Per-task score differences")} sub={tr("Regressions are tasks that passed on the previous version and fail on the next")}
            right={<Tabs value={only} onChange={setOnly} items={[["diff", "Changed"], ["regress", "Regressions"], ["all", "All"]]} />}>
            <div className="flex flex-wrap items-center gap-2 px-4 pt-3" data-testid="compare-filters">
              <select className="select w-auto" aria-label={tr("Category")} value={filters.category} onChange={(e) => setFilters({ ...filters, category: e.target.value })}>
                <option value="">{tr("All categories")}</option>
                {uniq("parent_category").map((x) => <option key={"p" + x} value={x}>{tr(x)}</option>)}
                {uniq("subcategory").map((x) => <option key={x} value={x}>{"　" + tr(x)}</option>)}
              </select>
              <select className="select w-auto" aria-label={tr("Difficulty")} value={filters.difficulty} onChange={(e) => setFilters({ ...filters, difficulty: e.target.value })}>
                <option value="">{tr("Any difficulty")}</option>{uniq("difficulty").map((x) => <option key={x} value={x}>{tr(x)}</option>)}
              </select>
              <select className="select w-auto" aria-label={tr("Source")} value={filters.origin} onChange={(e) => setFilters({ ...filters, origin: e.target.value })}>
                <option value="">{tr("Any source")}</option>{uniq("origin").map((x) => <option key={x} value={x}>{tr(x)}</option>)}
              </select>
              <span className="text-[12px] faint">{tr("{n} tasks", { n: pool.length })}</span>
              {filtered && labels.map((l) => {
                const scored = pool.map((t: any) => t.scores[l]).filter(Boolean);
                return scored.length > 0 && (
                  <span key={l} className="tag">{l}: {tr("success {s} · quality {q} (on {n})", { s: pct(scored.filter((x: any) => x.success).length / scored.length, 0), q: fx(scored.reduce((a: number, x: any) => a + x.score, 0) / scored.length), n: scored.length })}</span>
                );
              })}
            </div>
            <div className="overflow-auto scroll-thin max-h-[520px] mt-2">
              <table className="tbl">
                <thead><tr><th>{tr("Task")}</th><th>{tr("Category")}</th><th>{tr("Split")}</th>{labels.map((l) => <th key={l}><Agent label={l} /></th>)}</tr></thead>
                <tbody>
                  {rows.map((t: any) => (
                    <tr key={t.task_id}>
                      <td className="max-w-[360px] truncate" title={t.title}>{maskText(t.title)}</td>
                      <td className="text-[12.5px] muted">{tr(t.subcategory)}</td>
                      <td><span className="tag">{tr(t.split)}</span></td>
                      {labels.map((l, i) => {
                        const s = t.scores[l];
                        const prev = i > 0 ? t.scores[labels[i - 1]] : null;
                        const reg = prev && prev.success && s && !s.success;
                        return (
                          <td key={l} style={reg ? { background: "var(--bad-soft)" } : undefined}>
                            {s ? (
                              <Link href={`/executions/?id=${s.execution_id}`} className="flex items-center gap-2">
                                <Verdict success={s.success} small /><span className="num text-[12.5px]">{fx(s.score)}</span>
                                {reg && <span className="text-[11px] font-semibold" style={{ color: "var(--bad)" }}>{tr("regressed")}</span>}
                                {!s.success && !reg && <span className="faint text-[11px] truncate max-w-[120px]">{tr(s.failure_category || "")}</span>}
                              </Link>
                            ) : <span className="faint">–</span>}
                          </td>
                        );
                      })}
                    </tr>
                  ))}
                </tbody>
              </table>
              {!rows.length && <Empty>{tr("No tasks in this view.")}</Empty>}
            </div>
          </Card>
        </>
      )}
    </div>
  );
}

function Metric({ l, v, bad }: { l: string; v: React.ReactNode; bad?: boolean }) {
  const tr = useT();
  return <div><div className="text-[11px] faint">{l}</div><div className="text-[16px] font-semibold num" style={{ color: bad ? "var(--bad)" : undefined }}>{v}</div></div>;
}

function Progress({ p }: { p: any }) {
  const tr = useT();
  const f = p?.total ? p.done / p.total : 0;
  return (
    <span className="inline-flex items-center gap-2 text-[12px]">
      <Icon k="run" className="spin" size={12} />
      <span className="w-20 h-1.5 rounded-full" style={{ background: "var(--line)" }}><span className="block h-full rounded-full" style={{ width: `${f * 100}%`, background: "var(--accent)" }} /></span>
      <span className="num faint">{p?.done ?? 0}/{p?.total ?? "?"}</span>
    </span>
  );
}

function RunDetail({ id }: { id: string }) {
  const tr = useT();
  const router = useRouter();
  const { data: r, error } = useApi<any>(`/benchmarks/${id}`, (d) => (d && (d.status === "running" || d.status === "pending") ? 1500 : false));
  const [toast, setToast] = useState<string>();
  const [busy, setBusy] = useState(false);
  const [added, setAdded] = useState<any>();
  const [err, setErr] = useState<Error>();
  const judge = useJudgeLabel();
  if (error) return <ErrorBox error={error} />;
  if (!r) return <Loading />;
  const m = r.metrics || {};
  async function suggest() {
    setBusy(true);
    try {
      const recs = await api<any[]>("/improvements/suggest", { body: { benchmark_run_id: id } });
      setToast(tr("{n} improvement proposal(s) created.", { n: recs.length }));
      router.push("/improvements/");
    } catch (e: any) { setToast(e.message); } finally { setBusy(false); }
  }
  const fails = Object.entries<number>(m.failure_categories || {});
  const live = r.status === "running" || r.status === "pending";
  const failed = r.results.filter((x: any) => !x.success).length;
  async function cancel() {
    setErr(undefined);
    try {
      const res = await api(`/benchmarks/${id}/cancel`, { body: {} });
      setToast(tr(res.status === "cancelled" ? "Cancelled." : "Cancel requested: the run stops at its next step."));
    } catch (e: any) { setErr(e); }
  }
  async function regressions() {
    setErr(undefined);
    try { setAdded(await api(`/benchmarks/${id}/regressions`, { body: {} })); } catch (e: any) { setErr(e); }
  }
  return (
    <div className="fade-in">
      <div className="text-[12.5px] mb-1"><Link href="/benchmarks/" className="muted hover:underline">{tr("Benchmarks")}</Link><span className="faint"> / {r.id}</span></div>
      <PageHead title={r.name} sub={<span className="flex flex-wrap items-center gap-2"><Agent label={r.agent.label} /><span className="mono faint text-[12px]">{r.agent.key}</span>
        <Status s={r.status} /><span className="tag mono">{tr("dataset v{v} ({s})", { v: r.dataset_version.version, s: tr(r.dataset_version.status) })}</span>
        <span className="tag mono">{r.rubric_version}</span><span className="tag mono">{judge(r.judge_version)}</span><span className="tag mono">{r.scoring_version}</span><span className="tag">{tr("splits: {s}", { s: r.splits.map((x: string) => tr(x)).join(", ") })}</span></span>}
        right={<>
          {r.baseline_run_id && <Link className="btn" href={`/benchmarks/?ids=${r.baseline_run_id},${r.id}`}>{tr("Compare with baseline")}</Link>}
          {live && <button className="btn" onClick={cancel} style={{ color: "var(--bad)" }}>{tr("Cancel benchmark")}</button>}
          {!live && failed > 0 && <button className="btn" onClick={regressions} disabled={!!added}>{tr("Add {n} failed task(s) as regression samples", { n: failed })}</button>}
          <button className="btn btn-primary" disabled={busy || r.status !== "done"} onClick={suggest}>{tr("Suggest improvements")}</button>
        </>} />
      {live && <div className="card p-4 mb-3 flex items-center gap-3"><Progress p={r.progress} /><span className="faint text-[13px]">{tr("Executing and scoring every sample…")}</span></div>}
      {!live && r.status !== "done" && (
        <div className="card p-3 mb-3 text-[13px]" style={{ background: "var(--warn-soft)", color: "var(--warn)" }}>
          {tr("This benchmark did not finish ({s}). The numbers below cover only the samples that completed.", { s: tr(r.status) })}
          {m.error && <div className="mt-1">{m.error}</div>}
          {m.skipped_tasks?.length > 0 && <div className="mt-1">{tr("{n} sample(s) not run.", { n: m.skipped_tasks.length })}</div>}
        </div>
      )}
      <ErrorBox error={err} />
      {added && (
        <div className="card p-3 mb-3 text-[13px]" data-testid="regressions-added">
          {tr("{n} regression sample(s) added in a new draft version v{v}.", { n: added.added_as_regression, v: added.version })}{" "}
          <Link className="underline" href={`/datasets/?v=${added.dataset_version_id}`}>{tr("Open it →")}</Link>
        </div>
      )}
      <div className="grid grid-cols-2 md:grid-cols-3 xl:grid-cols-6 gap-3">
        <Kpi label={tr("Success rate")} value={pct(m.success_rate)} />
        <Kpi label={tr("Avg quality")} value={fx(m.avg_quality)} />
        <Kpi label={tr("Hard-constraint pass")} value={pct(m.hard_pass_rate)} />
        <Kpi label={tr("Avg latency")} value={secs(m.avg_latency_s)} />
        <Kpi label={tr("Cost per task")} value={usd(m.cost_per_task_usd)} />
        <Kpi label={tr("Regression rate")} value={m.regression_rate === undefined ? "–" : pct(m.regression_rate)} tone={m.regression_rate ? "bad" : undefined}
          sub={m.regressed_tasks ? tr("{a} regressed · {b} improved", { a: m.regressed_tasks.length, b: m.improved_tasks.length }) : tr("no baseline")} />
      </div>
      <div className="grid grid-cols-1 xl:grid-cols-3 gap-3 mt-3">
        <Card title={tr("By split")} sub={tr("hidden = held-out test")}>
          <Chart height={200} option={(t) => {
            const b = base(t); const e = Object.entries<number>(m.by_split || {}).map(([k, v]) => [tr(k), v] as [string, number]);
            return { ...b, grid: { ...b.grid, top: 8 }, tooltip: { ...b.tooltip, trigger: "item", valueFormatter: (v: number) => pct(v) },
              xAxis: { type: "category", data: e.map((x) => x[0]), ...b.axis }, yAxis: { type: "value", min: 0, max: 1, ...b.axis, axisLabel: { ...b.axis.axisLabel, formatter: (v: number) => `${v * 100}%` } },
              series: [{ type: "bar", data: e.map((x) => x[1]), barWidth: 28, itemStyle: { color: agentHex(t, r.agent.label), borderRadius: [4, 4, 0, 0] }, label: { show: true, position: "top", formatter: (p: any) => pct(p.value, 0), color: t["ink-2"], fontSize: 11 } }] };
          }} />
        </Card>
        <Card title={tr("By difficulty")}>
          <Chart height={200} option={(t) => {
            const b = base(t); const e = ["easy", "medium", "hard"].filter((k) => k in (m.difficulty_success || {})).map((k) => [tr(k), m.difficulty_success[k]] as [string, number]);
            return { ...b, grid: { ...b.grid, top: 8 }, tooltip: { ...b.tooltip, trigger: "item", valueFormatter: (v: number) => pct(v) },
              xAxis: { type: "category", data: e.map((x) => x[0]), ...b.axis }, yAxis: { type: "value", min: 0, max: 1, ...b.axis, axisLabel: { ...b.axis.axisLabel, formatter: (v: number) => `${v * 100}%` } },
              series: [{ type: "bar", data: e.map((x) => x[1]), barWidth: 28, itemStyle: { color: agentHex(t, r.agent.label), borderRadius: [4, 4, 0, 0] }, label: { show: true, position: "top", formatter: (p: any) => pct(p.value, 0), color: t["ink-2"], fontSize: 11 } }] };
          }} />
        </Card>
        <Card title={tr("Failure categories")} sub={tr("click to drill down")}>
          {fails.length ? <Chart height={200} onClick={(p) => router.push(`/executions/?agent=${r.agent.label}&failure=${encodeURIComponent(p.name)}`)} option={(t) => {
            const b = base(t);
            return { ...b, grid: { ...b.grid, top: 4 }, tooltip: { ...b.tooltip, trigger: "item" }, xAxis: { type: "value", minInterval: 1, ...b.axis }, yAxis: { type: "category", data: fails.map((f) => f[0]), ...b.axis },
              series: [{ type: "bar", data: fails.map((f) => f[1]), barWidth: 12, itemStyle: { color: t.bad, borderRadius: [0, 4, 4, 0] }, label: { show: true, position: "right", color: t["ink-2"], fontSize: 11 } }] };
          }} /> : <Empty>{tr("No failures.")}</Empty>}
        </Card>
      </div>
      <Card title={tr("Results ({n})", { n: r.results.length })} className="mt-3" pad={false}>
        <div className="overflow-auto scroll-thin max-h-[560px] mt-2">
          <table className="tbl">
            <thead><tr><th>{tr("Task")}</th><th>{tr("Category")}</th><th>{tr("Split")}</th><th>{tr("Source")}</th><th>{tr("Verdict")}</th><th>{tr("Score")}</th><th>{tr("Failure")}</th><th></th><th className="text-right">{tr("Latency")}</th></tr></thead>
            <tbody>
              {r.results.map((x: any) => {
                const reg = m.regressed_tasks?.includes(x.task_id);
                const imp = m.improved_tasks?.includes(x.task_id);
                return (
                  <tr key={x.id} className="click" onClick={() => router.push(`/executions/?id=${x.execution_id}`)} style={reg ? { background: "var(--bad-soft)" } : undefined}>
                    <td className="max-w-[360px] truncate">{maskText(x.title)}</td><td className="text-[12.5px] muted">{tr(x.subcategory)}</td><td><span className="tag">{tr(x.split)}</span></td>
                    <td><Origin o={x.origin} /></td><td><Verdict success={x.success} /></td><td><Score v={x.weighted_score} /></td>
                    <td className="text-[12.5px] muted">{x.failure_category ? tr(x.failure_category) : "–"}</td>
                    <td className="text-[11.5px] font-semibold">{reg ? <span style={{ color: "var(--bad)" }}>{tr("▼ regressed")}</span> : imp ? <span style={{ color: "var(--good)" }}>{tr("▲ fixed")}</span> : ""}</td>
                    <td className="text-right num">{secs(x.latency_s)}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      </Card>
      <Toast msg={toast} onDone={() => setToast(undefined)} />
    </div>
  );
}
