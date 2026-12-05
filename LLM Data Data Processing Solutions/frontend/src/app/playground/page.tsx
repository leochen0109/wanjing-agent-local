"use client";
import Link from "next/link";
import React, { useEffect, useMemo, useState } from "react";
import { Agent, Card, ErrorBox, Icon, Json, Origin, PageHead, Score, Status, Toast, Verdict, Video } from "@/components/ui";
import { api, ago, fx, pct, secs, setQuery, useApi, useQuery, usd } from "@/lib/api";

const EXAMPLES: [string, string][] = [
  ["Beach demo", "Generate a 10-second cinematic video of a person running on a beach at sunset, with a 16:9 aspect ratio."],
  ["竖屏 + 字幕", "生成一段 8 秒的竖屏 9:16 短视频：一只小狗在公园草地上奔跑，写实风格，配上字幕。"],
  ["Product ad", "Make a 6-second 1:1 product video of a sneaker rotating on a white background, commercial style, 1080p."],
  ["Edge: 0.5 s", "Generate a 0.5-second cinematic video of a person running on a beach at sunset, 16:9."],
  ["Under-specified", "Make a video of a dog swimming."],
];

const STAGE_HINT = [
  "Structured goal, constraints, missing info", "Taxonomy node, difficulty, capabilities", "Independently checkable subtasks",
  "Weighted acceptance criteria (hard / soft)", "Mock and / or real agents run the task", "Videos, manifests, subtitles",
  "Rule + heuristic / VLM judges score every criterion", "Verdicts, failure reasons, next actions",
];

export default function Playground() {
  const q = useQuery();
  const runId = q.get("run");
  const agents = useApi<any[]>("/agents");
  const runs = useApi<any[]>("/playground/runs");
  const [text, setText] = useState(EXAMPLES[0][1]);
  const [sel, setSel] = useState<string[]>(["mock-video-agent@1.0", "mock-video-agent@2.0"]);
  const [useLlm, setUseLlm] = useState(true);
  const [err, setErr] = useState<Error>();
  const [busy, setBusy] = useState(false);
  const run = useApi<any>(runId ? `/playground/runs/${runId}` : null, (d) => (d && d.status !== "running" ? false : 700));

  useEffect(() => { if (run.data?.text) setText(run.data.text); }, [run.data?.text]);
  useEffect(() => { if (run.data && run.data.status !== "running") runs.reload(); }, [run.data?.status]); // eslint-disable-line

  async function start() {
    setErr(undefined); setBusy(true);
    try {
      const r = await api<{ id: string }>("/playground/runs", { body: { text, agents: sel, use_llm: useLlm } });
      setQuery({ run: r.id });
    } catch (e: any) { setErr(e); } finally { setBusy(false); }
  }

  const realAgent = agents.data?.find((a) => a.kind === "real");
  const running = run.data?.status === "running";

  return (
    <div className="fade-in">
      <PageHead title="Live Evaluation Playground" sub="Type a requirement and watch the whole pipeline run for real: parse → classify → decompose → rubric → execute → evaluate → report." />
      <div className="grid grid-cols-1 xl:grid-cols-[1fr_300px] gap-3">
        <Card>
          <textarea className="textarea text-[14.5px] leading-relaxed" rows={3} value={text} onChange={(e) => setText(e.target.value)} placeholder="Describe the video you want…" />
          <div className="flex flex-wrap gap-1.5 mt-2.5">
            {EXAMPLES.map(([l, t]) => (
              <button key={l} className="tag hover:border-[var(--line-strong)] cursor-pointer" onClick={() => setText(t)}>{l}</button>
            ))}
          </div>
          <div className="flex flex-wrap items-center gap-x-5 gap-y-2 mt-4 pt-3 border-t hair">
            <span className="text-[12px] faint">Agents</span>
            {(agents.data || []).map((a) => {
              const off = a.kind === "real" && !a.health?.ok;
              return (
                <label key={a.key} className={`flex items-center gap-2 text-[13px] ${off ? "opacity-50" : "cursor-pointer"}`} title={off ? `Real agent offline (${a.health?.error || ""}). Start 万镜 Agent first.` : a.description}>
                  <input type="checkbox" disabled={off} checked={sel.includes(a.key)} onChange={(e) => setSel(e.target.checked ? [...sel, a.key] : sel.filter((x) => x !== a.key))} />
                  <Agent label={a.label} keyName={a.key} />
                  <span className="faint text-[12px]">{a.key.replace("mock-video-agent@", "mock@").replace("wanjing-video-agent@", "万镜@")}</span>
                  <Origin o={a.kind === "real" ? "real" : "mock"} />
                </label>
              );
            })}
            <label className="flex items-center gap-2 text-[13px] cursor-pointer ml-auto" title="Refine the rule parser with Qwen when a DashScope key is configured">
              <input type="checkbox" checked={useLlm} onChange={(e) => setUseLlm(e.target.checked)} /> Qwen parser
            </label>
            <button className="btn btn-primary" disabled={busy || running || !text.trim() || !sel.length} onClick={start}>
              {busy || running ? <Icon k="run" className="spin" /> : "▶"} {running ? "Running…" : "Run evaluation"}
            </button>
          </div>
          {realAgent && sel.includes(realAgent.key) && (
            <div className="mt-3 text-[12.5px] rounded-lg px-3 py-2" style={{ background: "var(--warn-soft)", color: "var(--warn)" }}>
              The real agent calls paid DashScope models (Wan video, Qwen image / TTS) and usually takes 5–20 minutes. Its result is labelled REAL.
            </div>
          )}
          <ErrorBox error={err} />
        </Card>
        <Card title="Recent runs" pad={false}>
          <div className="max-h-[210px] overflow-auto scroll-thin py-1">
            {(runs.data || []).map((r) => (
              <button key={r.id} onClick={() => setQuery({ run: r.id })} className="w-full text-left px-4 py-2 hover:bg-[var(--panel-2)] flex items-center gap-2"
                style={r.id === runId ? { background: "var(--accent-soft)" } : undefined}>
                <span className="flex-1 min-w-0 truncate text-[12.5px]">{r.text}</span>
                <span className="faint text-[11px] whitespace-nowrap">{ago(r.created_at)}</span>
              </button>
            ))}
            {!runs.data?.length && <div className="faint text-[12.5px] px-4 py-3">No runs yet.</div>}
          </div>
        </Card>
      </div>

      {run.data && <RunView run={run.data} />}
      {!runId && <Intro />}
    </div>
  );
}

function Intro() {
  return (
    <div className="card mt-3 p-6">
      <div className="grid grid-cols-2 md:grid-cols-4 gap-4">
        {STAGE_HINT.map((h, i) => (
          <div key={i} className="flex gap-3">
            <div className="w-6 h-6 rounded-full grid place-items-center text-[11.5px] font-semibold num shrink-0" style={{ background: "var(--panel-2)", border: "1px solid var(--line)" }}>{i + 1}</div>
            <div><div className="text-[13px] font-medium">{["Requirement Parsing", "Taxonomy Classification", "Task Decomposition", "Rubric Generation", "Agent Execution", "Artifact Generation", "AI Evaluation", "Final Report"][i]}</div><div className="text-[12px] faint">{h}</div></div>
          </div>
        ))}
      </div>
    </div>
  );
}

function Stepper({ stages }: { stages: any[] }) {
  return (
    <div className="card p-3 mt-3 grid grid-cols-4 lg:grid-cols-8 gap-1.5">
      {stages.map((s, i) => {
        const st = s.status;
        const c = st === "done" ? "var(--good)" : st === "running" ? "var(--accent)" : st === "failed" ? "var(--bad)" : "var(--ink-3)";
        const dur = s.started && s.ended ? s.ended - s.started : null;
        return (
          <a key={i} href={`#stage-${i}`} className="rounded-lg px-2.5 py-2 transition-colors" style={{ background: st === "running" ? "var(--accent-soft)" : "transparent" }}>
            <div className="flex items-center gap-1.5 text-[11.5px] font-semibold" style={{ color: c }}>
              <Icon k={st === "done" ? "ok" : st === "running" ? "run" : st === "failed" ? "bad" : "idle"} size={12} className={st === "running" ? "spin" : ""} />
              {i + 1}
              {dur !== null && <span className="faint font-normal ml-auto num">{dur < 1 ? `${Math.round(dur * 1000)}ms` : `${dur.toFixed(1)}s`}</span>}
            </div>
            <div className="text-[12px] mt-0.5 leading-tight" style={{ color: st === "pending" ? "var(--ink-3)" : "var(--ink)" }}>{s.name}</div>
          </a>
        );
      })}
    </div>
  );
}

function RunView({ run }: { run: any }) {
  const st = run.stages;
  const o = (i: number) => st[i]?.output || {};
  const [toast, setToast] = useState<string>();
  return (
    <>
      <Stepper stages={st} />
      {run.status === "failed" && <div className="mt-3"><ErrorBox error={new Error(`Pipeline failed: ${run.error}`)} /></div>}
      <div className="grid grid-cols-1 xl:grid-cols-2 gap-3 mt-3">
        {st[0].status !== "pending" && <ParseCard i={0} o={o(0)} />}
        {st[1].status !== "pending" && <ClassCard o={o(1)} />}
        {st[2].status !== "pending" && <DecompCard o={o(2)} />}
        {st[3].status !== "pending" && <RubricCard o={o(3)} />}
      </div>
      {st[4].status !== "pending" && <ExecCard o={o(4)} arts={o(5).artifacts} evals={o(6).evaluations} />}
      {run.status === "done" && run.report && <ReportCard run={run} onToast={setToast} />}
      <Toast msg={toast} onDone={() => setToast(undefined)} />
    </>
  );
}

function StageCard({ i, title, children, right }: { i: number; title: string; children: React.ReactNode; right?: React.ReactNode }) {
  return (
    <section id={`stage-${i}`} className="card fade-in">
      <div className="card-h">
        <div className="card-t flex items-center gap-2"><span className="faint num font-normal">{i + 1}</span>{title}</div>
        {right}
      </div>
      <div className="p-4">{children}</div>
    </section>
  );
}

const FIELDS: [string, string][] = [["subject", "Subject"], ["setting", "Setting"], ["time_of_day", "Time"], ["action", "Action"], ["style", "Style"],
  ["duration_s", "Duration (s)"], ["aspect_ratio", "Aspect ratio"], ["resolution", "Resolution"], ["subtitles", "Subtitles"], ["narration", "Narration"], ["music", "Music"], ["operation", "Operation"]];

function ParseCard({ o }: { i: number; o: any }) {
  if (!o.parsed) return <StageCard i={0} title="Requirement Parsing"><div className="faint text-[13px] pulse">Parsing…</div></StageCard>;
  const p = o.parsed;
  return (
    <StageCard i={0} title="Requirement Parsing" right={<span className="tag mono">{o.parser}</span>}>
      <div className="text-[13.5px] font-medium">{o.intent}</div>
      <div className="text-[12px] faint mb-3">Scenario: {o.scenario}</div>
      <div className="grid grid-cols-2 sm:grid-cols-3 gap-2">
        {FIELDS.filter(([k]) => p[k] !== undefined && p[k] !== null && p[k] !== false && p[k] !== "").map(([k, l]) => (
          <div key={k} className="rounded-lg px-2.5 py-1.5" style={{ background: "var(--panel-2)", border: "1px solid var(--line)" }}>
            <div className="text-[11px] faint">{l}</div>
            <div className="text-[13px] font-medium truncate">{p[k] === true ? "yes" : String(p[k])}{k === "duration_s" && p.duration_approx ? " (approx.)" : ""}</div>
          </div>
        ))}
      </div>
      {(o.missing_info?.length > 0 || o.ambiguities?.length > 0) && (
        <div className="mt-3 space-y-1 text-[12.5px]">
          {o.missing_info?.length > 0 && <div style={{ color: "var(--warn)" }}><Icon k="warn" size={12} /> Missing: {o.missing_info.join(", ")} → the agent will use defaults; scored as N/A where not specified</div>}
          {o.ambiguities?.map((a: string) => <div key={a} style={{ color: "var(--warn)" }}><Icon k="warn" size={12} /> {a}</div>)}
        </div>
      )}
    </StageCard>
  );
}

function ClassCard({ o }: { o: any }) {
  if (!o.subcategory) return <StageCard i={1} title="Taxonomy Classification"><div className="faint text-[13px] pulse">Classifying…</div></StageCard>;
  const scores = Object.entries<number>(o.scores || {}).sort((a, b) => b[1] - a[1]).slice(0, 4);
  const max = Math.max(1, ...scores.map((s) => s[1]));
  return (
    <StageCard i={1} title="Taxonomy Classification" right={<span className="tag mono">{o.taxonomy_version}</span>}>
      <div className="flex items-center gap-2 text-[14px]">
        <span className="muted">{o.parent}</span><span className="faint">/</span><span className="font-semibold">{o.subcategory}</span>
        <span className="tag ml-2">difficulty: {o.difficulty}</span>
      </div>
      <div className="flex flex-wrap gap-1.5 mt-2">{o.capabilities?.map((c: string) => <span key={c} className="tag">{c}</span>)}</div>
      <div className="mt-3 space-y-1.5">
        {scores.map(([k, v]) => (
          <div key={k} className="flex items-center gap-2 text-[12px]">
            <span className="w-[170px] truncate muted">{k}</span>
            <span className="flex-1 h-1.5 rounded-full" style={{ background: "var(--line)" }}><span className="block h-full rounded-full" style={{ width: `${(v / max) * 100}%`, background: "var(--s1)" }} /></span>
            <span className="num faint w-8 text-right">{fx(v, 1)}</span>
          </div>
        ))}
      </div>
      <div className="text-[12px] faint mt-3">
        Task <Link className="underline" href={`/tasks/?id=${o.task_id}`}>{o.task_id}</Link>{o.reused_existing_task ? " (same fingerprint as an existing task, reused)" : " (new)"}
      </div>
    </StageCard>
  );
}

function DecompCard({ o }: { o: any }) {
  return (
    <StageCard i={2} title="Task Decomposition">
      {!o.subtasks ? <div className="faint text-[13px] pulse">Decomposing…</div> : (
        <ol className="space-y-1.5">
          {o.subtasks.map((s: any) => (
            <li key={s.id} className="flex items-center gap-2.5 text-[13px]">
              <span className="w-5 h-5 rounded-full grid place-items-center text-[11px] num shrink-0" style={{ background: "var(--panel-2)", border: "1px solid var(--line)" }}>{s.order}</span>
              <span className="flex-1">{s.description}</span>
              <span className="tag">{s.check_type === "rule" ? "rule check" : "visual check"}</span>
            </li>
          ))}
        </ol>
      )}
    </StageCard>
  );
}

function RubricCard({ o }: { o: any }) {
  const r = o.rubric;
  return (
    <StageCard i={3} title="Rubric Generation" right={r && <Link className="btn btn-sm" href={`/rubrics/?task=${r.task_id}`}>Edit rubric</Link>}>
      {!r ? <div className="faint text-[13px] pulse">Generating…</div> : (
        <>
          <div className="overflow-auto scroll-thin"><table className="tbl">
            <thead><tr><th>#</th><th>Criterion</th><th>Type</th><th className="text-right">Weight</th><th>Verified by</th></tr></thead>
            <tbody>
              {r.criteria.map((c: any) => (
                <tr key={c.id}>
                  <td className="faint num">{c.code}</td>
                  <td>{c.description}</td>
                  <td><span className="pill" style={c.type === "hard" ? { color: "var(--bad)", background: "var(--bad-soft)" } : { color: "var(--accent)", background: "var(--accent-soft)" }}>{c.type.toUpperCase()}</span></td>
                  <td className="text-right num">{fx(c.weight, 1)}</td>
                  <td className="mono text-[11.5px] faint">{c.verification}</td>
                </tr>
              ))}
            </tbody>
          </table></div>
          <div className="text-[12px] faint mt-2">
            v{r.version} · {r.generator} · Σ weight {fx(r.criteria.reduce((a: number, c: any) => a + c.weight, 0), 0)} · success = all HARD pass ∧ weighted score ≥ 0.70
          </div>
        </>
      )}
    </StageCard>
  );
}

function ExecCard({ o, arts, evals }: { o: any; arts?: any; evals?: any }) {
  const agents = Object.entries<any>(o.agents || {});
  return (
    <section id="stage-4" className="card mt-3 fade-in">
      <div className="card-h"><div className="card-t"><span className="faint num font-normal mr-2">5–7</span>Agent Execution · Artifacts · AI Evaluation</div></div>
      <div className={`p-4 grid gap-3 ${agents.length > 1 ? "md:grid-cols-2" : ""} ${agents.length > 2 ? "2xl:grid-cols-3" : ""}`}>
        {agents.map(([key, a]) => {
          const label = key.includes("@1.0") ? "V1" : key.includes("@2.0") ? "V2" : key.includes("@2.1") ? "V3" : "REAL";
          const vid = (arts?.[key] || []).find((x: any) => x.kind === "video");
          const ev = evals?.[key];
          return (
            <div key={key} className="rounded-xl border hair p-3" style={{ background: "var(--panel-2)" }}>
              <div className="flex items-center gap-2 mb-2">
                <Agent label={label} keyName={key} />
                <span className="faint text-[12px] mono">{key}</span>
                <span className="ml-auto"><Status s={a.status} /></span>
              </div>
              {vid ? <Video artifact={vid} /> : (
                <div className="rounded-lg aspect-video grid place-items-center text-[12px] faint" style={{ border: "1px dashed var(--line-strong)" }}>
                  {a.status === "running" ? <span className="pulse">rendering…</span> : a.status === "failed" ? "no artifact (execution failed)" : "waiting"}
                </div>
              )}
              {vid && <div className="text-[11.5px] faint mt-1.5 num">{vid.width}×{vid.height} · {secs(vid.duration_s)} · {vid.has_audio ? "audio" : "no audio"} · {(vid.bytes / 1024).toFixed(0)} KB</div>}
              <div className="mono text-[11px] leading-[1.6] mt-2 max-h-[96px] overflow-auto scroll-thin muted">
                {(a.events || []).map((e: string, i: number) => <div key={i} className="truncate">{e}</div>)}
              </div>
              {ev && <EvalTable ev={ev} />}
              {a.execution_id && <Link className="btn btn-sm mt-2" href={`/executions/?id=${a.execution_id}`}>Open trace →</Link>}
            </div>
          );
        })}
      </div>
    </section>
  );
}

function EvalTable({ ev }: { ev: any }) {
  return (
    <div className="mt-3 fade-in">
      <div className="flex items-center gap-2 mb-1.5">
        <Verdict success={ev.success} verdict={ev.verdict} />
        <Score v={ev.weighted_score} />
        <span className="faint text-[11.5px] ml-auto">confidence {fx(ev.confidence)}</span>
      </div>
      <table className="w-full text-[12px]">
        <tbody>
          {ev.results.map((r: any) => (
            <tr key={r.code} className="border-t hair" title={r.evidence}>
              <td className="py-1 pr-2 w-6"><Icon k={r.na ? "idle" : r.passed ? "ok" : "bad"} size={12} className={r.na ? "faint" : ""} /></td>
              <td className="py-1 pr-2">{r.dimension}{r.type === "hard" && <span className="faint text-[10.5px] ml-1">HARD</span>}</td>
              <td className="py-1 pr-2 faint truncate max-w-[180px]">{r.evidence}</td>
              <td className="py-1 text-right num">{r.na ? "N/A" : fx(r.score)}</td>
            </tr>
          ))}
        </tbody>
      </table>
      {ev.failure_category && <div className="text-[12px] mt-1.5" style={{ color: "var(--bad)" }}>{ev.failure_category}: {ev.failure_reason}</div>}
    </div>
  );
}

function ReportCard({ run, onToast }: { run: any; onToast: (m: string) => void }) {
  const rep = run.report;
  const [adding, setAdding] = useState(false);
  const best = rep.agents.find((a: any) => a.key === rep.best);
  async function add() {
    setAdding(true);
    try {
      const r = await api(`/playground/runs/${run.id}/add-to-dataset`, { body: { dataset: "Playground additions" } });
      onToast(r.already_present ? "Task is already in the latest version." : `Added to “Playground additions” v${r.version} (${r.split} split).`);
    } catch (e: any) { onToast(e.message); } finally { setAdding(false); }
  }
  return (
    <section id="stage-7" className="card mt-3 fade-in">
      <div className="card-h">
        <div className="card-t"><span className="faint num font-normal mr-2">8</span>Final Report</div>
        <div className="flex gap-2">
          <Link className="btn btn-sm" href={`/tasks/?id=${rep.task_id}`}>Task</Link>
          <button className="btn btn-sm btn-primary" disabled={adding} onClick={add}>＋ Add task to dataset</button>
        </div>
      </div>
      <div className="p-4">
        <div className="overflow-auto scroll-thin"><table className="tbl">
          <thead><tr><th>Agent</th><th>Data</th><th>Verdict</th><th>Quality</th><th>Hard constraints</th><th>Failure</th><th className="text-right">Latency</th><th className="text-right">Cost</th><th>Review</th><th></th></tr></thead>
          <tbody>
            {rep.agents.map((a: any) => (
              <tr key={a.execution_id}>
                <td><Agent label={a.label} keyName={a.key} /></td>
                <td><Origin o={a.origin} /></td>
                <td><Verdict success={a.success} verdict={a.verdict} /></td>
                <td><Score v={a.score} /></td>
                <td>{a.hard_pass ? <span style={{ color: "var(--good)" }}>all pass</span> : <span style={{ color: "var(--bad)" }}>violated</span>}</td>
                <td className="text-[12.5px] max-w-[300px]">{a.failure_category ? <><b className="font-semibold">{a.failure_category}</b><div className="faint">{a.failure_reason}</div></> : <span className="faint">–</span>}</td>
                <td className="text-right num">{secs(a.latency_s)}</td>
                <td className="text-right num">{usd(a.cost_usd)}</td>
                <td>{a.review_reasons?.length ? <Link href={`/reviews/?id=${a.execution_id}`} className="tag" style={{ color: "var(--warn)" }}>{a.review_reasons.join(", ")}</Link> : <span className="faint">–</span>}</td>
                <td><Link className="btn btn-sm" href={`/executions/?id=${a.execution_id}`}>Trace</Link></td>
              </tr>
            ))}
          </tbody>
        </table></div>
        {best && (
          <div className="mt-3 text-[13px] rounded-lg px-3 py-2.5" style={{ background: "var(--panel-2)", border: "1px solid var(--line)" }}>
            Best: <b className="font-semibold">{best.label}</b> ({pct(best.score, 0)} quality{best.success ? ", all hard constraints met" : ", still failing"}).
            {rep.agents.some((a: any) => !a.success) && <> Next: <Link className="underline" href="/failures/">failure analysis</Link> → <Link className="underline" href="/improvements/">improvement tracker</Link>.</>}
          </div>
        )}
      </div>
    </section>
  );
}
