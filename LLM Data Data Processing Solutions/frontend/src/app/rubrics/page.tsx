"use client";
import Link from "next/link";
import React, { useEffect, useState } from "react";
import { Card, Empty, ErrorBox, Loading, PageHead, Status, Toast } from "@/components/ui";
import { api, fx, setQuery, useApi, useQuery, when } from "@/lib/api";
import { useT } from "@/lib/i18n";

const VERIF = ["rule:duration", "rule:aspect_ratio", "rule:playable", "rule:resolution", "rule:subtitles", "rule:audio", "vlm:subject", "vlm:setting", "vlm:action", "vlm:style", "vlm:custom"];

export default function Rubrics() {
  const tr = useT();
  const q = useQuery();
  const taskId = q.get("task");
  const version = q.get("version");
  const tasks = useApi<any[]>("/tasks");
  const { data: rb, error, reload } = useApi<any>(taskId ? `/tasks/${taskId}/rubric${version ? `?version=${version}` : ""}` : null);
  const [rows, setRows] = useState<any[]>([]);
  const [note, setNote] = useState("");
  const [toast, setToast] = useState<string>();
  const [err, setErr] = useState<Error>();

  useEffect(() => { if (rb) setRows(rb.criteria.map((c: any) => ({ ...c }))); }, [rb]);
  useEffect(() => {
    if (q.ready && !taskId && tasks.data?.length) {
      const first = tasks.data.find((t) => !t.hidden);
      if (first) setQuery({ task: first.id }, true);
    }
  }, [taskId, tasks.data, q.ready]);

  const total = rows.reduce((a, r) => a + (Number(r.weight) || 0), 0);
  const dirty = rb && JSON.stringify(rows.map(strip)) !== JSON.stringify(rb.criteria.map(strip));
  async function regenerate() {
    if (!confirm(tr("Regenerate from the template? The new version replaces your edits for all new scores."))) return;
    setErr(undefined);
    try {
      const n = await api(`/tasks/${taskId}/rubric`, { body: {} });
      setToast(tr("Regenerated from the template as v{n}; new scores use it.", { n: n.version }));
      if (String(n.version) === version) reload(); else setQuery({ version: String(n.version) }, true);
    } catch (e: any) { setErr(e); }
  }
  const set = (i: number, k: string, v: any) => setRows(rows.map((r, j) => (j === i ? { ...r, [k]: v } : r)));

  async function save() {
    setErr(undefined);
    try {
      const n = await api(`/rubrics/${rb.id}`, { method: "PUT", body: { criteria: rows, editor: "editor", note } });
      setToast(tr("Saved as v{n} (draft). Weights normalised to 100. Earlier results keep pointing at v{o}.", { n: n.version, o: rb.version }));
      setNote(""); setQuery({ version: String(n.version) }, true);
    } catch (e: any) { setErr(e); }
  }
  async function approve() {
    await api(`/rubrics/${rb.id}/approve`, { body: { approver: "reviewer" } });
    setToast(tr("v{v} approved.", { v: rb.version })); reload();
  }

  return (
    <div className="fade-in">
      <PageHead title={tr("Rubric Editor")} sub={tr("Acceptance criteria per task. Edits never mutate a rubric that results reference: saving creates a new version.")} />
      <div className="flex flex-wrap gap-2 mb-3 items-center">
        <select className="select max-w-[560px]" value={taskId || ""} onChange={(e) => setQuery({ task: e.target.value, version: null })}>
          {(tasks.data || []).filter((t) => !t.hidden).map((t) => <option key={t.id} value={t.id}>{t.title}</option>)}
        </select>
        {rb && (
          <div className="flex gap-1">
            {rb.versions.map((v: number) => (
              <button key={v} className="btn btn-sm" onClick={() => setQuery({ version: String(v) })} style={v === rb.version ? { background: "var(--accent-soft)", color: "var(--accent)", borderColor: "var(--accent)" } : undefined}>v{v}</button>
            ))}
          </div>
        )}
        {taskId && <Link className="btn btn-sm ml-auto" href={`/tasks/?id=${taskId}`}>{tr("Task →")}</Link>}
      </div>
      <ErrorBox error={error || err} />
      {!taskId ? <Empty>{tr("Pick a task.")}</Empty> : !rb ? <Loading /> : (
        <Card title={<span className="flex items-center gap-2">Rubric v{rb.version} <Status s={rb.status} /></span>}
          sub={tr("{g} · approved by {a} · {t}", { g: rb.generator, a: rb.approved_by || "–", t: when(rb.created_at) }) + (rb.note ? ` · “${rb.note}”` : "")}
          right={<div className="flex gap-2">
            <button className="btn btn-sm" onClick={regenerate}>{tr("Regenerate from template")}</button>
            {rb.status === "draft" && <button className="btn btn-sm" onClick={approve}>{tr("Approve v{v}", { v: rb.version })}</button>}
          </div>}>
          {rb.status === "draft" && <div className="text-[12.5px] mb-2" style={{ color: "var(--warn)" }}>{tr("This draft is not used for scoring until it is approved.")}</div>}
          <div className="overflow-auto scroll-thin">
            <table className="tbl">
              <thead><tr><th>#</th><th>{tr("Dimension")}</th><th>{tr("Description")}</th><th>{tr("Expected")}</th><th>{tr("Type")}</th><th>{tr("Verification")}</th><th className="text-right">{tr("Weight")}</th><th className="text-right">{tr("Norm.")}</th><th></th></tr></thead>
              <tbody>
                {rows.map((r, i) => (
                  <tr key={i}>
                    <td className="faint num">C{i + 1}</td>
                    <td><input className="input w-[130px]" value={r.dimension} onChange={(e) => set(i, "dimension", e.target.value)} /></td>
                    <td><input className="input min-w-[220px]" value={r.description} onChange={(e) => set(i, "description", e.target.value)} /></td>
                    <td><input className="input w-[110px] mono" value={r.expected} onChange={(e) => set(i, "expected", e.target.value)} /></td>
                    <td>
                      <select className="select w-[86px]" value={r.type} onChange={(e) => set(i, "type", e.target.value)}>
                        <option value="hard">{tr("HARD")}</option><option value="soft">{tr("SOFT")}</option>
                      </select>
                    </td>
                    <td>
                      <select className="select w-[150px] mono text-[12px]" value={r.verification} onChange={(e) => set(i, "verification", e.target.value)}>
                        {[...new Set([r.verification, ...VERIF])].map((v) => <option key={v}>{v}</option>)}
                      </select>
                    </td>
                    <td className="text-right"><input type="number" min={0} step={1} className="input w-[76px] text-right num" value={r.weight} onChange={(e) => set(i, "weight", Number(e.target.value))} /></td>
                    <td className="text-right num faint">{total ? fx((Number(r.weight) / total) * 100, 1) : "–"}</td>
                    <td><button className="btn btn-sm btn-ghost" onClick={() => setRows(rows.filter((_, j) => j !== i))} title={tr("Remove")}>✕</button></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <div className="flex flex-wrap items-center gap-2 mt-3">
            <button className="btn btn-sm" onClick={() => setRows([...rows, { dimension: "Custom", description: "", expected: "", type: "soft", verification: "vlm:custom", weight: 10, threshold: 0.6 }])}>{tr("＋ Criterion")}</button>
            <span className="text-[12.5px] faint">{tr("Σ raw weight {w} → normalised to 100 on save · hard threshold 1.0 · soft threshold 0.6", { w: fx(total, 0) })}</span>
            <input className="input w-[260px] ml-auto" placeholder={tr("Change note (why?)")} value={note} onChange={(e) => setNote(e.target.value)} />
            <button className="btn btn-primary" disabled={!dirty || !rows.length} onClick={save}>{tr("Save as v{v}", { v: Math.max(...rb.versions) + 1 })}</button>
          </div>
        </Card>
      )}
      <Toast msg={toast} onDone={() => setToast(undefined)} />
    </div>
  );
}

function strip(c: any) {
  return [c.dimension, c.description, String(c.expected), c.type, c.verification, Number(c.weight)];
}
