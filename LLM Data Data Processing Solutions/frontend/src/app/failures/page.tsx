"use client";
import Link from "next/link";
import { useRouter } from "next/navigation";
import React, { useState } from "react";
import { Chart, base, heatInk } from "@/components/Chart";
import { Agent, Card, Empty, ErrorBox, Loading, Origin, PageHead, Score, Tabs } from "@/components/ui";
import { ago, pct, setQuery, useApi, useQuery } from "@/lib/api";
import { maskText, useT } from "@/lib/i18n";

export default function Failures() {
  const tr = useT();
  const q = useQuery();
  const agent = q.get("agent") || "";
  const router = useRouter();
  const { data: d, error } = useApi<any>(q.ready ? `/failures${agent ? `?agent=${agent}` : ""}` : null);
  const [cat, setCat] = useState<string>();
  if (error) return <ErrorBox error={error} />;
  if (!d) return <Loading />;
  const fc = Object.entries<number>(d.by_category);
  const cur = cat && d.examples[cat] ? cat : fc[0]?.[0];
  const agents = Object.keys(d.by_agent);
  const maxCell = Math.max(1, ...agents.flatMap((a) => Object.values<number>(d.by_agent[a])));
  const tt = Object.entries<number>(d.by_task_type).sort((a, b) => a[1] - b[1]);

  return (
    <div className="fade-in">
      <PageHead title={tr("Failure Analysis")} sub={tr("{a} of {b} executions fail ({p}). Final verdicts: human review overrides AI.", { a: d.failed, b: d.total, p: pct(d.failed / Math.max(1, d.total)) })}
        right={<select className="select w-auto" value={agent} onChange={(e) => setQuery({ agent: e.target.value || null }, true)}>
          <option value="">{tr("All agent versions")}</option>{["V1", "V2", "V3", "REAL"].map((a) => <option key={a} value={a}>{a}</option>)}
        </select>} />

      <div className="grid grid-cols-1 xl:grid-cols-3 gap-3">
        <Card title={tr("Failure reasons")} sub={tr("Failure taxonomy · click to see cases")}>
          {fc.length ? <Chart height={240} onClick={(p) => setCat([...fc].reverse()[p.dataIndex][0])} option={(t) => {
            const b = base(t); const e = [...fc].reverse();
            return { ...b, grid: { ...b.grid, top: 4 }, tooltip: { ...b.tooltip, trigger: "item", formatter: (p: any) => { const k = [...fc].reverse()[p.dataIndex][0]; return tr("<b>{n}</b>: {v}", { n: tr(k), v: p.value }) + "<br/>" + tr(d.taxonomy[k] || ""); } },
              xAxis: { type: "value", minInterval: 1, ...b.axis }, yAxis: { type: "category", data: e.map((x) => tr(x[0])), ...b.axis },
              series: [{ type: "bar", data: e.map((x) => ({ value: x[1], itemStyle: { color: t.bad, opacity: x[0] === cur ? 1 : 0.45 } })), barWidth: 14, itemStyle: { borderRadius: [0, 4, 4, 0] },
                label: { show: true, position: "right", color: t["ink-2"], fontSize: 11 } }] };
          }} /> : <Empty>{tr("No failures 🎉")}</Empty>}
        </Card>
        <Card title={tr("Failure rate by task type")}>
          <Chart height={240} onClick={(p) => router.push(`/tasks/?category=${encodeURIComponent(tt[p.dataIndex][0])}`)} option={(t) => {
            const b = base(t);
            return { ...b, grid: { ...b.grid, top: 4 }, tooltip: { ...b.tooltip, trigger: "item", valueFormatter: (v: number) => pct(v) },
              xAxis: { type: "value", min: 0, max: 1, ...b.axis, axisLabel: { ...b.axis.axisLabel, formatter: (v: number) => `${v * 100}%` } }, yAxis: { type: "category", data: tt.map((x) => tr(x[0])), ...b.axis },
              series: [{ type: "bar", data: tt.map((x) => x[1]), barWidth: 12, itemStyle: { color: t.s2, borderRadius: [0, 4, 4, 0] }, label: { show: true, position: "right", color: t["ink-2"], fontSize: 11, formatter: (p: any) => pct(p.value, 0) } }] };
          }} />
        </Card>
        <Card title={tr("Failure rate by difficulty")}>
          <Chart height={240} option={(t) => {
            const b = base(t); const e = Object.entries<number>(d.by_difficulty);
            return { ...b, grid: { ...b.grid, top: 12 }, tooltip: { ...b.tooltip, trigger: "item", valueFormatter: (v: number) => pct(v) },
              xAxis: { type: "category", data: e.map((x) => x[0]), ...b.axis }, yAxis: { type: "value", min: 0, max: 1, ...b.axis, axisLabel: { ...b.axis.axisLabel, formatter: (v: number) => `${v * 100}%` } },
              series: [{ type: "bar", data: e.map((x) => x[1]), barWidth: 30, itemStyle: { color: t.s2, borderRadius: [4, 4, 0, 0] }, label: { show: true, position: "top", color: t["ink-2"], fontSize: 11, formatter: (p: any) => pct(p.value, 0) } }] };
          }} />
        </Card>
      </div>

      <div className="grid grid-cols-1 xl:grid-cols-2 gap-3 mt-3">
        <Card title={tr("Task category × agent version")} sub={tr("Failure rate · darker = fails more · click for those executions")}>
          <Chart height={Math.max(220, d.heatmap.categories.length * 32 + 70)} onClick={(p) => router.push(`/executions/?agent=${d.heatmap.agents[p.value[0]]}`)} option={(t) => {
            const b = base(t);
            return { ...b, grid: { ...b.grid, top: 8, bottom: 40 },
              tooltip: { ...b.tooltip, formatter: (p: any) => tr("{a} · {c}<br/><b>{p}</b> fail ({n} runs)", { a: d.heatmap.agents[p.value[0]], c: tr(d.heatmap.categories[p.value[1]]), p: pct(p.value[2], 0), n: p.value[3] }) },
              xAxis: { type: "category", data: d.heatmap.agents, ...b.axis }, yAxis: { type: "category", data: d.heatmap.categories.map((c: string) => tr(c)), ...b.axis },
              visualMap: { min: 0, max: 1, dimension: 2, orient: "horizontal", left: "center", bottom: 0, itemWidth: 10, itemHeight: 120, text: [tr("100% fail"), "0%"], textStyle: { color: t["ink-2"], fontSize: 11 },
                inRange: { color: [t["seq-0"], t["seq-1"], t["seq-2"], t["seq-3"], t["seq-4"]] } },
              series: [{ type: "heatmap", data: d.heatmap.cells.map((c: number[]) => ({ value: c, label: { color: heatInk(t, c[2]) } })), itemStyle: { borderColor: t.panel, borderWidth: 2, borderRadius: 4 }, label: { show: true, formatter: (p: any) => pct(p.value[2], 0), fontSize: 11 } }] };
          }} />
        </Card>
        <Card title={tr("How failures change across versions")} sub={tr("Count of failed executions per category and version")}>
          <div className="overflow-auto">
            <table className="tbl">
              <thead><tr><th>{tr("Failure category")}</th>{agents.map((a) => <th key={a} className="text-center"><Agent label={a} /></th>)}</tr></thead>
              <tbody>
                {fc.map(([k]) => (
                  <tr key={k}>
                    <td><div className="font-medium text-[13px]">{tr(k)}</div><div className="faint text-[11.5px]">{tr(d.taxonomy[k] || "")}</div></td>
                    {agents.map((a, i) => {
                      const n = d.by_agent[a][k] || 0;
                      const prev = i > 0 ? d.by_agent[agents[i - 1]][k] || 0 : null;
                      return (
                        <td key={a} className="text-center num">
                          <Link href={`/executions/?agent=${a}&failure=${encodeURIComponent(k)}`} className="inline-flex items-center justify-center min-w-[44px] h-7 rounded-md px-2"
                            style={{ background: n ? `color-mix(in oklab, var(--bad) ${12 + (n / maxCell) * 50}%, transparent)` : "transparent", color: n ? "var(--ink)" : "var(--ink-3)" }}>
                            {n}{prev !== null && n !== prev && <span className="text-[10.5px] ml-1" style={{ color: n < prev ? "var(--good)" : "var(--bad)" }}>{n < prev ? "▼" : "▲"}</span>}
                          </Link>
                        </td>
                      );
                    })}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </Card>
      </div>

      <Card className="mt-3" pad={false} title={tr("Representative failure cases")} sub={tr("Lowest-scoring examples per category · open the trace to see the evidence and the video")}
        right={fc.length > 0 && <Tabs value={cur} onChange={setCat} items={fc.map(([k, n]) => [k, `${tr(k)} · ${n}`] as [string, string])} />}>
        {cur && (
          <table className="tbl mt-2">
            <thead><tr><th>{tr("Task")}</th><th>{tr("Agent")}</th><th>{tr("Data")}</th><th>{tr("Category")}</th><th>{tr("Score")}</th><th>{tr("When")}</th><th></th></tr></thead>
            <tbody>
              {(d.examples[cur] || []).map((e: any) => (
                <tr key={e.execution_id} className="click" onClick={() => router.push(`/executions/?id=${e.execution_id}`)}>
                  <td className="max-w-[420px] truncate">{maskText(e.title)}</td><td><Agent label={e.agent} /></td><td><Origin o={e.verified ? "human_verified" : e.origin} /></td>
                  <td className="text-[12.5px] muted">{tr(e.category)} · {tr(e.difficulty)}</td><td><Score v={e.score} /></td><td className="faint text-[12px]">{ago(e.created_at)}</td>
                  <td><span className="btn btn-sm">{tr("Trace →")}</span></td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Card>
    </div>
  );
}
