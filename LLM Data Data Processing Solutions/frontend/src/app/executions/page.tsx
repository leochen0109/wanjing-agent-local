"use client";
import Link from "next/link";
import { useRouter } from "next/navigation";
import React, { useMemo, useState } from "react";
import { Agent, Card, Empty, ErrorBox, Icon, Json, KV, Loading, Origin, PageHead, Score, Status, Tabs, useJudgeLabel, Verdict, Video } from "@/components/ui";
import { ago, api, fileUrl, fx, secs, setQuery, short, usd, useApi, useQuery, when } from "@/lib/api";
import { maskText, useT } from "@/lib/i18n";

export default function Executions() {
  const q = useQuery();
  const id = q.get("id");
  if (!q.ready) return <Loading />;
  return id ? <Trace id={id} /> : <List q={q} />;
}

function List({ q }: { q: URLSearchParams }) {
  const tr = useT();
  const router = useRouter();
  const params = new URLSearchParams();
  for (const k of ["agent", "status", "mode", "failure", "task_id"]) if (q.get(k)) params.set(k, q.get(k)!);
  const { data, error } = useApi<any[]>(`/executions?${params}`, 6000);
  const filter = (k: string, v: string) => setQuery({ [k]: v || null }, true);
  const [importing, setImporting] = useState(false);
  return (
    <div className="fade-in">
      <PageHead title={tr("Executions")} sub={tr("Every agent run with its trajectory, artifacts and final verdict (human review overrides AI).")} />
      <div className="flex flex-wrap gap-2 mb-3">
        <select className="select w-auto" value={q.get("agent") || ""} onChange={(e) => filter("agent", e.target.value)}>
          <option value="">{tr("All agents")}</option>{["V1", "V2", "V3", "REAL"].map((a) => <option key={a} value={a}>{a}</option>)}
        </select>
        <select className="select w-auto" value={q.get("mode") || ""} onChange={(e) => filter("mode", e.target.value)}>
          <option value="">{tr("Mock + real")}</option><option value="mock">{tr("Mock only")}</option><option value="real">{tr("Real only")}</option>
        </select>
        <select className="select w-auto" value={q.get("status") || ""} onChange={(e) => filter("status", e.target.value)}>
          <option value="">{tr("Any status")}</option>{["pending", "running", "succeeded", "needs_review", "failed", "timeout", "cancelled"].map((a) => <option key={a} value={a}>{tr(a)}</option>)}
        </select>
        <select className="select w-auto" value={q.get("failure") || ""} onChange={(e) => filter("failure", e.target.value)}>
          <option value="">{tr("Any outcome")}</option>{["Constraint Violation", "Tool Usage", "Planning", "Intent Understanding", "Quality", "Delivery", "Execution", "Unclassified"].map((a) => <option key={a} value={a}>{tr(a)}</option>)}
        </select>
        {q.get("task_id") && <button className="tag" onClick={() => filter("task_id", "")}>{tr("task {id} ✕", { id: short(q.get("task_id")!) })}</button>}
        <span className="ml-auto faint text-[12.5px] self-center">{tr("{n} executions", { n: data?.length ?? 0 })}</span>
        <button className="btn btn-sm self-center" onClick={() => setImporting(!importing)}>{tr("Import a 万镜 project")}</button>
      </div>
      {importing && <ImportProject />}
      <ErrorBox error={error} />
      <div className="card overflow-auto scroll-thin max-h-[calc(100vh-190px)]">
        {!data ? <Loading /> : !data.length ? <Empty>{tr("No executions match.")}</Empty> : (
          <table className="tbl">
            <thead><tr><th>{tr("Execution")}</th><th>{tr("Task")}</th><th>{tr("Agent")}</th><th>{tr("Data")}</th><th>{tr("Context")}</th><th>{tr("Status")}</th><th>{tr("Verdict")}</th><th>{tr("Score")}</th><th>{tr("Failure")}</th><th className="text-right">{tr("Latency")}</th><th>{tr("When")}</th></tr></thead>
            <tbody>
              {data.map((e) => (
                <tr key={e.id} className="click" onClick={() => router.push(`/executions/?id=${e.id}`)}>
                  <td className="mono text-[11.5px] faint">{short(e.id)}</td>
                  <td className="max-w-[320px] truncate" title={e.title}>{maskText(e.title)}<div className="faint text-[11.5px]">{tr(e.subcategory)}</div></td>
                  <td><Agent label={e.agent} keyName={e.agent_key} /></td>
                  <td><Origin o={e.final?.source === "human_review" ? "human_verified" : e.origin} /></td>
                  <td className="faint text-[12px]">{tr(e.context)}</td>
                  <td><Status s={e.status} /></td>
                  <td><Verdict success={e.final?.success} verdict={e.final?.verdict} /></td>
                  <td><Score v={e.final?.weighted_score} /></td>
                  <td className="text-[12.5px] muted">{e.final && !e.final.success ? tr(e.final.failure_category || "Unclassified") : "–"}</td>
                  <td className="text-right num">{secs(e.latency_s)}</td>
                  <td className="faint text-[12px] whitespace-nowrap">{ago(e.created_at)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>
    </div>
  );
}

function ImportProject() {
  const tr = useT();
  const router = useRouter();
  const [path, setPath] = useState("");
  const [copy, setCopy] = useState(false);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<Error>();
  async function run() {
    setBusy(true); setErr(undefined);
    try {
      const r = await api("/executions/import-wanjing", { body: { path: path.trim() || undefined, copy_media: copy } });
      router.push(`/executions/?id=${r.execution_id}`);
    } catch (e: any) { setErr(e); } finally { setBusy(false); }
  }
  return (
    <Card className="mb-3" title={tr("Import a finished 万镜 project")} sub={tr("Registers it as a REAL requirement, task and execution. Nothing is generated, so it costs nothing.")}>
      <div className="flex flex-wrap items-center gap-2">
        <input className="input flex-1 min-w-[260px]" value={path} onChange={(e) => setPath(e.target.value)} placeholder={tr("project folder (empty: the newest one next to this platform)")} />
        <label className="flex items-center gap-1.5 text-[12.5px]"><input type="checkbox" checked={copy} onChange={(e) => setCopy(e.target.checked)} />{tr("copy the media")}</label>
        <button className="btn btn-primary" disabled={busy} onClick={run}>{busy && <Icon k="run" className="spin" />} {tr("Import")}</button>
      </div>
      <ErrorBox error={err} />
    </Card>
  );
}

function Actions({ d, onChange }: { d: any; onChange: () => void }) {
  const tr = useT();
  const meta = useApi<any>("/meta");
  const [busy, setBusy] = useState("");
  const [note, setNote] = useState<React.ReactNode>();
  const [err, setErr] = useState<Error>();
  const live = d.status === "pending" || d.status === "running";
  const n = meta.data?.limits?.repeat_n ?? 5;
  async function act(name: string, fn: () => Promise<React.ReactNode>) {
    setBusy(name); setErr(undefined); setNote(undefined);
    try { setNote(await fn()); onChange(); } catch (e: any) { setErr(e); } finally { setBusy(""); }
  }
  const cancel = () => act("cancel", async () => {
    const r = await api(`/executions/${d.id}/cancel`, { body: {} });
    return tr(r.status === "cancelled" ? "Cancelled." : "Cancel requested: the run stops at its next step.");
  });
  const reeval = () => {
    if (d.mode === "real" && !confirm(tr("Evaluate again? With a model key this may call the paid VLM judge."))) return;
    act("eval", async () => { await api(`/executions/${d.id}/evaluate`, { body: {} }); return tr("Evaluated. A result for the same rubric and judges is reused, not repeated."); });
  };
  const rescore = () => {
    if (!confirm(tr("Score the same video {n} times? This calls the paid VLM judge {n} times.", { n }))) return;
    act("rescore", async () => {
      const r = await api(`/executions/${d.id}/rescore`, { body: { n, confirm_paid: true } });
      return tr("{k}/{n} scored · verdict agreement {a} · score {m} ± {s}", { k: r.scored, n: r.n, a: r.agreement === null ? "–" : `${Math.round(r.agreement * 100)}%`, m: fx(r.score_mean), s: fx(r.score_std, 3) })
        + (r.unstable ? " · " + tr("unstable: sent to review") : "");
    });
  };
  return (
    <div className="flex flex-wrap items-center gap-2 mb-3" data-testid="execution-actions">
      {live && <button className="btn" disabled={!!busy} onClick={cancel} style={{ color: "var(--bad)" }}>{tr("Cancel run")}</button>}
      {!live && <button className="btn btn-sm" disabled={!!busy} onClick={reeval}>{tr("Evaluate again")}</button>}
      {!live && d.mode === "real" && <button className="btn btn-sm" disabled={!!busy || !meta.data?.llm_available} title={meta.data?.llm_available ? "" : tr("The VLM judge is not available (no key or offline mode).")} onClick={rescore}>{tr("Repeat scoring ×{n}", { n })}</button>}
      {busy && <Icon k="run" className="spin" />}
      {note && <span className="text-[12.5px] muted">{note}</span>}
      <ErrorBox error={err} />
    </div>
  );
}

type Step = { key: string; kind: "event" | "tool"; title: string; stage: string; status: string; t?: number; data: any };

function Trace({ id }: { id: string }) {
  const tr = useT();
  const { data: d, error, reload } = useApi<any>(`/executions/${id}`, (x) => (x && (x.status === "running" || x.status === "pending") ? 1500 : false));
  const [sel, setSel] = useState<string>();
  const [tab, setTab] = useState<"step" | "input" | "eval" | "raw">("step");

  const steps: Step[] = useMemo(() => {
    if (!d) return [];
    const ev: Step[] = d.events.map((e: any) => ({ key: `e${e.seq}`, kind: "event", title: e.message, stage: e.stage, status: e.kind, t: e.created_at, data: e }));
    const tc: Step[] = d.tool_calls.map((c: any) => ({ key: `t${c.seq}`, kind: "tool", title: c.name, stage: c.name, status: c.status, data: c }));
    if (d.mode === "mock") {
      // mock: one event per tool step; show tools as the primary timeline, framed by start/end events
      const first = ev.filter((e) => e.stage === "start");
      const rest = ev.filter((e) => !["start"].includes(e.stage) && !tc.some((c) => c.stage === e.stage));
      return [...first, ...tc, ...rest];
    }
    return [...ev, ...tc];
  }, [d]);

  if (error) return <ErrorBox error={error} />;
  if (!d) return <Loading />;
  const cur = steps.find((s) => s.key === sel) || steps.find((s) => s.status === "error") || steps[0];
  const video = d.artifacts.find((a: any) => a.kind === "video");
  const fin = d.final;
  const ann = d.annotations[d.annotations.length - 1];

  return (
    <div className="fade-in">
      <div className="flex items-center gap-2 mb-1 text-[12.5px]">
        <Link href="/executions/" className="muted hover:underline">{tr("Executions")}</Link><span className="faint">/</span><span className="mono faint">{d.id}</span>
      </div>
      <PageHead title={maskText(d.task?.title) || tr("Execution")} sub={<span className="flex flex-wrap items-center gap-2">
        <Agent label={d.agent.label} keyName={d.agent.key} /><span className="mono faint text-[12px]">{d.agent.key}</span><Origin o={d.origin} />
        {d.hidden && <span className="tag">{tr("🔒 hidden test sample")}</span>}<Status s={d.status} /><span className="faint">· {tr(d.context)} · {when(d.created_at)}</span>
      </span>} right={<>
        {d.task && !d.hidden && <Link className="btn" href={`/tasks/?id=${d.task.id}`}>{tr("Task")}</Link>}
        <Link className="btn" href={`/reviews/?id=${d.id}`}>{tr(d.hidden ? "Hidden review" : "Review")}</Link>
      </>} />
      <Actions d={d} onChange={reload} />
      {d.hidden && <div className="card p-3 mb-3 text-[12.5px]" style={{ background: "var(--warn-soft)", color: "var(--warn)" }}>{tr("Scores and the shape of the run are visible; prompt, tool contents and files are shown only in hidden review.")}</div>}

      <div className="grid grid-cols-1 lg:grid-cols-[250px_1fr] xl:grid-cols-[250px_minmax(0,1fr)_380px] gap-3 items-start">
        {/* left: timeline */}
        <Card title={tr("Timeline")} sub={tr("{e} events · {c} tool calls", { e: d.events.length, c: d.tool_calls.length })} pad={false} className="lg:sticky lg:top-4">
          <ol className="py-2 max-h-[70vh] overflow-auto scroll-thin">
            {steps.map((s, i) => {
              const on = cur?.key === s.key;
              const bad = s.status === "error";
              return (
                <li key={s.key}>
                  <button onClick={() => { setSel(s.key); setTab("step"); }} className="w-full text-left px-4 py-1.5 flex gap-2.5 relative"
                    style={on ? { background: "var(--accent-soft)" } : undefined}>
                    <span className="flex flex-col items-center pt-1">
                      <span className="w-2.5 h-2.5 rounded-full border-2" style={{ borderColor: bad ? "var(--bad)" : s.kind === "tool" ? "var(--accent)" : "var(--ink-3)", background: on ? "currentColor" : "var(--panel)" }} />
                      {i < steps.length - 1 && <span className="w-px flex-1 mt-1" style={{ background: "var(--line-strong)", minHeight: 14 }} />}
                    </span>
                    <span className="min-w-0 flex-1">
                      <span className="flex items-center gap-1.5 text-[12.5px] font-medium" style={{ color: bad ? "var(--bad)" : undefined }}>
                        {s.kind === "tool" && <span className="mono text-[10.5px] px-1 rounded" style={{ background: "var(--panel-2)", border: "1px solid var(--line)" }}>{tr("tool")}</span>}
                        <span className="truncate">{s.kind === "tool" ? s.title : s.stage}</span>
                      </span>
                      <span className="block text-[11.5px] faint truncate">{s.kind === "tool" ? `${s.data.status} · ${secs(s.data.latency_s)}` : s.title}</span>
                    </span>
                  </button>
                </li>
              );
            })}
          </ol>
        </Card>

        {/* middle: details */}
        <div className="space-y-3 min-w-0">
          <Card right={<Tabs value={tab} onChange={setTab} items={[["step", "Step"], ["input", "Input"], ["eval", "Evaluation"], ["raw", "Raw"]]} />}
            title={tab === "step" ? (cur?.kind === "tool" ? tr("Tool call · {n}", { n: cur.title }) : tr("Event · {n}", { n: cur?.stage ?? "" })) : tr(tab === "input" ? "Task input" : tab === "eval" ? "Evaluation" : "Raw record")}>
            {tab === "step" && cur && <StepDetail s={cur} d={d} />}
            {tab === "input" && (
              <div className="space-y-3">
                <div className="text-[13.5px] rounded-lg p-3" style={{ background: "var(--panel-2)", border: "1px solid var(--line)" }}>{maskText(d.input?.prompt)}</div>
                <KV rows={[["Category", d.input?.category], ["Difficulty", d.input?.difficulty], ["Constraints", <code key="c" className="text-[12px]">{JSON.stringify(d.input?.constraints)}</code>],
                  ["Deliverables", <code key="d" className="text-[12px]">{JSON.stringify(d.input?.deliverables)}</code>], ["Config hash", <span key="h" className="mono">{d.config_hash}</span>], ["Cache key", <span key="k" className="mono">{d.cache_key}</span>]]} />
                {d.config && Object.keys(d.config).length > 0 && <div><div className="text-[12px] faint mb-1">{tr("What the agent reported it ran with")}</div><Json v={d.config} max={220} /></div>}
              </div>
            )}
            {tab === "eval" && <EvalDetail d={d} />}
            {tab === "raw" && <Json v={{ ...d, events: `${d.events.length} events`, input: undefined }} max={520} />}
          </Card>
          {d.error?.message && <div className="card p-3 text-[13px]" style={{ color: "var(--bad)", background: "var(--bad-soft)" }}><Icon k="bad" /> {d.error.type}: {d.error.message}</div>}
        </div>

        {/* right: output */}
        <div className="space-y-3 lg:col-span-2 xl:col-span-1">
          <Card title={tr("Output")}>
            {d.hidden ? <div className="rounded-lg aspect-video grid place-items-center faint text-[12px]" style={{ border: "1px dashed var(--line-strong)" }}>{tr("🔒 hidden")}</div> : <Video artifact={video} />}
            <div className="flex items-center gap-2 mt-3">
              <Verdict success={fin?.success} verdict={fin?.verdict} />
              <Score v={fin?.weighted_score} w={90} />
              <span className="ml-auto text-[12px] faint">{tr(fin?.source === "human_review" ? "human verified" : "AI annotation")}</span>
            </div>
            {fin && !fin.success && <div className="text-[12.5px] mt-2" style={{ color: "var(--bad)" }}>{tr(fin.failure_category || "Unclassified")}{ann?.failure_reason ? `: ${tr(ann.failure_reason)}` : ""}</div>}
            <div className="mt-3"><KV rows={[["Latency", secs(d.latency_s)], ["Est. cost", usd(d.est_cost_usd)], ["Retries", d.retry_count], ["Started", when(d.started_at)]]} /></div>
          </Card>
          <Card title={tr("Artifacts")} sub={tr("Stored with sha256; click to open")} pad={false}>
            <ul className="py-1">
              {d.hidden && d.artifacts.length > 0 && <li className="faint text-[12.5px] px-4 py-3">{tr("{n} file(s), opened only through hidden review.", { n: d.artifacts.length })}</li>}
              {!d.hidden && d.artifacts.map((a: any) => (
                <li key={a.id}>
                  <a href={fileUrl(a.id)} target="_blank" rel="noreferrer" className="flex items-center gap-2 px-4 py-2 hover:bg-[var(--panel-2)] text-[12.5px]">
                    <span className="tag mono">{a.kind}</span>
                    <span className="flex-1 truncate">{tr(a.label)}</span>
                    <span className="faint num">{a.bytes ? `${(a.bytes / 1024).toFixed(0)} KB` : ""}</span>
                  </a>
                </li>
              ))}
              {!d.artifacts.length && <li className="faint text-[12.5px] px-4 py-3">{tr("No artifacts.")}</li>}
            </ul>
          </Card>
        </div>
      </div>
    </div>
  );
}

function StepDetail({ s, d }: { s: Step; d: any }) {
  const tr = useT();
  if (s.kind === "tool") {
    const c = s.data;
    const linked = d.hidden ? [] : (c.artifact_ids || []).map((x: string) => d.artifacts.find((a: any) => a.id === x)).filter(Boolean);
    return (
      <div className="space-y-3">
        <KV rows={[["Status", <Status key="s" s={c.status} />], ["Latency", secs(c.latency_s)], ["Sequence", `#${c.seq}`]]} />
        <div><div className="text-[12px] faint mb-1">{tr("Arguments")}</div><Json v={c.args} max={220} /></div>
        <div><div className="text-[12px] faint mb-1">{tr("Result")}</div><Json v={c.result} max={260} /></div>
        {linked.length > 0 && (
          <div data-testid="step-artifacts">
            <div className="text-[12px] faint mb-1">{tr("Files from this step")}</div>
            <div className="flex flex-wrap gap-1.5">
              {linked.map((a: any) => <a key={a.id} className="btn btn-sm" href={fileUrl(a.id)} target="_blank" rel="noreferrer">{tr(a.label)} ↗</a>)}
            </div>
          </div>
        )}
      </div>
    );
  }
  const e = s.data;
  return (
    <div className="space-y-3">
      <KV rows={[["Stage", e.stage], ["Kind", e.kind], ["Message", e.message], ["Time", when(e.created_at)]]} />
      {e.data && Object.keys(e.data).length > 0 && <div><div className="text-[12px] faint mb-1">{tr("Data")}</div><Json v={e.data} max={300} /></div>}
    </div>
  );
}

function EvalDetail({ d }: { d: any }) {
  const tr = useT();
  const judge = useJudgeLabel();
  if (!d.annotations.length) return <Empty>{tr("Not evaluated yet.")}</Empty>;
  return (
    <div className="space-y-5">
      {d.reviews.map((r: any) => (
        <div key={r.id} className="rounded-lg p-3 text-[13px]" style={{ background: "color-mix(in oklab, var(--s3) 10%, transparent)", border: "1px solid var(--line)" }}>
          <div className="flex items-center gap-2"><Origin o="human_verified" /><b className="font-semibold">{r.reviewer}</b><span className="faint">{tr(r.decision)} · {when(r.created_at)}</span></div>
          <div className="mt-1">{tr("Final:")}{" "}<Verdict success={r.final_success} small /> {tr("score")} {fx(r.final_score)} {r.final_failure_category && `· ${tr(r.final_failure_category)}`}</div>
          {r.notes && <div className="muted mt-1">“{r.notes}”</div>}
          {r.overrides?.length > 0 && <div className="faint text-[12px] mt-1">{tr("overrides: {o}", { o: "" })}{r.overrides.map((o: any) => `${o.code} ${o.from ?? "N/A"}→${o.to ?? "N/A"}`).join(", ")}</div>}
        </div>
      ))}
      {[...d.annotations].reverse().map((a: any) => (
        <div key={a.id}>
          <div className="flex flex-wrap items-center gap-2 mb-2 text-[12.5px]">
            <Verdict success={a.success} verdict={a.verdict} /><Score v={a.weighted_score} />
            <span className="tag mono">{a.judge}</span><span className="tag mono">{judge(a.judge_version)}</span><span className="tag mono">{a.scoring_version}</span><span className="tag mono">rubric {short(a.rubric_id)}</span>
            <span className="faint ml-auto">{tr("confidence {c} · {w}", { c: fx(a.confidence), w: when(a.created_at) })}</span>
          </div>
          <table className="tbl">
            <thead><tr><th>{tr("Criterion")}</th><th>{tr("Type")}</th><th className="text-right">W</th><th>{tr("Score")}</th><th>{tr("Evidence")}</th><th>{tr("Judge")}</th></tr></thead>
            <tbody>
              {a.results.map((r: any) => (
                <tr key={r.code}>
                  <td><Icon k={r.na ? "idle" : r.passed ? "ok" : "bad"} size={12} /> {tr(r.dimension)}<div className="faint text-[11.5px]">{tr(r.description)}</div></td>
                  <td className="text-[11.5px]">{tr(r.type.toUpperCase())}</td>
                  <td className="text-right num">{fx(r.weight, 0)}</td>
                  <td className="num">{r.na ? "N/A" : fx(r.score)}</td>
                  <td className="text-[12px] muted max-w-[260px]">{tr(r.evidence)}</td>
                  <td className="text-[11.5px] faint">{(r.all_judges || []).map((j: any) => `${j.judge} ${j.score === null ? "N/A" : fx(j.score)}·c${fx(j.confidence, 1)}`).join(" / ")}</td>
                </tr>
              ))}
            </tbody>
          </table>
          {a.failure_category && <div className="text-[12.5px] mt-2" style={{ color: "var(--bad)" }}>{tr(a.failure_category)}: {tr(a.failure_reason || "")}</div>}
          {a.review_reasons?.length > 0 && <div className="text-[12px] mt-1" style={{ color: "var(--warn)" }}>{tr("Routed to review: {r}", { r: a.review_reasons.map((x: string) => tr(x)).join(", ") })}</div>}
        </div>
      ))}
    </div>
  );
}
