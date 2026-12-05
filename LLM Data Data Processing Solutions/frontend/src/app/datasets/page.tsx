"use client";
import Link from "next/link";
import { useRouter } from "next/navigation";
import React, { useEffect, useState } from "react";
import { Chart, base } from "@/components/Chart";
import { Agent, Card, Empty, ErrorBox, Field, Icon, KV, Loading, Origin, PageHead, Status, Toast } from "@/components/ui";
import { api, setQuery, short, useApi, useQuery, when } from "@/lib/api";
import { maskText, useT } from "@/lib/i18n";

export default function Datasets() {
  const tr = useT();
  const q = useQuery();
  const vid = q.get("v");
  const list = useApi<any[]>("/datasets");
  const [creating, setCreating] = useState(false);
  useEffect(() => {
    if (q.ready && !vid && list.data?.length && !creating) {
      const vs = list.data[0].versions;
      if (vs.length) setQuery({ v: vs[vs.length - 1].id }, true);
    }
  }, [vid, list.data, creating, q.ready]);
  return (
    <div className="fade-in">
      <PageHead title={tr("Dataset Manager")} sub={tr("Versioned evaluation sets with leakage-safe dev / val / hidden splits. Published versions are immutable; freezing needs an approver.")}
        right={<button className="btn btn-primary" onClick={() => { setCreating(true); setQuery({ v: null }); }}>{tr("＋ New dataset")}</button>} />
      <div className="grid grid-cols-1 lg:grid-cols-[280px_1fr] gap-3 items-start">
        <Card pad={false} title={tr("Datasets")}>
          <div className="py-1 mt-1">
            {(list.data || []).map((d) => (
              <div key={d.id} className="px-2 pb-2">
                <div className="px-2 pt-2 text-[13px] font-semibold">{d.name}</div>
                <div className="px-2 text-[11.5px] faint mb-1 line-clamp-2">{d.purpose}</div>
                {d.versions.map((v: any) => (
                  <button key={v.id} onClick={() => { setCreating(false); setQuery({ v: v.id }); }} className="w-full flex items-center gap-2 px-2 py-1.5 rounded-md text-[12.5px] hover:bg-[var(--panel-2)]"
                    style={v.id === vid ? { background: "var(--accent-soft)" } : undefined}>
                    <span className="font-medium">v{v.version}</span><Status s={v.status} />
                    <span className="ml-auto flex flex-col items-end">
                      <span className="faint num whitespace-nowrap">{tr("{n} samples", { n: v.sample_count })}</span>
                      {v.hidden_gate && !v.hidden_gate.ok && <span className="text-[11px] whitespace-nowrap" style={{ color: "var(--warn)" }}>{tr("hidden set too small")}</span>}
                    </span>
                  </button>
                ))}
              </div>
            ))}
            {list.data && !list.data.length && <Empty>{tr("No datasets.")}</Empty>}
          </div>
        </Card>
        {creating ? <NewDataset onDone={(v) => { setCreating(false); list.reload(); setQuery({ v }); }} /> : vid ? <Version id={vid} onChange={() => list.reload()} /> : <Card><Empty>{tr("Select a version.")}</Empty></Card>}
      </div>
    </div>
  );
}

function Version({ id, onChange }: { id: string; onChange: () => void }) {
  const tr = useT();
  const router = useRouter();
  const { data: v, error, reload } = useApi<any>(`/dataset-versions/${id}`);
  const [blocked, setBlocked] = useState<any>();
  const [hiddenList, setHiddenList] = useState<any[]>();
  const [adding, setAdding] = useState(false);
  const agents = useApi<any[]>("/agents");
  const [approver, setApprover] = useState("");
  const [agent, setAgent] = useState("mock-video-agent@2.0");
  const [toast, setToast] = useState<string>();
  const [err, setErr] = useState<Error>();
  useEffect(() => { setBlocked(undefined); setHiddenList(undefined); setAdding(false); setErr(undefined); }, [id]);
  if (error) return <ErrorBox error={error} />;
  if (!v) return <Card><Loading /></Card>;
  const c = v.checks || {};
  const dist = c.distribution || {};
  const gate = v.hidden_gate || { ok: true, need_more: 0 };
  const act = async (fn: () => Promise<any>, msg: string) => {
    setErr(undefined); setBlocked(undefined);
    try { await fn(); setToast(tr(msg)); reload(); onChange(); }
    catch (e: any) { if (e.detail?.problems) setBlocked(e.detail); else setErr(e); }
  };
  async function prepare() {
    setErr(undefined);
    try { setHiddenList((await api(`/dataset-versions/${id}/hidden-review/prepare`, { body: {} })).samples); }
    catch (e: any) { setErr(e); }
  }
  async function bench() {
    setErr(undefined);
    try {
      const a = agents.data?.find((x) => x.key === agent);
      const body: any = { dataset_version_id: v.id, agent };
      if (a?.kind === "real") {
        const est = await api(`/benchmarks/estimate?dataset_version_id=${v.id}&agent=${encodeURIComponent(agent)}`);
        if (!confirm(tr("Run the REAL agent? {new} new run(s) out of {n} samples, about {s} s of video. Estimated cost {t} USD (at most {m} USD with the per-run cap of {c} USD). This calls paid APIs.",
          { new: est.new_executions, n: est.samples, s: est.video_seconds, t: est.total_usd, m: est.max_usd, c: est.cap_per_execution_usd }))) return;
        body.confirm_real = true;
      }
      const r = await api("/benchmarks", { body });
      router.push(`/benchmarks/?id=${r.id}`);
    } catch (e: any) { setErr(e); }
  }
  return (
    <div className="space-y-3 min-w-0">
      <Card title={<span className="flex items-center gap-2">{v.dataset.name} · v{v.version} <Status s={v.status} /></span>}
        sub={tr("{c} · split {s} · rubric {r} · {t}", { c: v.changelog, s: v.split_policy, r: v.rubric_version, t: when(v.created_at) }) + (v.frozen_by ? tr(" · frozen by {f}", { f: v.frozen_by }) : "")}
        right={<div className="flex flex-wrap gap-2 items-center justify-end">
          <button className="btn btn-sm" onClick={() => setAdding(!adding)}>{tr("New version from this one")}</button>
          {v.status === "draft" && <button className="btn btn-sm btn-primary" onClick={() => act(() => api(`/dataset-versions/${id}/publish`, { body: {} }), "Published. This version is now immutable.")}>{tr("Publish")}</button>}
          {v.status !== "draft" && (
            <>
              <input className="input h-[26px] text-[12px]" style={{ width: 130 }} placeholder={tr("approver")} value={approver} onChange={(e) => setApprover(e.target.value)} />
              <button className="btn btn-sm" disabled={!approver.trim()} onClick={() => act(() => api(`/dataset-versions/${id}/freeze`, { body: { approver, unfreeze: v.status === "frozen" } }), v.status === "frozen" ? "Unfrozen." : "Frozen as regression baseline.")}>
                {tr(v.status === "frozen" ? "Unfreeze" : "Freeze")}
              </button>
            </>
          )}
        </div>}>
        <div className="grid grid-cols-2 md:grid-cols-4 gap-3">
          <Check ok={c.leaking_groups === 0} label={tr("Split leakage")} value={tr("{n} groups", { n: c.leaking_groups ?? "–" })} hint={tr("near-duplicates (3-gram Jaccard ≥ 0.6) share one split")} />
          <Check ok={c.duplicates === 0} label={tr("Duplicates")} value={`${c.duplicates ?? "–"}`} hint={tr("by text fingerprint")} />
          <Check ok label={tr("Leakage groups")} value={`${c.groups ?? "–"}`} hint={tr("requirement families")} />
          <Check ok={gate.ok} label={tr("Hidden test")} value={tr("{n} samples", { n: gate.hidden ?? dist.split?.hidden ?? 0 })}
            hint={gate.ok ? tr("content is shown only in hidden review") : tr("hidden set too small: {k} more needed (at least {m} and {p}% of the set)", { k: gate.need_more, m: gate.min, p: Math.round((gate.min_fraction || 0) * 100) })} />
        </div>
        <ErrorBox error={err} />
        {blocked && (
          <div className="mt-3 rounded-lg p-3 text-[12.5px]" style={{ background: "var(--bad-soft)", color: "var(--bad)" }}>
            <div className="font-semibold">{tr("Freeze blocked")}</div>
            {blocked.gate && !blocked.gate.ok && <div>{tr("hidden set too small: {k} more needed (at least {m} and {p}% of the set)", { k: blocked.gate.need_more, m: blocked.gate.min, p: Math.round(blocked.gate.min_fraction * 100) })}</div>}
            <HiddenSamples rows={(blocked.problems || []).filter((p: any) => typeof p === "object")} />
          </div>
        )}
        {v.status !== "draft" && (
          <div className="mt-3 pt-3 border-t hair">
            <div className="flex flex-wrap items-center gap-2">
              <button className="btn btn-sm" onClick={prepare}>{tr("Prepare hidden review")}</button>
              <span className="text-[12px] faint">{tr("queues each hidden sample's reference run for a person; freezing needs every one reviewed")}</span>
            </div>
            {hiddenList && <div className="mt-2 text-[12.5px]">{hiddenList.length ? <HiddenSamples rows={hiddenList} /> : <span className="faint">{tr("No hidden samples in this version.")}</span>}</div>}
          </div>
        )}
        {adding && <NewVersion base={v} onDone={(nv) => { setAdding(false); onChange(); setQuery({ v: nv }); }} />}
        <div className="grid grid-cols-1 md:grid-cols-3 gap-3 mt-4">
          {(["split", "origin", "difficulty"] as const).map((k) => (
            <div key={k}>
              <div className="text-[12px] faint mb-1">{tr(k)}</div>
              <Chart height={130} option={(t) => {
                const b = base(t);
                const e = Object.entries<number>(dist[k] || {});
                return { ...b, grid: { ...b.grid, top: 4 }, tooltip: { ...b.tooltip, trigger: "item" },
                  xAxis: { type: "value", ...b.axis, minInterval: 1 }, yAxis: { type: "category", data: e.map((x) => tr(x[0])), ...b.axis },
                  series: [{ type: "bar", data: e.map((x) => x[1]), barWidth: 10, itemStyle: { color: t.s1, borderRadius: [0, 4, 4, 0] }, label: { show: true, position: "right", color: t["ink-2"], fontSize: 11 } }] };
              }} />
            </div>
          ))}
        </div>
      </Card>
      <Card title={tr("Run a benchmark on this version")} sub={tr(v.status === "draft" ? "Publish first: benchmarks need an immutable version" : "Same dataset + rubric + judges + scoring → comparable, reproducible numbers")}>
        <div className="flex flex-wrap items-end gap-2">
          <Field label={tr("Agent version")}>
            <select className="select w-[260px]" value={agent} onChange={(e) => setAgent(e.target.value)}>
              {(agents.data || []).filter((a) => a.selectable).map((a) => <option key={a.key} value={a.key} disabled={a.kind === "real" && !a.health?.ok}>
                {a.label} · {a.kind === "real" ? a.health?.version_tag || tr("version unknown") : a.key}{a.kind === "real" && !a.health?.ok ? " " + tr("(offline)") : ""}</option>)}
            </select>
          </Field>
          <button className="btn btn-primary" disabled={v.status === "draft"} onClick={bench}>{tr("▶ Run benchmark")}</button>
        </div>
      </Card>
      <Card title={tr("Samples ({n})", { n: v.samples.length })} pad={false}>
        <div className="overflow-auto scroll-thin max-h-[520px] mt-2">
          <table className="tbl">
            <thead><tr><th>{tr("Task")}</th><th>{tr("Split")}</th><th>{tr("Type")}</th><th>{tr("Source")}</th><th>{tr("Category")}</th><th>{tr("Difficulty")}</th><th>{tr("Rubric")}</th></tr></thead>
            <tbody>
              {v.samples.map((s: any) => (
                <tr key={s.id} className={s.locked ? "" : "click"} onClick={() => !s.locked && router.push(`/tasks/?id=${s.task_id}`)}>
                  <td className="max-w-[420px] truncate">{maskText(s.task.title)}</td>
                  <td><span className="tag" style={s.split === "hidden" ? { color: "var(--s7)" } : undefined}>{s.split === "hidden" ? tr("🔒 hidden") : tr(s.split)}</span></td>
                  <td className="text-[12.5px] whitespace-nowrap">{tr(s.sample_type)}</td>
                  <td>{s.task.origin && <Origin o={s.task.origin} />}</td>
                  <td className="text-[12.5px] muted whitespace-nowrap">{tr(s.task.subcategory || "")}</td>
                  <td className="text-[12.5px] whitespace-nowrap">{tr(s.task.difficulty || "")}</td>
                  <td className="mono text-[11.5px] faint">{short(s.rubric_id)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Card>
      <Toast msg={toast} onDone={() => setToast(undefined)} />
    </div>
  );
}

const PROBLEM: Record<string, string> = {
  no_reference_execution: "no reference run yet", not_reviewed: "not reviewed by a person yet", review_rejected: "the reviewer rejected the reference run", "": "reviewed",
};

function HiddenSamples({ rows }: { rows: any[] }) {
  const tr = useT();
  return (
    <ul className="space-y-0.5">
      {rows.map((p) => (
        <li key={p.sample_id} className="flex items-center gap-2">
          <span className="mono text-[11.5px]">{short(p.sample_id)}</span>
          <span>{tr(PROBLEM[p.problem] ?? p.problem)}</span>
          {p.reference_execution_id && p.problem && <Link className="underline" href={`/reviews/?id=${p.reference_execution_id}`}>{tr("review it →")}</Link>}
        </li>
      ))}
    </ul>
  );
}

function NewVersion({ base, onDone }: { base: any; onDone: (vid: string) => void }) {
  const tr = useT();
  const tasks = useApi<any[]>("/tasks");
  const [add, setAdd] = useState<Set<string>>(new Set());
  const [drop, setDrop] = useState<Set<string>>(new Set());
  const [note, setNote] = useState("");
  const [err, setErr] = useState<Error>();
  const inside = new Set(base.samples.map((s: any) => s.task.id).filter(Boolean));
  const candidates = (tasks.data || []).filter((t) => !t.hidden && t.status === "published" && !inside.has(t.id));
  const flip = (set: Set<string>, id: string, on: boolean) => { const n = new Set(set); if (on) n.add(id); else n.delete(id); return n; };
  async function create() {
    setErr(undefined);
    try {
      const v = await api(`/datasets/${base.dataset.id}/versions`, { body: {
        base_version_id: base.id, add_task_ids: [...add], remove_sample_ids: [...drop],
        changelog: note.trim() || `from v${base.version}: +${add.size} -${drop.size}` } });
      onDone(v.id);
    } catch (e: any) { setErr(e); }
  }
  return (
    <div className="mt-3 pt-3 border-t hair fade-in" data-testid="new-version">
      <div className="text-[13px] font-medium mb-1">{tr("New draft version based on v{v}", { v: base.version })}</div>
      <div className="grid grid-cols-1 xl:grid-cols-2 gap-3">
        <div>
          <div className="text-[12px] faint mb-1">{tr("Add tasks ({n} selected)", { n: add.size })}</div>
          <div className="max-h-[240px] overflow-auto scroll-thin border hair rounded-lg">
            {candidates.map((t) => (
              <label key={t.id} className="flex items-center gap-2 px-2 py-1 text-[12.5px] border-b hair cursor-pointer">
                <input type="checkbox" checked={add.has(t.id)} onChange={(e) => setAdd(flip(add, t.id, e.target.checked))} />
                <Origin o={t.origin} /><span className="truncate flex-1">{t.title}</span>
              </label>
            ))}
            {tasks.data && !candidates.length && <div className="text-[12px] faint p-2">{tr("Every published task is already in this version.")}</div>}
          </div>
        </div>
        <div>
          <div className="text-[12px] faint mb-1">{tr("Remove samples ({n} selected)", { n: drop.size })}</div>
          <div className="max-h-[240px] overflow-auto scroll-thin border hair rounded-lg">
            {base.samples.map((s: any) => (
              <label key={s.id} className="flex items-center gap-2 px-2 py-1 text-[12.5px] border-b hair cursor-pointer">
                <input type="checkbox" checked={drop.has(s.id)} onChange={(e) => setDrop(flip(drop, s.id, e.target.checked))} />
                <span className="tag">{tr(s.split)}</span><span className="truncate flex-1">{maskText(s.task.title)}</span>
              </label>
            ))}
          </div>
        </div>
      </div>
      <div className="flex gap-2 mt-2">
        <input className="input flex-1" placeholder={tr("What changed?")} value={note} onChange={(e) => setNote(e.target.value)} />
        <button className="btn btn-primary" disabled={!add.size && !drop.size} onClick={create}>{tr("Create draft version")}</button>
      </div>
      <ErrorBox error={err} />
    </div>
  );
}

function Check({ ok, label, value, hint }: { ok: boolean; label: string; value: string; hint: string }) {
  const tr = useT();
  return (
    <div className="rounded-lg p-3" style={{ border: "1px solid var(--line)", background: "var(--panel-2)" }}>
      <div className="flex items-center gap-1.5 text-[12px] muted"><span style={{ color: ok ? "var(--good)" : "var(--bad)" }}><Icon k={ok ? "ok" : "bad"} size={12} /></span>{label}</div>
      <div className="text-[18px] font-semibold mt-0.5 num">{value}</div>
      <div className="text-[11px] faint">{hint}</div>
    </div>
  );
}

function NewDataset({ onDone }: { onDone: (vid: string) => void }) {
  const tr = useT();
  const tasks = useApi<any[]>("/tasks");
  const [name, setName] = useState("");
  const [purpose, setPurpose] = useState("");
  const [sel, setSel] = useState<Set<string>>(new Set());
  const [err, setErr] = useState<Error>();
  const visible = (tasks.data || []).filter((t) => !t.hidden && t.status === "published");
  async function create() {
    setErr(undefined);
    try {
      const d = await api("/datasets", { body: { name, purpose, task_ids: [...sel], changelog: "v1: hand-picked tasks" } });
      const all = await api<any[]>("/datasets");
      const v = all.find((x) => x.id === d.id)?.versions?.[0];
      onDone(v?.id);
    } catch (e: any) { setErr(e); }
  }
  return (
    <Card title={tr("New dataset")} sub={tr("Creates v1 as a draft; splits are assigned automatically by split-v2.")}>
      <div className="grid grid-cols-2 gap-3">
        <Field label={tr("Name")}><input className="input" value={name} onChange={(e) => setName(e.target.value)} placeholder={tr("e.g. Vertical short-form")} /></Field>
        <Field label={tr("Purpose")}><input className="input" value={purpose} onChange={(e) => setPurpose(e.target.value)} /></Field>
      </div>
      <div className="flex items-center gap-2 mt-3 text-[12.5px]">
        <span className="faint">{tr("{n} selected", { n: sel.size })}</span>
        <button className="btn btn-sm" onClick={() => setSel(new Set(visible.map((t) => t.id)))}>{tr("All")}</button>
        <button className="btn btn-sm" onClick={() => setSel(new Set())}>{tr("None")}</button>
      </div>
      <div className="max-h-[420px] overflow-auto scroll-thin mt-2 border hair rounded-lg">
        {visible.map((t) => (
          <label key={t.id} className="flex items-center gap-2 px-3 py-1.5 border-b hair text-[13px] cursor-pointer hover:bg-[var(--panel-2)]">
            <input type="checkbox" checked={sel.has(t.id)} onChange={(e) => { const n = new Set(sel); e.target.checked ? n.add(t.id) : n.delete(t.id); setSel(n); }} />
            <Origin o={t.origin} /><span className="truncate flex-1">{t.title}</span><span className="faint text-[12px]">{tr(t.subcategory)}</span>
          </label>
        ))}
      </div>
      <ErrorBox error={err} />
      <button className="btn btn-primary mt-3" disabled={!name.trim() || !sel.size} onClick={create}>{tr("Create draft v1")}</button>
    </Card>
  );
}
