"use client";
import Link from "next/link";
import React, { useEffect, useMemo, useState } from "react";
import { Agent, Card, Empty, ErrorBox, Field, Icon, Loading, Origin, PageHead, Score, Tabs, Toast, useJudgeLabel, Verdict, Video } from "@/components/ui";
import { api, ago, fx, pct, setQuery, useApi, useQuery } from "@/lib/api";
import { maskText, useT } from "@/lib/i18n";

const REASON: Record<string, string> = {
  low_confidence: "Judge confidence < 0.7", judge_conflict: "Judges disagree by ≥ 0.5", hidden_set_gate: "Entering the hidden test set",
  unknown_failure: "Failure could not be classified", insufficient_evidence: "> 30% of weight is N/A", spot_check: "10% random spot check",
  unstable_verdict: "Repeated scoring disagreed on the verdict",
};
const FAILS = ["", "Intent Understanding", "Planning", "Tool Usage", "Execution", "Quality", "Constraint Violation", "Delivery"];

export default function Reviews() {
  const tr = useT();
  const q = useQuery();
  const id = q.get("id");
  const [status, setStatus] = useState<"open" | "done">("open");
  const queue = useApi<any[]>(`/reviews?status=${status}`, 8000);
  useEffect(() => {
    if (q.ready && !id && queue.data?.length) setQuery({ id: queue.data[0].execution_id }, true);
  }, [id, queue.data, q.ready]);

  return (
    <div className="fade-in">
      <PageHead title={tr("Video Review")} sub={tr("Human review of routed executions. Confirm or correct the AI scores; the human verdict becomes the final result (VERIFIED).")} />
      <div className="grid grid-cols-1 lg:grid-cols-[320px_1fr] gap-3 items-start">
        <Card pad={false} title={<Tabs value={status} onChange={setStatus} items={[["open", status === "open" && queue.data ? tr("Queue · {n}", { n: queue.data.length }) : tr("Queue")], ["done", "Reviewed"]]} />}>
          <div className="max-h-[calc(100vh-200px)] overflow-auto scroll-thin py-1 mt-2">
            {!queue.data ? <Loading /> : !queue.data.length ? <Empty>{tr(status === "open" ? "Queue is empty. 🎉" : "Nothing reviewed yet.")}</Empty> :
              queue.data.map((r) => (
                <button key={r.id} onClick={() => setQuery({ id: r.execution_id })} className="w-full text-left px-4 py-2.5 border-b hair hover:bg-[var(--panel-2)]"
                  style={r.execution_id === id ? { background: "var(--accent-soft)" } : undefined}>
                  <div className="flex items-center gap-2 text-[12.5px]">
                    <Agent label={r.agent} /><Origin o={r.mode === "real" ? "real" : "mock"} />
                    <span className="ml-auto"><Verdict success={r.final?.success} verdict={r.final?.verdict} small /></span>
                  </div>
                  <div className="text-[13px] truncate mt-1">{maskText(r.title)}</div>
                  <div className="flex flex-wrap gap-1 mt-1">{r.reasons.map((x: string) => <span key={x} className="tag" style={{ color: "var(--warn)" }}>{tr(x)}</span>)}</div>
                </button>
              ))}
          </div>
        </Card>
        {id ? <ReviewPane key={id} id={id} onDone={() => queue.reload()} /> : <Card><Empty>{tr("Select an item.")}</Empty></Card>}
      </div>
      <Agreement />
    </div>
  );
}

function ReviewPane({ id, onDone }: { id: string; onDone: () => void }) {
  const tr = useT();
  const { data: plain, error, reload: reloadPlain } = useApi<any>(`/executions/${id}`);
  const [opened, setOpened] = useState<any>();          // the unmasked copy, only after a recorded hidden-review open
  const [openError, setOpenError] = useState<Error>();
  const d = opened || plain;
  const [scores, setScores] = useState<Record<string, number | null>>({});
  const [notes, setNotes] = useState("");
  const [cat, setCat] = useState<string | null>(null);
  const [who, setWho] = useState("reviewer");
  const [busy, setBusy] = useState(false);
  const [toast, setToast] = useState<string>();
  const ann = d?.annotations?.[d.annotations.length - 1];

  async function openHidden() {
    setOpenError(undefined);
    try {
      try { localStorage.setItem("ldps-reviewer", who); } catch {}
      setOpened(await api(`/hidden-review/${id}?reviewer=${encodeURIComponent(who.trim())}`));
    } catch (e: any) { setOpenError(e); }
  }
  const reload = () => (opened ? openHidden() : reloadPlain());
  useEffect(() => { try { setWho(localStorage.getItem("ldps-reviewer") || "reviewer"); } catch {} }, []);

  const preview = useMemo(() => {
    if (!ann) return null;
    let num = 0, den = 0, hard = true;
    for (const r of ann.results) {
      const s = r.code in scores ? scores[r.code] : r.score;
      if (s === null || s === undefined) continue;
      num += r.weight * s; den += r.weight;
      if (r.type === "hard" && s < 1) hard = false;
    }
    const w = den ? num / den : 0;
    return { w, hard, success: d.status === "succeeded" && hard && w >= 0.7 };
  }, [ann, scores, d?.status]);

  if (error) return <ErrorBox error={error} />;
  if (!d) return <Card><Loading /></Card>;
  if (d.hidden && !opened) return (
    <Card title={tr("🔒 hidden test sample")} sub={tr("Its content is masked everywhere else. Opening it here is recorded with your name.")}>
      <div className="flex flex-wrap items-end gap-2">
        <Field label={tr("Reviewer")}><input className="input w-[220px]" value={who} onChange={(e) => setWho(e.target.value)} /></Field>
        <button className="btn btn-primary" disabled={!who.trim()} onClick={openHidden}>{tr("Open for review")}</button>
      </div>
      <ErrorBox error={openError} />
    </Card>
  );
  const video = d.artifacts.find((a: any) => a.kind === "video");
  const reasons: string[] = ann?.review_reasons || [];
  const changed = Object.keys(scores).length > 0;

  async function submit(decision: "confirm" | "override" | "reject_sample") {
    setBusy(true);
    try {
      localStorage.setItem("ldps-reviewer", who);
      if (opened && who.trim() !== opened.opened_by) { setToast(tr("Review under the name you opened the sample with: {n}", { n: opened.opened_by })); return; }
      const overrides = decision === "override" ? Object.entries(scores).map(([code, score]) => ({ code, score, reason: notes })) : [];
      await api(`/reviews/${id}`, { body: { reviewer: who, decision, overrides, notes, failure_category: cat } });
      setToast(tr(decision === "confirm" ? "AI verdict confirmed." : decision === "override" ? "Override saved; the human verdict is now final." : "Sample rejected."));
      reload(); onDone();
    } catch (e: any) { setToast(e.message); } finally { setBusy(false); }
  }

  return (
    <div className="grid grid-cols-1 xl:grid-cols-[minmax(0,1fr)_400px] gap-3 items-start">
      <div className="space-y-3 min-w-0">
        <Card title={d.task?.title} sub={<span className="flex items-center gap-2 mt-1"><Agent label={d.agent.label} /><Origin o={d.origin} /><span>{d.context} · {ago(d.created_at)}</span>
          <Link className="underline ml-1" href={`/executions/?id=${id}`}>{tr("trace")}</Link></span>}>
          <Video artifact={video} />
          <div className="mt-3 text-[13px] rounded-lg p-3" style={{ background: "var(--panel-2)", border: "1px solid var(--line)" }}>
            <div className="faint text-[11.5px] mb-0.5">{tr("Requirement")}</div>{d.input?.prompt}
          </div>
        </Card>
        {reasons.length > 0 && (
          <div className="card p-3 text-[12.5px] flex flex-wrap gap-x-4 gap-y-1" style={{ background: "var(--warn-soft)", color: "var(--warn)" }}>
            <b className="font-semibold">{tr("Why this is here:")}</b>{reasons.map((r) => <span key={r}><Icon k="warn" size={11} /> {tr(REASON[r] || r)}</span>)}
          </div>
        )}
      </div>

      <Card title={tr("Score sheet")} sub={ann ? tr("AI: {j} · {v}", { j: ann.judge, v: ann.scoring_version }) : ""} className="xl:sticky xl:top-4">
        {!ann ? <Empty>{tr("Not evaluated.")}</Empty> : (
          <>
            <div className="space-y-2.5">
              {ann.results.map((r: any) => {
                const cur = r.code in scores ? scores[r.code] : r.score;
                const opts: (number | null)[] = r.type === "hard" ? [1, 0, null] : [1, 0.75, 0.5, 0.25, 0, null];
                return (
                  <div key={r.code} className="rounded-lg p-2.5" style={{ border: "1px solid var(--line)", background: r.code in scores ? "var(--accent-soft)" : "var(--panel)" }}>
                    <div className="flex items-center gap-2 text-[12.5px]">
                      <span className="font-medium">{tr(r.dimension)}</span>
                      <span className="faint text-[10.5px]">{tr(r.type.toUpperCase())} · w{fx(r.weight, 0)}</span>
                      <span className="ml-auto faint text-[11.5px]">{tr("AI {s} · c{c}", { s: r.na ? "N/A" : fx(r.score), c: fx(r.confidence, 2) })}</span>
                    </div>
                    <div className="text-[11.5px] faint mt-0.5">{tr(r.evidence)}</div>
                    <div className="flex gap-1 mt-1.5">
                      {opts.map((o) => (
                        <button key={String(o)} onClick={() => setScores((s) => {
                          const n = { ...s };
                          if (o === r.score || (o === null && r.na)) delete n[r.code]; else n[r.code] = o;
                          return n;
                        })} className="btn btn-sm num" style={cur === o ? { background: "var(--accent)", color: "var(--accent-ink)", borderColor: "var(--accent)" } : undefined}>
                          {o === null ? "N/A" : r.type === "hard" ? tr(o === 1 ? "pass" : "fail") : o}
                        </button>
                      ))}
                    </div>
                  </div>
                );
              })}
            </div>
            <div className="mt-3 flex items-center gap-2 text-[12.5px]">
              <span className="faint">{tr("Result if submitted:")}</span>
              {preview && <><Verdict success={preview.success} /><Score v={preview.w} /></>}
            </div>
            <div className="grid grid-cols-2 gap-2 mt-3">
              <Field label={tr("Reviewer")}><input className="input" value={who} onChange={(e) => setWho(e.target.value)} /></Field>
              <Field label={tr("Failure category")}>
                <select className="select" value={cat ?? ""} onChange={(e) => setCat(e.target.value || null)}>
                  <option value="">{tr("(auto)")}</option>{FAILS.filter(Boolean).map((f) => <option key={f} value={f}>{tr(f)}</option>)}
                </select>
              </Field>
            </div>
            <div className="mt-2"><Field label={tr("Notes")}><textarea className="textarea" rows={2} value={notes} onChange={(e) => setNotes(e.target.value)} placeholder={tr("What did you see?")} /></Field></div>
            <div className="flex flex-wrap gap-2 mt-3">
              <button className="btn btn-primary" disabled={busy || changed} onClick={() => submit("confirm")} title={changed ? tr("You changed scores: use Save override") : ""}>{tr("✓ Confirm AI verdict")}</button>
              <button className="btn" disabled={busy || !changed} onClick={() => submit("override")}>{tr("Save override")}</button>
              <button className="btn" disabled={busy} onClick={() => submit("reject_sample")} style={{ color: "var(--bad)" }}>{tr("Reject sample")}</button>
            </div>
            {d.reviews.length > 0 && (
              <div className="mt-4 pt-3 border-t hair space-y-1.5">
                {d.reviews.map((r: any) => (
                  <div key={r.id} className="text-[12px] flex items-center gap-2"><Origin o="human_verified" /><span className="font-medium">{r.reviewer}</span><span className="faint">{tr(r.decision)}</span><Verdict success={r.final_success} small /><span className="num">{fx(r.final_score)}</span><span className="faint ml-auto">{ago(r.created_at)}</span></div>
                ))}
              </div>
            )}
          </>
        )}
      </Card>
      <Toast msg={toast} onDone={() => setToast(undefined)} />
    </div>
  );
}

function Agreement() {
  const tr = useT();
  const judge = useJudgeLabel();
  const { data } = useApi<any>("/judge-agreement", 15000);
  if (!data) return null;
  return (
    <Card className="mt-3" pad={false} title={tr("AI vs human agreement")}
      sub={tr("Per judge version; the human review is the reference. Target {t} on real runs, conclusive from {n} samples.", { t: pct(data.target, 0), n: data.min_samples })}>
      {!data.rows.length ? <Empty>{tr("No human reviews yet.")}</Empty> : (
        <table className="tbl mt-2">
          <thead><tr><th>{tr("Judge")}</th><th>{tr("Data")}</th><th className="text-right">{tr("Reviews")}</th><th className="text-right">{tr("Verdict agreement")}</th><th>{tr("Mean score difference")}</th><th>{tr("Conclusion")}</th></tr></thead>
          <tbody>
            {data.rows.map((r: any) => (
              <tr key={r.judge_version + r.origin}>
                <td className="mono text-[11.5px]">{judge(r.judge_version)}</td><td><Origin o={r.origin} /></td>
                <td className="text-right num">{r.n}{r.no_verdict > 0 && <div className="faint text-[11.5px]">{tr("+{n} without an AI verdict, not counted", { n: r.no_verdict })}</div>}</td>
                <td className="text-right num">{r.agreement == null ? "–" : pct(r.agreement, 0)}</td>
                <td className="text-[12px] muted">{Object.entries<number>(r.score_diff).map(([k, v]) => `${tr(k)} ${fx(v)}`).join(" · ") || "–"}</td>
                <td className="text-[12.5px]">{!r.conclusive ? <span className="faint">{tr(r.origin === "real" ? "too few samples to conclude" : "mock runs never decide")}</span>
                  : <span style={{ color: r.meets_target ? "var(--good)" : "var(--bad)" }}>{tr(r.meets_target ? "meets the target" : "below the target")}</span>}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </Card>
  );
}
