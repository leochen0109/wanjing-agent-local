"use client";
import Link from "next/link";
import { useRouter } from "next/navigation";
import React, { useState } from "react";
import { Agent, Card, Empty, ErrorBox, Icon, KV, Loading, Origin, PageHead, Score, Status, Toast, Verdict } from "@/components/ui";
import { api, ago, fx, setQuery, short, useApi, useQuery } from "@/lib/api";
import { maskText, useT } from "@/lib/i18n";

export default function Tasks() {
  const q = useQuery();
  if (!q.ready) return <Loading />;
  return q.get("id") ? <TaskDetail id={q.get("id")!} /> : <TaskList q={q} />;
}

function TaskList({ q }: { q: URLSearchParams }) {
  const tr = useT();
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
      <PageHead title={tr("Task Explorer")} sub={tr("Structured, versioned evaluation tasks with provenance. Hidden test samples are masked here.")} right={<Link className="btn btn-primary" href="/requirements/">{tr("＋ New requirement")}</Link>} />
      <div className="flex flex-wrap gap-2 mb-3">
        <form onSubmit={(e) => { e.preventDefault(); f("q", search); }} className="flex gap-2">
          <input className="input w-[260px]" placeholder={tr("Search title or prompt…")} value={search} onChange={(e) => setSearch(e.target.value)} />
        </form>
        <select className="select w-auto" value={q.get("category") || ""} onChange={(e) => f("category", e.target.value)}>
          <option value="">{tr("All categories")}</option>
          {leaves.map((n) => <option key={n.id} value={n.name}>{tr(n.name)}</option>)}
        </select>
        <select className="select w-auto" value={q.get("difficulty") || ""} onChange={(e) => f("difficulty", e.target.value)}>
          <option value="">{tr("Any difficulty")}</option>{["easy", "medium", "hard"].map((x) => <option key={x} value={x}>{tr(x)}</option>)}
        </select>
        <select className="select w-auto" value={q.get("origin") || ""} onChange={(e) => f("origin", e.target.value)}>
          <option value="">{tr("Any source")}</option>{["real", "expert", "synthetic", "edge_case"].map((x) => <option key={x} value={x}>{tr(x)}</option>)}
        </select>
        {q.get("requirement_id") && <button className="tag" onClick={() => f("requirement_id", "")}>{tr("requirement {id} ✕", { id: q.get("requirement_id")!.slice(-6) })}</button>}
        <span className="ml-auto faint text-[12.5px] self-center">{tr("{n} tasks", { n: data?.length ?? 0 })}</span>
      </div>
      <ErrorBox error={error} />
      <div className="card overflow-auto scroll-thin max-h-[calc(100vh-190px)]">
        {!data ? <Loading /> : !data.length ? <Empty>{tr("No tasks match.")}</Empty> : (
          <table className="tbl">
            <thead><tr><th>{tr("Task")}</th><th>{tr("Category")}</th><th>{tr("Difficulty")}</th><th>{tr("Source")}</th><th>{tr("Method")}</th><th>{tr("Constraints")}</th><th className="text-right">{tr("Runs")}</th><th>{tr("Created")}</th></tr></thead>
            <tbody>
              {data.map((t) => (
                <tr key={t.id} className={t.hidden ? "" : "click"} onClick={() => !t.hidden && router.push(`/tasks/?id=${t.id}`)}>
                  <td className="max-w-[420px]"><div className="truncate" title={t.title}>{t.status && t.status !== "published" && <span className="mr-1.5"><Status s={t.status} /></span>}{maskText(t.title)}</div><div className="faint text-[11.5px] truncate">{t.prompt}</div></td>
                  <td className="text-[12.5px]"><span className="faint">{tr(t.parent_category)} /</span> {tr(t.subcategory)}</td>
                  <td><span className="tag">{tr(t.difficulty)}</span></td>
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
  const tr = useT();
  const { data: t, error, reload } = useApi<any>(`/tasks/${id}`);
  const agents = useApi<any[]>("/agents");
  const [busy, setBusy] = useState<string>();
  const [toast, setToast] = useState<string>();
  if (error) return <><Link href="/tasks/" className="muted text-[12.5px]">{tr("← Tasks")}</Link><ErrorBox error={error} /></>;
  if (!t) return <Loading />;
  async function setStatus(status: string) {
    try { await api(`/tasks/${id}`, { method: "PATCH", body: { status } }); reload(); } catch (e: any) { setToast(e.message); }
  }
  async function run(key: string) {
    if (agents.data?.find((a) => a.key === key)?.kind === "real" && !confirm(tr("Start a paid run of the real agent? It is cancelled if the estimated cost passes the cap."))) return;
    setBusy(key);
    try {
      const r = await api(`/tasks/${id}/execute`, { body: { agent: key } });
      setToast(tr(r.async ? "Real execution started in the background; it will appear below when done." : "Executed and evaluated."));
      reload();
    } catch (e: any) { setToast(e.message); } finally { setBusy(undefined); }
  }
  const p = t.input_requirements?.parsed || {};
  return (
    <div className="fade-in">
      <div className="text-[12.5px] mb-1"><Link href="/tasks/" className="muted hover:underline">{tr("Tasks")}</Link><span className="faint"> / {t.id}</span></div>
      <PageHead title={t.title} sub={<span className="flex flex-wrap gap-2 items-center"><Origin o={t.origin} /><span className="tag">{tr(t.parent_category)} / {tr(t.subcategory)}</span><span className="tag">{tr(t.difficulty)}</span><span className="tag">{tr(t.scenario)}</span><span className="tag mono">{t.generation_method}</span></span>}
        right={<>
          {t.status !== "published" && <>
            <Status s={t.status} />
            <button className="btn btn-sm btn-primary" onClick={() => setStatus("published")}>{tr("Publish task")}</button>
            {t.status !== "rejected" && <button className="btn btn-sm" onClick={() => setStatus("rejected")}>{tr("Reject task")}</button>}
          </>}
          {(agents.data || []).filter((a) => a.selectable).map((a) => (
            <button key={a.key} className="btn" disabled={!!busy || (a.kind === "real" && !a.health?.ok)} onClick={() => run(a.key)} title={a.kind === "real" && !a.health?.ok ? tr("real agent offline") : tr("Run {k}", { k: a.key })}>
              {busy === a.key ? <Icon k="run" className="spin" /> : "▶"} <Agent label={a.label} />
            </button>
          ))}
        </>} />
      <div className="grid grid-cols-1 xl:grid-cols-3 gap-3">
        <Card title={tr("Requirement & provenance")} className="xl:col-span-2">
          <div className="text-[14px] rounded-lg p-3 mb-3" style={{ background: "var(--panel-2)", border: "1px solid var(--line)" }}>{t.prompt}</div>
          <KV rows={[
            ["Original requirement", <span key="r">{t.requirement.text} <Origin o={t.requirement.origin} /></span>],
            ["Parser", <span key="p" className="mono text-[12px]">{t.requirement.parser_version}</span>],
            ["Provenance", <code key="v" className="text-[12px]">{JSON.stringify({ ...t.requirement.provenance, ...(t.input_requirements?.provenance || {}) })}</code>],
            ["Constraints", <code key="c" className="text-[12px]">{JSON.stringify(t.constraints)}</code>],
            ["Deliverables", <code key="d" className="text-[12px]">{JSON.stringify(t.expected_deliverables)}</code>],
            ["Capabilities", (t.required_capabilities || []).join(", ")],
            ["Fingerprint", <span key="f" className="mono text-[12px]">{t.fingerprint.slice(0, 16)} · group {t.group_key}</span>],
            ["Missing info", t.requirement.missing_info?.join(", ") || tr("none")],
          ]} />
        </Card>
        <Card title={tr("Parsed slots")}>
          <div className="grid grid-cols-2 gap-1.5">
            {Object.entries(p).filter(([k, v]) => !["intent", "subjects"].includes(k) && v !== false && v !== null && v !== "").map(([k, v]) => (
              <div key={k} className="rounded-md px-2 py-1" style={{ background: "var(--panel-2)" }}><div className="text-[10.5px] faint">{k}</div><div className="text-[12.5px] truncate">{String(v)}</div></div>
            ))}
          </div>
        </Card>
        <Card title={tr("Subtasks")} sub="decomp-v1">
          <ol className="space-y-1.5 text-[13px]">
            {t.subtasks.map((s: any) => <li key={s.id} className="flex gap-2"><span className="faint num w-4">{s.order}</span><span className="flex-1">{tr(s.description)}</span><span className="tag">{tr(s.check_type === "rule" ? "rule check" : "visual check")}</span></li>)}
          </ol>
        </Card>
        <Card title={tr("Rubric v{v}", { v: t.rubric?.version ?? "" })} sub={t.rubric ? `${t.rubric.generator} · ${tr(t.rubric.status)}` : ""} className="xl:col-span-2" right={<Link className="btn btn-sm" href={`/rubrics/?task=${t.id}`}>{tr("Open editor")}</Link>}>
          {t.rubric && (
            <div className="flex flex-wrap gap-1.5">
              {t.rubric.criteria.map((c: any) => (
                <span key={c.id} className="tag" style={c.type === "hard" ? { color: "var(--bad)" } : undefined}>{c.code} {tr(c.dimension)} · {fx(c.weight, 0)}</span>
              ))}
            </div>
          )}
        </Card>
        <Card title={tr("Executions")} sub={tr("All runs of this task, newest first")} className="xl:col-span-3" pad={false}>
          {!t.executions.length ? <Empty>{tr("Not executed yet. Use the run buttons above.")}</Empty> : (
            <table className="tbl mt-2">
              <thead><tr><th>{tr("Execution")}</th><th>{tr("Agent")}</th><th>{tr("Mode")}</th><th>{tr("Context")}</th><th>{tr("Status")}</th><th>{tr("Verdict")}</th><th>{tr("Score")}</th><th>{tr("Failure")}</th><th>{tr("When")}</th></tr></thead>
              <tbody>
                {t.executions.map((e: any) => (
                  <tr key={e.id} className="click" onClick={() => (window.location.href = `/executions/?id=${e.id}`)}>
                    <td className="mono text-[11.5px] faint">{short(e.id)}</td><td><Agent label={e.agent} /></td><td><Origin o={e.mode === "real" ? "real" : "mock"} /></td>
                    <td className="faint text-[12px]">{tr(e.context)}</td><td><Status s={e.status} /></td>
                    <td><Verdict success={e.final?.success} verdict={e.final?.verdict} /></td><td><Score v={e.final?.weighted_score} /></td>
                    <td className="text-[12.5px] muted">{e.final && !e.final.success ? tr(e.final.failure_category || "Unclassified") : "–"}</td><td className="faint text-[12px]">{ago(e.created_at)}</td>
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
