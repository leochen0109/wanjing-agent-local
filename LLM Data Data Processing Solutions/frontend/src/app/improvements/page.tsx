"use client";
import Link from "next/link";
import React, { useState } from "react";
import { Card, Empty, ErrorBox, Field, Loading, PageHead, Status, Toast } from "@/components/ui";
import { api, ago, fx, pct, short, useApi } from "@/lib/api";

const FLOW = ["proposed", "accepted", "implemented", "verified"];

export default function Improvements() {
  const { data, error, reload } = useApi<any[]>("/improvements");
  const runs = useApi<any[]>("/benchmarks");
  const [toast, setToast] = useState<string>();
  const [adding, setAdding] = useState(false);
  if (error) return <ErrorBox error={error} />;
  if (!data) return <Loading />;
  const label = (rid?: string) => runs.data?.find((r) => r.id === rid);
  const counts = FLOW.map((s) => [s, data.filter((d) => d.status === s).length] as [string, number]);
  const regressions = data.filter((d) => Object.keys(d.outcome?.regressed_categories || {}).length || (d.outcome?.regressed_tasks || []).length);

  return (
    <div className="fade-in">
      <PageHead title="Improvement Tracker" sub="Benchmark failures → proposals → accepted changes → verified on the next version, with regressions surfaced."
        right={<button className="btn btn-primary" onClick={() => setAdding(!adding)}>＋ Manual record</button>} />
      <div className="grid grid-cols-2 md:grid-cols-5 gap-3 mb-3">
        {counts.map(([s, n]) => (
          <div key={s} className="card p-3"><div className="text-[12px] muted capitalize">{s}</div><div className="text-[22px] font-semibold num">{n}</div></div>
        ))}
        <div className="card p-3"><div className="text-[12px] muted">With regressions</div><div className="text-[22px] font-semibold num" style={{ color: regressions.length ? "var(--bad)" : undefined }}>{regressions.length}</div></div>
      </div>
      {adding && <NewRecord runs={runs.data || []} onDone={() => { setAdding(false); reload(); setToast("Recorded."); }} />}
      <div className="space-y-3">
        {data.map((r) => <Record key={r.id} r={r} runs={runs.data || []} label={label} onChange={(m) => { setToast(m); reload(); }} />)}
        {!data.length && <Card><Empty>No improvement records. Open a benchmark run and click “Suggest improvements”.</Empty></Card>}
      </div>
      <Toast msg={toast} onDone={() => setToast(undefined)} />
    </div>
  );
}

function Record({ r, runs, label, onChange }: { r: any; runs: any[]; label: (id?: string) => any; onChange: (m: string) => void }) {
  const [after, setAfter] = useState("");
  const [err, setErr] = useState<Error>();
  const before = label(r.before_run_id);
  const aft = label(r.after_run_id);
  const o = r.outcome || {};
  const patch = async (body: any, msg: string) => {
    setErr(undefined);
    try { await api(`/improvements/${r.id}`, { method: "PATCH", body }); onChange(msg); } catch (e: any) { setErr(e); }
  };
  const candidates = runs.filter((x) => x.status === "done" && x.id !== r.before_run_id && (!before || x.dataset_version_id === before.dataset_version_id));
  const regCats = Object.entries<number>(o.regressed_categories || {});
  const impCats = Object.entries<number>(o.improved_categories || {});
  return (
    <section className="card">
      <div className="card-h">
        <div className="min-w-0">
          <div className="card-t flex items-center gap-2">{r.title}<Status s={r.status} /></div>
          <div className="card-s mt-0.5">by {r.proposed_by} · {ago(r.created_at)}{r.decided_by ? ` · decided by ${r.decided_by}` : ""}</div>
        </div>
        <div className="flex items-center gap-1">
          {FLOW.map((s, i) => (
            <React.Fragment key={s}>
              <span className="text-[11px] px-1.5 py-0.5 rounded" style={FLOW.indexOf(r.status) >= i ? { background: "var(--accent-soft)", color: "var(--accent)" } : { color: "var(--ink-3)" }}>{s}</span>
              {i < FLOW.length - 1 && <span className="faint text-[10px]">›</span>}
            </React.Fragment>
          ))}
        </div>
      </div>
      <div className="p-4 grid grid-cols-1 xl:grid-cols-[1fr_1fr_1.1fr] gap-4">
        <div>
          <div className="text-[11.5px] faint mb-1">Problem</div>
          <div className="text-[13px]">{r.problem}</div>
          {r.evidence?.execution_ids?.length > 0 && (
            <div className="flex flex-wrap gap-1 mt-2">
              {r.evidence.execution_ids.map((e: string) => <Link key={e} href={`/executions/?id=${e}`} className="tag mono hover:underline">{short(e)}</Link>)}
            </div>
          )}
        </div>
        <div>
          <div className="text-[11.5px] faint mb-1">Proposal</div>
          <div className="text-[13px]">{r.proposal}</div>
          <div className="flex flex-wrap gap-2 mt-3">
            {r.status === "proposed" && <>
              <button className="btn btn-sm btn-primary" onClick={() => patch({ status: "accepted", decided_by: "reviewer" }, "Accepted.")}>Accept</button>
              <button className="btn btn-sm" onClick={() => patch({ status: "rejected", decided_by: "reviewer" }, "Rejected.")}>Reject</button>
            </>}
            {r.status === "accepted" && <button className="btn btn-sm" onClick={() => patch({ status: "implemented" }, "Marked implemented.")}>Mark implemented</button>}
          </div>
        </div>
        <div className="rounded-lg p-3" style={{ background: "var(--panel-2)", border: "1px solid var(--line)" }}>
          <div className="text-[11.5px] faint mb-1">Verification</div>
          <div className="flex items-center gap-2 text-[13px]">
            <span className="mono text-[12px]">{r.before_agent_version || "?"}</span><span className="faint">→</span><span className="mono text-[12px]">{r.after_agent_version || "?"}</span>
          </div>
          {o.success_rate ? (
            <>
              <div className="grid grid-cols-3 gap-2 mt-2">
                <Delta l="Success" a={o.success_rate[0]} b={o.success_rate[1]} f={(v) => pct(v)} />
                <Delta l="Quality" a={o.avg_quality[0]} b={o.avg_quality[1]} f={(v) => fx(v)} />
                <div><div className="text-[11px] faint">Regression</div><div className="text-[15px] font-semibold num" style={{ color: o.regression_rate ? "var(--bad)" : "var(--good)" }}>{pct(o.regression_rate)}</div></div>
              </div>
              {impCats.length > 0 && <div className="text-[12px] mt-2"><span style={{ color: "var(--good)" }}>▲ improved</span> {impCats.map(([c, d]) => `${c} +${pct(d, 0)}`).join(" · ")}</div>}
              {regCats.length > 0 && <div className="text-[12px] mt-1"><span style={{ color: "var(--bad)" }}>▼ regressed</span> {regCats.map(([c, d]) => `${c} ${pct(d, 0)}`).join(" · ")}</div>}
              {o.regressed_tasks?.length > 0 && <div className="text-[12px] mt-1" style={{ color: "var(--bad)" }}>{o.regressed_tasks.length} task(s) passed before and fail now</div>}
              {before && aft && <Link className="btn btn-sm mt-2" href={`/benchmarks/?ids=${before.id},${aft.id}`}>Compare runs →</Link>}
            </>
          ) : (
            <div className="flex gap-2 mt-2">
              <select className="select" value={after} onChange={(e) => setAfter(e.target.value)}>
                <option value="">Pick the benchmark run after the change…</option>
                {candidates.map((x) => <option key={x.id} value={x.id}>{x.name} · {pct(x.metrics?.success_rate, 0)}</option>)}
              </select>
              <button className="btn btn-sm" disabled={!after} onClick={() => patch({ after_run_id: after, decided_by: "reviewer" }, "Verified against the new run.")}>Verify</button>
            </div>
          )}
          <ErrorBox error={err} />
        </div>
      </div>
    </section>
  );
}

function Delta({ l, a, b, f }: { l: string; a: number; b: number; f: (v: number) => string }) {
  const up = b > a;
  return (
    <div>
      <div className="text-[11px] faint">{l}</div>
      <div className="text-[15px] font-semibold num">{f(b)} <span className="text-[11px]" style={{ color: up ? "var(--good)" : b < a ? "var(--bad)" : "var(--ink-3)" }}>{up ? "▲" : b < a ? "▼" : "="} {f(Math.abs(b - a))}</span></div>
      <div className="text-[11px] faint num">was {f(a)}</div>
    </div>
  );
}

function NewRecord({ runs, onDone }: { runs: any[]; onDone: () => void }) {
  const [title, setTitle] = useState("");
  const [problem, setProblem] = useState("");
  const [proposal, setProposal] = useState("");
  const [run, setRun] = useState("");
  const [err, setErr] = useState<Error>();
  async function save() {
    try {
      const r = runs.find((x) => x.id === run);
      await api("/improvements", { body: { title, problem, proposal, before_run_id: run || null, before_agent_version: r?.agent_key || "" } });
      onDone();
    } catch (e: any) { setErr(e); }
  }
  return (
    <Card title="Manual improvement record" className="mb-3">
      <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
        <Field label="Title"><input className="input" value={title} onChange={(e) => setTitle(e.target.value)} /></Field>
        <Field label="Baseline benchmark run">
          <select className="select" value={run} onChange={(e) => setRun(e.target.value)}>
            <option value="">(none)</option>{runs.filter((x) => x.status === "done").map((x) => <option key={x.id} value={x.id}>{x.name}</option>)}
          </select>
        </Field>
        <Field label="Problem"><textarea className="textarea" rows={2} value={problem} onChange={(e) => setProblem(e.target.value)} /></Field>
        <Field label="Proposal"><textarea className="textarea" rows={2} value={proposal} onChange={(e) => setProposal(e.target.value)} /></Field>
      </div>
      <ErrorBox error={err} />
      <button className="btn btn-primary mt-3" disabled={!title.trim()} onClick={save}>Save</button>
    </Card>
  );
}
