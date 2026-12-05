"use client";
import Link from "next/link";
import React, { useState } from "react";
import { Card, Empty, ErrorBox, Field, Icon, Loading, Origin, PageHead, Toast } from "@/components/ui";
import { api, ago, useApi } from "@/lib/api";
import { useT } from "@/lib/i18n";

export default function Requirements() {
  const tr = useT();
  const list = useApi<any[]>("/requirements");
  const [text, setText] = useState("");
  const [source, setSource] = useState("real");
  const [variants, setVariants] = useState(true);
  const [edges, setEdges] = useState(false);
  const [preview, setPreview] = useState<any>();
  const [created, setCreated] = useState<any>();
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<Error>();
  const [toast, setToast] = useState<string>();

  async function parse() {
    setBusy(true); setErr(undefined);
    try { setPreview(await api("/requirements/parse", { body: { text } })); } catch (e: any) { setErr(e); } finally { setBusy(false); }
  }
  async function create() {
    setBusy(true); setErr(undefined);
    try {
      const r = await api("/requirements", { body: { text, source, variants, edge_cases: edges } });
      setCreated(r); setToast(tr("Requirement saved; {n} task(s) generated.", { n: r.tasks.length })); setText(""); setPreview(undefined); list.reload();
    } catch (e: any) { setErr(e); } finally { setBusy(false); }
  }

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
            <div className="ml-auto flex gap-2">
              <button className="btn" disabled={busy || !text.trim()} onClick={parse}>{tr("Parse preview")}</button>
              <button className="btn btn-primary" disabled={busy || !text.trim()} onClick={create}>{busy && <Icon k="run" className="spin" />} {tr("Save & generate tasks")}</button>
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
            </div>
          )}
          {created && (
            <div className="mt-4 pt-3 border-t hair">
              <div className="text-[12px] faint mb-1">{tr("Generated tasks")}</div>
              {created.tasks.map((t: any) => <Link key={t.id} href={`/tasks/?id=${t.id}`} className="flex items-center gap-2 py-1 text-[13px] hover:underline"><Origin o={t.origin} />{t.title}</Link>)}
              {!created.tasks.length && <div className="text-[12.5px] faint">No new tasks (duplicate fingerprint).</div>}
            </div>
          )}
        </Card>
        <Card title={tr("How tasks are generated")} sub="taskgen-template-v1">
          <ul className="text-[12.5px] space-y-1.5 muted list-disc pl-4">
            <li>The main task copies the requirement (source as entered).</li>
            <li>Template variants change one slot (aspect 9:16, shorter 5 s, anime style) and are labelled SYNTHETIC.</li>
            <li>Edge cases (0.5 s, conflicting aspect ratios) are labelled EDGE.</li>
            <li>Duplicates are removed by text fingerprint; tasks from the same requirement share a split group, so they never leak across dev / val / hidden.</li>
          </ul>
        </Card>
      </div>
      <Card title={tr("All requirements")} sub={`${list.data?.length ?? 0} total`} className="mt-3" pad={false}>
        {!list.data ? <Loading /> : !list.data.length ? <Empty>{tr("None yet.")}</Empty> : (
          <table className="tbl mt-2">
            <thead><tr><th>{tr("Requirement")}</th><th>{tr("Source")}</th><th>{tr("Intent")}</th><th>{tr("Scenario")}</th><th>{tr("Parser")}</th><th className="text-right">{tr("Tasks")}</th><th>{tr("Added")}</th></tr></thead>
            <tbody>
              {list.data.map((r) => (
                <tr key={r.id}>
                  <td className="max-w-[420px]"><div className="truncate" title={r.text}>{r.text}</div>{r.missing_info?.length > 0 && <div className="text-[11.5px]" style={{ color: "var(--warn)" }}>{tr("missing: {m}", { m: r.missing_info.join(", ") })}</div>}</td>
                  <td><Origin o={r.origin} /></td>
                  <td className="text-[12.5px] muted max-w-[260px] truncate">{r.intent}</td>
                  <td className="text-[12.5px]">{tr(r.scenario)}</td>
                  <td className="mono text-[11.5px] faint">{r.parser_version}</td>
                  <td className="text-right num"><Link className="underline" href={`/tasks/?requirement_id=${r.id}`}>{r.task_count}</Link></td>
                  <td className="faint text-[12px]">{ago(r.created_at)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Card>
      <Toast msg={toast} onDone={() => setToast(undefined)} />
    </div>
  );
}
