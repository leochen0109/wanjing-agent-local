"use client";
import Link from "next/link";
import React, { useState } from "react";
import { Card, Empty, ErrorBox, Field, Icon, Loading, Origin, PageHead, Status, Toast } from "@/components/ui";
import { api, ago, pct, useApi } from "@/lib/api";
import { useT } from "@/lib/i18n";

const TEXT_FIELDS: [string, string][] = [["subject", "Subject"], ["setting", "Setting"], ["time_of_day", "Time"], ["action", "Action"], ["style", "Style"], ["operation", "Operation"]];
const FLAGS: [string, string][] = [["subtitles", "Subtitles"], ["narration", "Narration"], ["music", "Music"]];
const ASPECTS = ["16:9", "9:16", "1:1", "4:3", "3:4", "21:9"];

export default function Requirements() {
  const tr = useT();
  const list = useApi<any[]>("/requirements");
  const [text, setText] = useState("");
  const [source, setSource] = useState("real");
  const [variants, setVariants] = useState(true);
  const [edges, setEdges] = useState(false);
  const [preview, setPreview] = useState<any>();
  const [created, setCreated] = useState<any>();        // {title, tasks, similar, note}
  const [editing, setEditing] = useState<any>();
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<Error>();
  const [toast, setToast] = useState<string>();

  async function guard(fn: () => Promise<void>) {
    setBusy(true); setErr(undefined);
    try { await fn(); } catch (e: any) { setErr(e); } finally { setBusy(false); }
  }
  const parse = () => guard(async () => setPreview(await api("/requirements/parse", { body: { text } })));
  const create = (draft: boolean) => guard(async () => {
    const r = await api("/requirements", { body: { text, source, variants, edge_cases: edges, draft } });
    setCreated({ tasks: r.tasks, similar: r.similar });
    setToast(draft ? tr("Saved as a draft. Check what was read from it, then confirm.") : tr("Requirement saved; {n} task(s) generated.", { n: r.tasks.length }));
    setText(""); setPreview(undefined);
    if (draft) setEditing(r.requirement);
    list.reload();
  });
  const confirmIt = (r: any) => guard(async () => {
    const x = await api(`/requirements/${r.id}/confirm`, { body: { variants, edge_cases: edges } });
    setCreated({ tasks: x.tasks, similar: x.similar });
    setEditing(undefined); setToast(tr("Confirmed. Publish it to make its tasks usable.")); list.reload();
  });
  const publish = (r: any) => guard(async () => {
    await api(`/requirements/${r.id}/publish`, { body: {} });
    setCreated(undefined); setToast(tr("Published.")); list.reload();
  });
  const generate = (r: any, method: "template" | "llm") => guard(async () => {
    const x = await api(`/requirements/${r.id}/generate-tasks`, { body: method === "llm" ? { method } : {} });
    const tasks = Array.isArray(x) ? x : x.tasks;
    setCreated({ tasks, similar: [], note: Array.isArray(x) ? "" : x.note, model: !Array.isArray(x) && x.method_used === "llm" });
    setToast(tr("{n} task(s) generated.", { n: tasks.length })); list.reload();
  });

  return (
    <div className="fade-in">
      <PageHead title={tr("Requirements")} sub={tr("Real and expert requirements are the source of every task. Each one is parsed, then expanded into tasks, template variants and edge cases.")} />
      <div className="grid grid-cols-1 xl:grid-cols-[1fr_420px] gap-3 items-start">
        <Card title={tr("Add a requirement")}>
          <textarea className="textarea" rows={3} value={text} onChange={(e) => { setText(e.target.value); setPreview(undefined); }} placeholder={tr("e.g. 做一个 12 秒 9:16 的咖啡广告，写实风格，带字幕")} />
          <div className="flex flex-wrap items-end gap-3 mt-3">
            <Field label={tr("Source")}>
              <select className="select w-[180px]" value={source} onChange={(e) => setSource(e.target.value)}>
                <option value="real">{tr("real (from a user)")}</option><option value="expert">{tr("expert (written by us)")}</option><option value="synthetic">{tr("synthetic")}</option>
              </select>
            </Field>
            <label className="flex items-center gap-2 text-[13px] h-8"><input type="checkbox" checked={variants} onChange={(e) => setVariants(e.target.checked)} />{" "}{tr("template variants")}</label>
            <label className="flex items-center gap-2 text-[13px] h-8"><input type="checkbox" checked={edges} onChange={(e) => setEdges(e.target.checked)} />{" "}{tr("edge cases")}</label>
            <div className="ml-auto flex flex-wrap gap-2">
              <button className="btn" disabled={busy || !text.trim()} onClick={parse}>{tr("Parse preview")}</button>
              <button className="btn" disabled={busy || !text.trim()} onClick={() => create(true)}>{tr("Save as draft")}</button>
              <button className="btn btn-primary" disabled={busy || !text.trim()} onClick={() => create(false)}>{busy && <Icon k="run" className="spin" />} {tr("Save & generate tasks")}</button>
            </div>
          </div>
          <ErrorBox error={err} />
          {preview && (
            <div className="mt-4 pt-3 border-t hair fade-in">
              <div className="text-[12px] faint mb-2">{tr("Parsed by")}{" "}<span className="mono">{preview.parser}</span> · {tr("Scenario")} {tr(preview.scenario)}</div>
              <div className="flex flex-wrap gap-1.5">
                {Object.entries<any>(preview.parsed).filter(([, v]) => v !== false && v !== null && v !== "" && !(Array.isArray(v) && !v.length)).map(([k, v]) => (
                  <span key={k} className="tag"><span className="faint mr-1">{tr(k)}</span>{Array.isArray(v) ? v.join(", ") : String(v)}</span>
                ))}
              </div>
              {preview.missing_info.length > 0 && <div className="text-[12.5px] mt-2" style={{ color: "var(--warn)" }}>{tr("Missing: {m}", { m: preview.missing_info.join(", ") })}</div>}
              {preview.ambiguities.map((a: string) => <div key={a} className="text-[12.5px]" style={{ color: "var(--warn)" }}>{tr("Ambiguity: {a}", { a })}</div>)}
              <Similar rows={preview.similar} />
            </div>
          )}
          {created && (
            <div className="mt-4 pt-3 border-t hair" data-testid="generated-tasks">
              <div className="text-[12px] faint mb-1">{tr("Generated tasks")}</div>
              {created.note && <div className="text-[12.5px] mb-1" style={{ color: "var(--warn)" }}>{tr(created.note)}</div>}
              {created.model && <div className="text-[12.5px] mb-1 muted">{tr("Written by the model: each one is a draft until you accept it.")}</div>}
              <Similar rows={created.similar} />
              {created.tasks.map((t: any) => <GeneratedTask key={t.id} task={t} />)}
              {!created.tasks.length && <div className="text-[12.5px] faint">{tr("No new tasks (duplicate fingerprint).")}</div>}
            </div>
          )}
        </Card>
        <Card title={tr("How tasks are generated")} sub="taskgen-template-v1 · taskgen-llm-v1">
          <ul className="text-[12.5px] space-y-1.5 muted list-disc pl-4">
            <li>{tr("The main task copies the requirement (source as entered).")}</li>
            <li>{tr("Template variants change one slot (aspect 9:16, shorter 5 s, anime style) and are labelled SYNTHETIC.")}</li>
            <li>{tr("Edge cases (0.5 s, conflicting aspect ratios) are labelled EDGE.")}</li>
            <li>{tr("A model can write further candidates; they stay drafts until you accept them. Without a key the templates are used.")}</li>
            <li>{tr("Exact duplicates are removed by text fingerprint; similar tasks are only pointed out, and you decide.")}</li>
            <li>{tr("Tasks from the same requirement share a split group, so they never leak across dev / val / hidden.")}</li>
          </ul>
        </Card>
      </div>
      {editing && <Editor key={editing.id} requirement={editing} onClose={() => setEditing(undefined)} onSaved={(r) => { setEditing(r); setToast(tr("Draft saved.")); list.reload(); }} onConfirm={confirmIt} />}
      <Card title={tr("All requirements")} sub={tr("{n} total", { n: list.data?.length ?? 0 })} className="mt-3" pad={false}>
        {!list.data ? <Loading /> : !list.data.length ? <Empty>{tr("None yet.")}</Empty> : (
          <div className="overflow-auto scroll-thin">
            <table className="tbl mt-2">
              <thead><tr><th>{tr("Requirement")}</th><th>{tr("Status")}</th><th>{tr("Source")}</th><th className="hidden 2xl:table-cell">{tr("Intent")}</th><th>{tr("Scenario")}</th><th className="text-right">{tr("Tasks")}</th><th>{tr("Added")}</th><th></th></tr></thead>
              <tbody>
                {list.data.map((r) => (
                  <tr key={r.id}>
                    <td className="max-w-[300px]"><div className="truncate" title={r.text}>{r.hidden ? tr("🔒 hidden") : r.text}</div>{r.missing_info?.length > 0 && <div className="text-[11.5px]" style={{ color: "var(--warn)" }}>{tr("missing: {m}", { m: r.missing_info.join(", ") })}</div>}</td>
                    <td><Status s={r.status} /></td>
                    <td><Origin o={r.origin} /></td>
                    <td className="hidden 2xl:table-cell text-[12.5px] muted max-w-[220px] truncate">{r.hidden ? "" : r.intent}</td>
                    <td className="text-[12.5px]">{tr(r.scenario)}</td>
                    <td className="text-right num"><Link className="underline" href={`/tasks/?requirement_id=${r.id}`}>{r.task_count}</Link></td>
                    <td className="faint text-[12px] whitespace-nowrap">{ago(r.created_at)}</td>
                    <td className="text-right"><div className="flex flex-wrap justify-end gap-1.5 min-w-[150px]">
                      {!r.hidden && r.status === "draft" && <><button className="btn btn-sm" onClick={() => setEditing(r)}>{tr("Edit")}</button>
                        <button className="btn btn-sm btn-primary" disabled={busy} onClick={() => confirmIt(r)}>{tr("Confirm")}</button></>}
                      {!r.hidden && r.status === "confirmed" && <button className="btn btn-sm btn-primary" disabled={busy} onClick={() => publish(r)}>{tr("Publish")}</button>}
                      {!r.hidden && r.status !== "draft" && <><button className="btn btn-sm" disabled={busy} onClick={() => generate(r, "template")}>{tr("Generate tasks")}</button>
                        <button className="btn btn-sm" disabled={busy} onClick={() => generate(r, "llm")}>{tr("Generate with model")}</button></>}
                    </div></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>
      <Toast msg={toast} onDone={() => setToast(undefined)} />
    </div>
  );
}

function Similar({ rows }: { rows?: any[] }) {
  const tr = useT();
  if (!rows?.length) return null;
  return (
    <div className="text-[12.5px] my-2" style={{ color: "var(--warn)" }} data-testid="similar-tasks">
      <Icon k="warn" size={12} /> {tr("Similar tasks already exist. Keep the new ones only if they test something different:")}
      {rows.map((x) => <div key={x.task_id} className="pl-4"><Link className="underline" href={`/tasks/?id=${x.task_id}`}>{x.title}</Link> <span className="num faint">{pct(x.similarity, 0)}</span></div>)}
    </div>
  );
}

/** A generated task with the person's decision on it: drafts can be accepted, anything can be left out. */
function GeneratedTask({ task }: { task: any }) {
  const tr = useT();
  const [status, setStatus] = useState<string>(task.status);
  const [err, setErr] = useState<Error>();
  async function set(next: string) {
    setErr(undefined);
    try { await api(`/tasks/${task.id}`, { method: "PATCH", body: { status: next } }); setStatus(next); } catch (e: any) { setErr(e); }
  }
  return (
    <div className="flex flex-wrap items-center gap-2 py-1 text-[13px]">
      <Origin o={task.origin} />
      <Link href={`/tasks/?id=${task.id}`} className="hover:underline flex-1 min-w-[200px] truncate">{task.title}</Link>
      <Status s={status} />
      {status === "draft" && <button className="btn btn-sm btn-primary" onClick={() => set("published")}>{tr("Accept task")}</button>}
      {status !== "rejected" && <button className="btn btn-sm" onClick={() => set("rejected")}>{tr("Reject task")}</button>}
      <ErrorBox error={err} />
    </div>
  );
}

function Editor({ requirement, onClose, onSaved, onConfirm }: { requirement: any; onClose: () => void; onSaved: (r: any) => void; onConfirm: (r: any) => void }) {
  const tr = useT();
  const [text, setText] = useState<string>(requirement.text);
  const [changes, setChanges] = useState<Record<string, any>>({});
  const [current, setCurrent] = useState<any>(requirement);
  const [err, setErr] = useState<Error>();
  const p = current.parsed || {};
  const val = (k: string) => (k in changes ? changes[k] : p[k]) ?? "";
  const set = (k: string, v: any) => setChanges({ ...changes, [k]: v });
  const dirty = text !== current.text || Object.keys(changes).length > 0;
  async function save() {
    setErr(undefined);
    try {
      const r = await api(`/requirements/${current.id}`, { method: "PATCH", body: { ...(text !== current.text ? { text } : {}), parsed: changes } });
      setCurrent(r); setText(r.text); setChanges({}); onSaved(r);
    } catch (e: any) { setErr(e); }
  }
  return (
    <Card className="mt-3" title={tr("Edit draft requirement")} sub={tr("Correct what the parser read before confirming.")} right={<button className="btn btn-sm" onClick={onClose}>{tr("Close")}</button>}>
      <div data-testid="requirement-editor">
        <Field label={tr("Requirement")}><textarea className="textarea" rows={2} value={text} onChange={(e) => setText(e.target.value)} /></Field>
        <div className="grid grid-cols-2 md:grid-cols-3 xl:grid-cols-5 gap-2 mt-2">
          {TEXT_FIELDS.map(([k, l]) => <Field key={k} label={tr(l)}><input className="input" aria-label={tr(l)} value={val(k)} onChange={(e) => set(k, e.target.value)} /></Field>)}
          <Field label={tr("Duration (s)")}><input type="number" min={0} step={0.5} className="input num" aria-label={tr("Duration (s)")} value={val("duration_s")} onChange={(e) => set("duration_s", e.target.value === "" ? null : Number(e.target.value))} /></Field>
          <Field label={tr("Aspect ratio")}>
            <select className="select" aria-label={tr("Aspect ratio")} value={val("aspect_ratio")} onChange={(e) => set("aspect_ratio", e.target.value || null)}>
              <option value="">{tr("(none)")}</option>{ASPECTS.map((a) => <option key={a}>{a}</option>)}
            </select>
          </Field>
          <Field label={tr("Resolution")}><input type="number" min={0} className="input num" aria-label={tr("Resolution")} value={val("resolution")} onChange={(e) => set("resolution", e.target.value === "" ? null : Number(e.target.value))} /></Field>
        </div>
        <div className="flex flex-wrap items-center gap-4 mt-2">
          {FLAGS.map(([k, l]) => <label key={k} className="flex items-center gap-1.5 text-[13px]"><input type="checkbox" checked={!!val(k)} onChange={(e) => set(k, e.target.checked)} />{tr(l)}</label>)}
          <div className="ml-auto flex gap-2">
            <button className="btn" disabled={!dirty || !text.trim()} onClick={save}>{tr("Save changes")}</button>
            <button className="btn btn-primary" disabled={dirty} title={dirty ? tr("Save your changes first.") : ""} onClick={() => onConfirm(current)}>{tr("Confirm")}</button>
          </div>
        </div>
        <ErrorBox error={err} />
      </div>
    </Card>
  );
}
