"use client";
import Link from "next/link";
import { useRouter } from "next/navigation";
import React, { useState } from "react";
import { Agent, Card, Empty, ErrorBox, Icon, KV, Loading, Origin, PageHead, Score, Status, Toast, Verdict } from "@/components/ui";
import { api, ago, fx, setQuery, short, useApi, useQuery } from "@/lib/api";

export default function Tasks() {
  const q = useQuery();
  if (!q.ready) return <Loading />;
  return q.get("id") ? <TaskDetail id={q.get("id")!} /> : <TaskList q={q} />;
}

function TaskList({ q }: { q: URLSearchParams }) {
  const router = useRouter();
  const params = new URLSearchParams();
  for (const k of ["category", "difficulty", "origin", "q", "requirement_id"]) if (q.get(k)) params.set(k, q.get(k)!);
  const { data, error } = useApi<any[]>(`/tasks?${params}`);
  const tax = useApi<any[]>("/taxonomy");
  const [search, setSearch] = useState(q.get("q") || "");
  const f = (k: string, v: string) => setQuery({ [k]: v || null }, true);
  const leaves = (tax.data || []).filter((n) => n.level === 2);
  return (
    <div className="fade-in">
      <PageHead title="Task Explorer" sub="Structured, versioned evaluation tasks with provenance. Hidden test samples are masked here." right={<Link className="btn btn-primary" href="/requirements/">＋ New requirement</Link>} />
      <div className="flex flex-wrap gap-2 mb-3">
        <form onSubmit={(e) => { e.preventDefault(); f("q", search); }} className="flex gap-2">
          <input className="input w-[260px]" placeholder="Search title or prompt…" value={search} onChange={(e) => setSearch(e.target.value)} />
        </form>
        <select className="select w-auto" value={q.get("category") || ""} onChange={(e) => f("category", e.target.value)}>
          <option value="">All categories</option>
          {leaves.map((n) => <option key={n.id}>{n.name}</option>)}
        </select>
        <select className="select w-auto" value={q.get("difficulty") || ""} onChange={(e) => f("difficulty", e.target.value)}>
          <option value="">Any difficulty</option>{["easy", "medium", "hard"].map((x) => <option key={x}>{x}</option>)}
        </select>
        <select className="select w-auto" value={q.get("origin") || ""} onChange={(e) => f("origin", e.target.value)}>
          <option value="">Any source</option>{["real", "expert", "synthetic", "edge_case"].map((x) => <option key={x}>{x}</option>)}
        </select>
        {q.get("requirement_id") && <button className="tag" onClick={() => f("requirement_id", "")}>requirement {q.get("requirement_id")!.slice(-6)} ✕</button>}
        <span className="ml-auto faint text-[12.5px] self-center">{data?.length ?? 0} tasks</span>
      </div>
      <ErrorBox error={error} />
      <div className="card overflow-auto scroll-thin max-h-[calc(100vh-190px)]">
        {!data ? <Loading /> : !data.length ? <Empty>No tasks match.</Empty> : (
          <table className="tbl">
            <thead><tr><th>Task</th><th>Category</th><th>Difficulty</th><th>Source</th><th>Method</th><th>Constraints</th><th className="text-right">Runs</th><th>Created</th></tr></thead>
            <tbody>
              {data.map((t) => (
                <tr key={t.id} className={t.hidden ? "" : "click"} onClick={() => !t.hidden && router.push(`/tasks/?id=${t.id}`)}>
                  <td className="max-w-[420px]"><div className="truncate" title={t.title}>{t.title}</div><div className="faint text-[11.5px] truncate">{t.prompt}</div></td>
                  <td className="text-[12.5px]"><span className="faint">{t.parent_category} /</span> {t.subcategory}</td>
                  <td><span className="tag">{t.difficulty}</span></td>
                  <td><Origin o={t.origin} /></td>
                  <td className="faint text-[12px] mono">{t.generation_method}</td>
                  <td className="text-[12px] mono muted">{Object.entries(t.constraints || {}).map(([k, v]) => `${k.replace("_s", "")}=${v}`).join(" ")}</td>
                  <td className="text-right num">{t.executions}</td>
                  <td className="faint text-[12px]">{ago(t.created_at)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>
    </div>
  );
}

function TaskDetail({ id }: { id: string }) {
  const { data: t, error, reload } = useApi<any>(`/tasks/${id}`);
  const agents = useApi<any[]>("/agents");
  const [busy, setBusy] = useState<string>();
  const [toast, setToast] = useState<string>();
  if (error) return <><Link href="/tasks/" className="muted text-[12.5px]">← Tasks</Link><ErrorBox error={error} /></>;
  if (!t) return <Loading />;
  async function run(key: string) {
    setBusy(key);
    try {
      const r = await api(`/tasks/${id}/execute`, { body: { agent: key } });
      setToast(r.async ? "Real execution started in the background; it will appear below when done." : "Executed and evaluated.");
      reload();
    } catch (e: any) { setToast(e.message); } finally { setBusy(undefined); }
  }
  const p = t.input_requirements?.parsed || {};
  return (
    <div className="fade-in">
      <div className="text-[12.5px] mb-1"><Link href="/tasks/" className="muted hover:underline">Tasks</Link><span className="faint"> / {t.id}</span></div>
      <PageHead title={t.title} sub={<span className="flex flex-wrap gap-2 items-center"><Origin o={t.origin} /><span className="tag">{t.parent_category} / {t.subcategory}</span><span className="tag">{t.difficulty}</span><span className="tag">{t.scenario}</span><span className="tag mono">{t.generation_method}</span></span>}
        right={<>
          {(agents.data || []).map((a) => (
            <button key={a.key} className="btn" disabled={!!busy || (a.kind === "real" && !a.health?.ok)} onClick={() => run(a.key)} title={a.kind === "real" && !a.health?.ok ? "real agent offline" : `Run ${a.key}`}>
              {busy === a.key ? <Icon k="run" className="spin" /> : "▶"} <Agent label={a.label} />
            </button>
          ))}
        </>} />
      <div className="grid grid-cols-1 xl:grid-cols-3 gap-3">
        <Card title="Requirement & provenance" className="xl:col-span-2">
          <div className="text-[14px] rounded-lg p-3 mb-3" style={{ background: "var(--panel-2)", border: "1px solid var(--line)" }}>{t.prompt}</div>
          <KV rows={[
            ["Original requirement", <span key="r">{t.requirement.text} <Origin o={t.requirement.origin} /></span>],
            ["Parser", <span key="p" className="mono text-[12px]">{t.requirement.parser_version}</span>],
            ["Provenance", <code key="v" className="text-[12px]">{JSON.stringify({ ...t.requirement.provenance, ...(t.input_requirements?.provenance || {}) })}</code>],
            ["Constraints", <code key="c" className="text-[12px]">{JSON.stringify(t.constraints)}</code>],
            ["Deliverables", <code key="d" className="text-[12px]">{JSON.stringify(t.expected_deliverables)}</code>],
            ["Capabilities", (t.required_capabilities || []).join(", ")],
            ["Fingerprint", <span key="f" className="mono text-[12px]">{t.fingerprint.slice(0, 16)} · group {t.group_key}</span>],
            ["Missing info", t.requirement.missing_info?.join(", ") || "none"],
          ]} />
        </Card>
        <Card title="Parsed slots">
          <div className="grid grid-cols-2 gap-1.5">
            {Object.entries(p).filter(([k, v]) => !["intent", "subjects"].includes(k) && v !== false && v !== null && v !== "").map(([k, v]) => (
              <div key={k} className="rounded-md px-2 py-1" style={{ background: "var(--panel-2)" }}><div className="text-[10.5px] faint">{k}</div><div className="text-[12.5px] truncate">{String(v)}</div></div>
            ))}
          </div>
        </Card>
        <Card title="Subtasks" sub="decomp-v1">
          <ol className="space-y-1.5 text-[13px]">
            {t.subtasks.map((s: any) => <li key={s.id} className="flex gap-2"><span className="faint num w-4">{s.order}</span><span className="flex-1">{s.description}</span><span className="tag">{s.check_type}</span></li>)}
          </ol>
        </Card>
        <Card title={`Rubric v${t.rubric?.version ?? ""}`} sub={t.rubric ? `${t.rubric.generator} · ${t.rubric.status}` : ""} className="xl:col-span-2" right={<Link className="btn btn-sm" href={`/rubrics/?task=${t.id}`}>Open editor</Link>}>
          {t.rubric && (
            <div className="flex flex-wrap gap-1.5">
              {t.rubric.criteria.map((c: any) => (
                <span key={c.id} className="tag" style={c.type === "hard" ? { color: "var(--bad)" } : undefined}>{c.code} {c.dimension} · {fx(c.weight, 0)}</span>
              ))}
            </div>
          )}
        </Card>
        <Card title="Executions" sub="All runs of this task, newest first" className="xl:col-span-3" pad={false}>
          {!t.executions.length ? <Empty>Not executed yet. Use the run buttons above.</Empty> : (
            <table className="tbl mt-2">
              <thead><tr><th>Execution</th><th>Agent</th><th>Mode</th><th>Context</th><th>Status</th><th>Verdict</th><th>Score</th><th>Failure</th><th>When</th></tr></thead>
              <tbody>
                {t.executions.map((e: any) => (
                  <tr key={e.id} className="click" onClick={() => (window.location.href = `/executions/?id=${e.id}`)}>
                    <td className="mono text-[11.5px] faint">{short(e.id)}</td><td><Agent label={e.agent} /></td><td><Origin o={e.mode === "real" ? "real" : "mock"} /></td>
                    <td className="faint text-[12px]">{e.context}</td><td><Status s={e.status} /></td>
                    <td><Verdict success={e.final?.success} verdict={e.final?.verdict} /></td><td><Score v={e.final?.weighted_score} /></td>
                    <td className="text-[12.5px] muted">{e.final && !e.final.success ? e.final.failure_category : "–"}</td><td className="faint text-[12px]">{ago(e.created_at)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </Card>
      </div>
      <Toast msg={toast} onDone={() => setToast(undefined)} />
    </div>
  );
}
