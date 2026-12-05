"use client";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { Chart, base, agentHex } from "@/components/Chart";
import { Agent, Card, ErrorBox, Kpi, Loading, Origin, PageHead, Score, Verdict } from "@/components/ui";
import { ago, fx, pct, useApi } from "@/lib/api";
import { maskText, useT } from "@/lib/i18n";

export default function Overview() {
  const tr = useT();
  const { data, error } = useApi<any>("/overview", 8000);
  const router = useRouter();
  if (error) return <ErrorBox error={error} />;
  if (!data) return <Loading />;
  const k = data.kpi;
  const lb = k.latest_benchmark;
  const cats: [string, string, number][] = Object.entries<any>(data.categories).flatMap(([p, subs]) => Object.entries<number>(subs).map(([c, n]) => [p, c, n] as [string, string, number]));
  cats.sort((a, b) => a[2] - b[2]);
  const fails = Object.entries<number>(data.failures).sort((a, b) => a[1] - b[1]);

  return (
    <div className="fade-in">
      <PageHead title={tr("Overview")} sub={tr("Is the video agent getting better, where does it fail, and what should we fix next?")}
        right={<><Link className="btn" href="/benchmarks/">{tr("Compare versions")}</Link><Link className="btn btn-primary" href="/playground/">{tr("▶ Run live evaluation")}</Link></>} />

      <div className="grid grid-cols-2 md:grid-cols-4 gap-3">
        <Kpi label={tr("Total tasks")} value={k.total_tasks} sub={tr("from requirements, variants & edge cases")} href="/tasks/" />
        <Kpi label={tr("Total executions")} value={k.total_executions} sub={tr("{r} real · {m} mock", { r: k.real_executions, m: k.total_executions - k.real_executions })} href="/executions/" />
        <Kpi label={tr("Task success rate")} value={pct(k.task_success_rate)} sub={tr("final verdict, human review wins")} href="/failures/" />
        <Kpi label={tr("Average quality score")} value={fx(k.avg_quality)} sub={tr("weighted rubric score, 0–1")} href="/executions/" />
        <Kpi label={tr("Pending human reviews")} value={k.pending_reviews} tone={k.pending_reviews ? "warn" : undefined} sub={tr("routed by review-policy-v2")} href="/reviews/" />
        <Kpi label={tr("Active dataset versions")} value={k.active_dataset_versions} sub={tr("published or frozen")} href="/datasets/" />
        <Kpi label={tr("Latest benchmark")} value={lb ? <span className="inline-flex items-center gap-2"><Agent label={lb.label} /><span>{pct(lb.success_rate, 0)}</span></span> : "–"} sub={lb ? lb.name : tr("no runs yet")} href={lb ? `/benchmarks/?id=${lb.run_id}` : "/benchmarks/"} />
        <Kpi label={tr("Real agent executions")} value={k.real_executions} tone={k.real_executions ? "good" : undefined} sub={tr("万镜 Agent (REAL label)")} href="/executions/?mode=real" />
      </div>

      <div className="grid grid-cols-1 xl:grid-cols-3 gap-3 mt-3">
        <Card title={tr("Agent version trend")} sub={tr("Benchmark success rate and average quality, in release order")} className="xl:col-span-2">
          {data.trend.length ? (
            <Chart height={250} onClick={(p) => p.data?.run_id && router.push(`/benchmarks/?id=${p.data.run_id}`)} option={(t) => {
              const b = base(t);
              return {
                ...b, legend: { ...b.legend, data: [tr("Success rate"), tr("Avg quality")] },
                tooltip: { ...b.tooltip, trigger: "axis", valueFormatter: (v: number) => pct(v) },
                xAxis: { type: "category", data: data.trend.map((r: any) => r.label), ...b.axis },
                yAxis: { type: "value", min: 0, max: 1, ...b.axis, axisLabel: { ...b.axis.axisLabel, formatter: (v: number) => `${v * 100}%` } },
                series: [
                  { name: tr("Success rate"), type: "line", data: data.trend.map((r: any) => ({ value: r.success_rate, run_id: r.run_id })), lineStyle: { width: 2, color: t.s1 }, itemStyle: { color: t.s1 }, symbolSize: 9,
                    label: { show: true, formatter: (p: any) => pct(p.value, 0), color: t["ink-2"], fontSize: 11, position: "bottom" } },
                  { name: tr("Avg quality"), type: "line", data: data.trend.map((r: any) => ({ value: r.avg_quality, run_id: r.run_id })), lineStyle: { width: 2, color: t.s2 }, itemStyle: { color: t.s2 }, symbolSize: 9 },
                ],
              };
            }} />
          ) : <div className="faint text-[13px] py-16 text-center">{tr("Run a benchmark to see the trend.")}</div>}
        </Card>
        <Card title={tr("Failure categories")} sub={tr("All executions, click to drill down")}>
          {fails.length ? (
            <Chart height={250} onClick={(p) => router.push(`/executions/?failure=${encodeURIComponent(fails[p.dataIndex][0])}`)} option={(t) => {
              const b = base(t);
              return {
                ...b, grid: { ...b.grid, top: 4 },
                tooltip: { ...b.tooltip, trigger: "item" },
                xAxis: { type: "value", ...b.axis, minInterval: 1 },
                yAxis: { type: "category", data: fails.map((f) => tr(f[0])), ...b.axis },
                series: [{ type: "bar", data: fails.map((f) => f[1]), barWidth: 14, itemStyle: { color: t.bad, borderRadius: [0, 4, 4, 0] },
                  label: { show: true, position: "right", color: t["ink-2"], fontSize: 11 } }],
              };
            }} />
          ) : <div className="faint text-[13px] py-16 text-center">{tr("No failures recorded.")}</div>}
        </Card>
      </div>

      <div className="grid grid-cols-1 xl:grid-cols-3 gap-3 mt-3">
        <Card title={tr("Task category distribution")} sub={tr("Taxonomy tax-v1 · click a bar to open those tasks")}>
          <Chart height={Math.max(220, cats.length * 26 + 20)} onClick={(p) => router.push(`/tasks/?category=${encodeURIComponent(cats[p.dataIndex][1])}`)} option={(t) => {
            const b = base(t);
            return {
              ...b, grid: { ...b.grid, top: 4 },
              tooltip: { ...b.tooltip, trigger: "item", formatter: (p: any) => `${tr(cats[p.dataIndex][0])} / <b>${p.name}</b>: ${p.value}` },
              xAxis: { type: "value", ...b.axis, minInterval: 1 },
              yAxis: { type: "category", data: cats.map((c) => tr(c[1])), ...b.axis },
              series: [{ type: "bar", data: cats.map((c) => c[2]), barWidth: 12, itemStyle: { color: t.s1, borderRadius: [0, 4, 4, 0] },
                label: { show: true, position: "right", color: t["ink-2"], fontSize: 11 } }],
            };
          }} />
        </Card>
        <Card title={tr("Recent executions")} sub={tr("Live: Playground, benchmarks, imports")} className="xl:col-span-2" pad={false}>
          <div className="overflow-auto max-h-[340px] scroll-thin mt-2">
            <table className="tbl">
              <thead><tr><th>{tr("Task")}</th><th>{tr("Agent")}</th><th>{tr("Data")}</th><th>{tr("Score")}</th><th>{tr("Verdict")}</th><th>{tr("Failure")}</th><th>{tr("When")}</th></tr></thead>
              <tbody>
                {data.recent.map((r: any) => (
                  <tr key={r.execution_id} className="click" onClick={() => router.push(`/executions/?id=${r.execution_id}`)}>
                    <td className="max-w-[320px] truncate" title={r.title}>{maskText(r.title)}<div className="faint text-[11.5px]">{tr(r.category)} · {tr(r.difficulty)}</div></td>
                    <td><Agent label={r.agent} /></td>
                    <td><Origin o={r.verified ? "human_verified" : r.origin} /></td>
                    <td><Score v={r.score} /></td>
                    <td><Verdict success={r.success} /></td>
                    <td className="muted text-[12.5px] whitespace-nowrap">{r.failure_category ? tr(r.failure_category) : "–"}</td>
                    <td className="faint text-[12px] whitespace-nowrap">{ago(r.created_at)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </Card>
      </div>
    </div>
  );
}
