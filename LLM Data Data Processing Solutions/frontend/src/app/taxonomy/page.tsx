"use client";
import Link from "next/link";
import { useRouter } from "next/navigation";
import React, { useState } from "react";
import { Chart, base } from "@/components/Chart";
import { Card, ErrorBox, Field, Loading, Origin, PageHead, Toast } from "@/components/ui";
import { api, useApi } from "@/lib/api";
import { useT } from "@/lib/i18n";

export default function Taxonomy() {
  const tr = useT();
  const { data, error, reload } = useApi<any[]>("/taxonomy");
  const router = useRouter();
  const [sel, setSel] = useState<string>();
  const [toast, setToast] = useState<string>();
  if (error) return <ErrorBox error={error} />;
  if (!data) return <Loading />;
  const parents = data.filter((n) => n.level === 1);
  const kids = (pid: string) => data.filter((n) => n.parent_id === pid);
  const node = data.find((n) => n.id === sel);
  const total = parents.reduce((a, p) => a + p.task_count, 0) || 1;
  const empty = data.filter((n) => n.level === 2 && n.task_count === 0);

  return (
    <div className="fade-in">
      <PageHead title={tr("Taxonomy Explorer")} sub={<>{tr("Capability tree")}{" "}<span className="mono">{data[0]?.taxonomy_version}</span>{" "}{tr("and how well the task pool covers it. Empty leaves are gaps to fill.")}</>} />
      <div className="grid grid-cols-1 xl:grid-cols-[minmax(0,1fr)_minmax(0,1.1fr)] gap-3 items-start">
        <Card title={tr("Coverage")} sub={tr("Inner ring: category · outer ring: subcategory · click to inspect")}>
          <Chart height={420} onClick={(p) => p.data?.id && setSel(p.data.id)} option={(t) => {
            const b = base(t);
            const cols = [t.s1, t.s2, t.s3, t.s7];
            return {
              tooltip: { ...b.tooltip, trigger: "item", formatter: (p: any) => tr("{n}: <b>{v}</b> tasks", { n: p.name, v: Math.round(p.value) }) },
              series: [{
                type: "sunburst", radius: ["14%", "92%"], sort: undefined, nodeClick: false,
                itemStyle: { borderColor: t.panel, borderWidth: 2, borderRadius: 4 },
                label: { color: "#fff", fontSize: 11, minAngle: 22, overflow: "truncate" },
                levels: [{}, { r0: "14%", r: "50%", label: { rotate: "tangential", fontWeight: 600 } }, { r0: "50%", r: "92%", label: { rotate: "radial" } }],
                data: parents.map((p, i) => ({
                  id: p.id, name: tr(p.name), itemStyle: { color: cols[i % cols.length] },
                  children: kids(p.id).map((k) => ({ id: k.id, name: tr(k.name), value: Math.max(k.task_count, 0.0001), itemStyle: { color: cols[i % cols.length], opacity: k.task_count ? 0.72 : 0.2 } })),
                })),
              }],
            };
          }} />
          {empty.length > 0 && <div className="text-[12.5px] mt-1" style={{ color: "var(--warn)" }}>Coverage gaps: {empty.map((e) => e.name).join(", ")}</div>}
        </Card>
        <div className="space-y-3">
          <Card title={tr("Tree")} pad={false}>
            <div className="py-1">
              {parents.map((p) => (
                <div key={p.id}>
                  <button onClick={() => setSel(p.id)} className="w-full flex items-center gap-3 px-4 py-2 hover:bg-[var(--panel-2)] text-left" style={sel === p.id ? { background: "var(--accent-soft)" } : undefined}>
                    <span className="font-semibold text-[13.5px]">{tr(p.name)}</span><span className="faint text-[12px]">{p.description}</span>
                    <span className="ml-auto num text-[12.5px]">{p.task_count}</span>
                    <span className="w-24 h-1.5 rounded-full" style={{ background: "var(--line)" }}><span className="block h-full rounded-full" style={{ width: `${(p.task_count / total) * 100}%`, background: "var(--s1)" }} /></span>
                  </button>
                  {kids(p.id).map((k) => (
                    <button key={k.id} onClick={() => setSel(k.id)} className="w-full flex items-center gap-3 pl-9 pr-4 py-1.5 hover:bg-[var(--panel-2)] text-left text-[13px]" style={sel === k.id ? { background: "var(--accent-soft)" } : undefined}>
                      <span>{tr(k.name)}</span>
                      <span className="flex gap-1">{Object.entries<number>(k.by_origin).map(([o, n]) => <span key={o} className="faint text-[11px]">{tr(o)}:{n}</span>)}</span>
                      <span className="ml-auto num" style={{ color: k.task_count ? undefined : "var(--warn)" }}>{k.task_count || tr("gap")}</span>
                    </button>
                  ))}
                </div>
              ))}
            </div>
          </Card>
          {node && <NodeEditor key={node.id} node={node} parents={parents} onSaved={(m) => { setToast(m); reload(); }} onOpen={() => router.push(`/tasks/?category=${encodeURIComponent(node.name)}`)} />}
        </div>
      </div>
      <Toast msg={toast} onDone={() => setToast(undefined)} />
    </div>
  );
}

function NodeEditor({ node, parents, onSaved, onOpen }: { node: any; parents: any[]; onSaved: (m: string) => void; onOpen: () => void }) {
  const tr = useT();
  const [caps, setCaps] = useState((node.capabilities || []).join(", "));
  const [kw, setKw] = useState((node.keywords || []).join(", "));
  const [name, setName] = useState("");
  const split = (s: string) => s.split(/[,，]/).map((x) => x.trim()).filter(Boolean);
  async function save() {
    await api(`/taxonomy/nodes/${node.id}`, { method: "PATCH", body: { capabilities: split(caps), keywords: split(kw) } });
    onSaved(tr("Node updated. New requirements are classified with the new keywords."));
  }
  async function add() {
    await api("/taxonomy/nodes", { body: { parent_id: node.level === 1 ? node.id : node.parent_id, name, keywords: [], capabilities: [] } });
    setName(""); onSaved(tr("Added “{n}”.", { n: name }));
  }
  return (
    <Card title={<span className="flex items-center gap-2">{tr(node.name)}<span className="tag mono">{node.id}</span></span>} sub={tr("{n} tasks", { n: node.task_count })}
      right={<button className="btn btn-sm" onClick={onOpen}>{tr("Open tasks →")}</button>}>
      <div className="flex gap-1.5 mb-3">{Object.entries<number>(node.by_origin).map(([o, n]) => <span key={o} className="inline-flex items-center gap-1"><Origin o={o} /><span className="num text-[12px]">{n}</span></span>)}</div>
      {node.level === 2 && (
        <div className="space-y-2">
          <Field label={tr("Required capabilities")}><input className="input" value={caps} onChange={(e) => setCaps(e.target.value)} /></Field>
          <Field label={tr("Classification keywords")} hint={tr("Comma separated, English and Chinese. Used by the rule classifier.")}><textarea className="textarea" rows={2} value={kw} onChange={(e) => setKw(e.target.value)} /></Field>
          <button className="btn btn-sm btn-primary" onClick={save}>{tr("Save node")}</button>
        </div>
      )}
      <div className="flex gap-2 mt-3 pt-3 border-t hair">
        <input className="input" placeholder={tr("New subcategory under {p}", { p: tr(node.level === 1 ? node.name : parents.find((p) => p.id === node.parent_id)?.name || "") })} value={name} onChange={(e) => setName(e.target.value)} />
        <button className="btn" disabled={!name.trim()} onClick={add}>{tr("Add")}</button>
      </div>
    </Card>
  );
}
