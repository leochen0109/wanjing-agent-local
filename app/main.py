"""FastAPI server: REST API + static web UI.  Run:  python run.py  →  http://127.0.0.1:8765"""
from __future__ import annotations

from contextlib import asynccontextmanager
import mimetypes
import os
import threading
import time
from pathlib import Path

mimetypes.add_type("image/webp", ".webp")

from fastapi import Body, FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from . import ab, calibration, eval_bridge, llm, pipeline, qa, runs, settings, store, version
from .agents import orchestrator as orch
from .agents import skills as sk
from .providers.dashscope import VOICES, DashScope
from .tools import covers as covers_tool
from .tools import model_compare, probe_models

WEB = Path(__file__).resolve().parent.parent / "web"
STARTED = time.time()
SERVICE = {"stop_requested": False}


def _startup():
    """Spec §10.1: runs left over from a previous process are marked interrupted; tasks it had
    submitted are recovered; old status names are migrated; known-bad model names are reported."""
    interrupted = runs.mark_interrupted_all()
    migrated = 0
    for pdir in store.PROJECTS_DIR.glob("*"):
        if (pdir / "project.json").exists():
            try:
                migrated += pipeline.migrate_statuses(pdir.name)
            except Exception:
                continue
    if settings.media_mode() == "real":
        runs.recover_all_async()
    SERVICE["startup"] = {"interrupted_runs": interrupted, "migrated_statuses": migrated,
                          "model_warnings": settings.model_warnings()}


@asynccontextmanager
async def _lifespan(_app: FastAPI):
    _startup()
    yield


app = FastAPI(title="万镜 Agent · 本地版", lifespan=_lifespan)
app.mount("/static", StaticFiles(directory=WEB), name="static")


def _p(pid: str) -> dict:
    try:
        return store.get(pid)
    except KeyError:
        raise HTTPException(404, "项目不存在")


def _busy(ok: bool):
    if not ok:
        raise HTTPException(409, "Agent 正在工作中，请稍候或先点击停止")
    return {"ok": True}


@app.get("/")
def index():
    return FileResponse(WEB / "index.html", headers={"Cache-Control": "no-cache"})


@app.get("/files/{pid}/{path:path}")
def files(pid: str, path: str):
    f = (store.project_dir(pid) / path).resolve()
    if not str(f).startswith(str(store.project_dir(pid).resolve())) or not f.exists():
        raise HTTPException(404)
    return FileResponse(f)


@app.get("/lib/{name}")
def lib_file(name: str):
    f = (store.LIBRARY_DIR / name).resolve()
    if not str(f).startswith(str(store.LIBRARY_DIR.resolve())) or not f.exists():
        raise HTTPException(404)
    return FileResponse(f)


# ------------------------------------------------------------------ meta & settings
@app.get("/api/meta")
def meta():
    skills = [{**x, "cover": covers_tool.cover_url(x["id"]), "cover_alt": f"{x['name']} — {x['tagline']}"}
              for x in sk.SKILLS]
    return {"skills": skills, "styles": sk.styles(), "voices": VOICES, "settings": settings.public_view(),
            "version": version.info()}


@app.get("/api/settings")
def get_settings():
    return settings.public_view()


@app.post("/api/settings")
def post_settings(patch: dict = Body(...)):
    settings.save(patch)
    return settings.public_view()


@app.post("/api/test_connection")
def test_connection():
    out = {}
    try:
        r = llm.chat([{"role": "user", "content": "只回复两个字：你好"}], temperature=0)
        out["llm"] = {"ok": True, "model": r.get("model"), "reply": r["content"][:40]}
    except Exception as e:  # noqa: BLE001
        out["llm"] = {"ok": False, "error": str(e)[:300]}
    s = settings.load()
    if s.get("dashscope_api_key"):
        try:
            ds = DashScope(s)
            import requests
            r = requests.get(f"{ds.base}/api/v1/uploads", params={"action": "getPolicy", "model": s["video_model"]},
                             headers={"Authorization": f"Bearer {ds.key}"}, timeout=20)
            out["dashscope"] = {"ok": r.status_code == 200, "detail": "" if r.status_code == 200 else r.text[:200]}
        except Exception as e:  # noqa: BLE001
            out["dashscope"] = {"ok": False, "error": str(e)[:300]}
    else:
        out["dashscope"] = {"ok": False, "error": "未填写 DashScope API Key，图片/视频/配音将使用模拟模式"}
    return out


# ------------------------------------------------------------------ projects
@app.get("/api/projects")
def projects():
    return store.list_projects()


@app.post("/api/projects")
def create_project(body: dict = Body(default={})):
    p = store.new_project(body.get("brief", ""), body.get("skill", ""), body.get("title", ""))
    skill = sk.SKILL_MAP.get(body.get("skill", ""))
    with store.edit(p["id"]) as px:
        if skill:
            px["settings"].update({k: v for k, v in skill["defaults"].items() if k != "style_id"})
            st = sk.style(skill["defaults"].get("style_id", ""))
            if st and not body.get("style_id"):
                px["settings"].update(style_id=st["id"], style_name=st["name_zh"], style_prompt=st["positive_prompt"],
                                      negative_prompt=st["negative_prompt"])
        for k in ("aspect", "target_duration", "narrative_mode"):
            if body.get(k):
                px["settings"][k] = body[k]
        if body.get("style_id"):
            st = sk.style(body["style_id"])
            if st:
                px["settings"].update(style_id=st["id"], style_name=st["name_zh"], style_prompt=st["positive_prompt"],
                                      negative_prompt=st["negative_prompt"])
    return {"id": p["id"]}


@app.get("/api/projects/{pid}")
def get_project(pid: str, rev: int = -1):
    _p(pid)
    rt = store.runtime(pid)
    p = store.snapshot(pid)
    if rev == p.get("rev") and not rt.get("running"):
        return {"unchanged": True, "rev": rev, "running": False}
    out = {k: v for k, v in p.items() if k != "llm_messages"}
    out["running"] = rt.get("running", False)
    out["media_mode"] = settings.media_mode()
    out["runs"] = runs.list_runs(pid, 8)
    return out


@app.delete("/api/projects/{pid}")
def delete_project(pid: str):
    store.delete_project(pid)
    return {"ok": True}


@app.post("/api/projects/{pid}/chat")
def chat(pid: str, body: dict = Body(...)):
    p = _p(pid)
    text = (body.get("text") or "").strip()
    atts = [u for u in p.get("uploads", []) if u["path"] in (body.get("attachments") or [])]
    if not text and not atts:
        raise HTTPException(400, "内容为空")
    if not p.get("brief") and text:
        with store.edit(pid) as px:
            px["brief"] = text
    return _busy(orch.start_turn(pid, text or "（见附件）", body.get("mode", "create"), body.get("skill", ""), atts))


@app.post("/api/projects/{pid}/cancel")
def cancel(pid: str):
    store.runtime(pid)["cancel"] = True
    return {"ok": True}


@app.post("/api/projects/{pid}/upload")
async def upload(pid: str, file: UploadFile = File(...), note: str = Form("")):
    _p(pid)
    data = await file.read()
    return pipeline.add_upload(pid, file.filename or "file", data, note)


@app.patch("/api/projects/{pid}/settings")
def patch_settings(pid: str, body: dict = Body(...)):
    with store.edit(pid) as p:
        st = p["settings"]
        for k in ("aspect", "target_duration", "narrative_mode", "style_prompt", "negative_prompt",
                  "narrator_voice", "chain_last_frame"):
            if k in body:
                st[k] = body[k]
        if body.get("style_id"):
            s = sk.style(body["style_id"])
            if s:
                st.update(style_id=s["id"], style_name=s["name_zh"], style_prompt=s["positive_prompt"], negative_prompt=s["negative_prompt"])
        if "title" in body:
            p["title"] = body["title"]
        return st


@app.patch("/api/projects/{pid}/script")
def patch_script(pid: str, body: dict = Body(...)):
    with store.edit(pid) as p:
        p["script"] = body
    return {"ok": True}


# ------------------------------------------------------------------ anchors
@app.patch("/api/projects/{pid}/anchors/{aid}")
def patch_anchor(pid: str, aid: str, body: dict = Body(...)):
    with store.edit(pid) as p:
        a = next((x for x in p["anchors"] if x["id"] == aid), None)
        if not a:
            raise HTTPException(404)
        old_name = a["name"]
        for k in ("name", "description", "visual_prompt", "voice", "locked", "type"):
            if k in body:
                a[k] = body[k]
        if "image" in body and body["image"] in a.get("history", []) + ([a.get("upload")] if a.get("upload") else []):
            a["image"] = body["image"]
        if a["name"] != old_name:
            for s in p["shots"]:
                s["characters"] = [a["name"] if c == old_name else c for c in s.get("characters", [])]
                s["props"] = [a["name"] if c == old_name else c for c in s.get("props", [])]
                if s.get("scene") == old_name:
                    s["scene"] = a["name"]
                if s.get("speaker") == old_name:
                    s["speaker"] = a["name"]
        return a


@app.post("/api/projects/{pid}/anchors")
def add_anchor(pid: str, body: dict = Body(...)):
    res = pipeline.apply_anchors(pid, {"anchors": [body]})
    return res[-1]


@app.delete("/api/projects/{pid}/anchors/{aid}")
def delete_anchor(pid: str, aid: str):
    with store.edit(pid) as p:
        p["anchors"] = [a for a in p["anchors"] if a["id"] != aid]
    return {"ok": True}


@app.post("/api/projects/{pid}/anchors/{aid}/image")
async def anchor_image(pid: str, aid: str, file: UploadFile = File(...)):
    item = pipeline.add_upload(pid, file.filename or "ref.png", await file.read(), note=f"锚点 {aid} 参考图")
    with store.edit(pid) as p:
        a = next((x for x in p["anchors"] if x["id"] == aid), None)
        if not a:
            raise HTTPException(404)
        a.update(image=item["path"], upload=item["path"], uploaded=True, locked=True)
        a.setdefault("status", {})["image"] = "done"
        a.setdefault("history", []).append(item["path"])
        for s in p["shots"]:
            if a["name"] in s.get("characters", []) + s.get("props", []) + [s.get("scene")] and s.get("keyframe"):
                s.setdefault("status", {})["keyframe"] = "stale"
        return a


@app.post("/api/projects/{pid}/anchors/{aid}/library")
def anchor_to_library(pid: str, aid: str):
    return pipeline.save_to_library(pid, aid)


# ------------------------------------------------------------------ shots
_SHOT_FIELDS = ("shot_size", "angle", "movement", "duration", "action", "dialogue", "speaker", "narration",
                "image_prompt", "video_prompt", "characters", "scene", "props", "transition")


@app.patch("/api/projects/{pid}/shots/{sid}")
def patch_shot(pid: str, sid: str, body: dict = Body(...)):
    with store.edit(pid) as p:
        s = next((x for x in p["shots"] if x["id"] == sid), None)
        if not s:
            raise HTTPException(404)
        for k in _SHOT_FIELDS:
            if k in body:
                if k == "dialogue" and body[k] != s.get(k):
                    s.pop("audio", None)
                if k == "narration" and body[k] != s.get(k):
                    s.pop("narr_audio", None)
                if k in ("image_prompt", "characters", "scene", "props") and body[k] != s.get(k) and s.get("keyframe"):
                    s.setdefault("status", {})["keyframe"] = "stale"
                s[k] = body[k]
        for k in ("keyframe", "video"):
            hist = s.get("history" if k == "keyframe" else "history_video", [])
            if k in body and body[k] in hist:
                s[k] = body[k]
                s.setdefault("status", {})[k] = "done"
        if "duration" in body:
            s["duration"] = int(max(2, min(15, int(body["duration"]))))
        p["output"] = {**p.get("output", {}), "stale": True}
        return s


@app.post("/api/projects/{pid}/shots")
def add_shot(pid: str, body: dict = Body(default={})):
    after = body.get("after")
    with store.edit(pid) as p:
        shot = {k: body.get(k, "") for k in _SHOT_FIELDS}
        shot.update(characters=body.get("characters", []), props=body.get("props", []),
                    duration=int(body.get("duration") or 4), shot_size=body.get("shot_size") or "中景",
                    angle=body.get("angle") or "平视", movement=body.get("movement") or "固定", status={},
                    transition=body.get("transition") or "切")
        idx = next((i + 1 for i, s in enumerate(p["shots"]) if s["id"] == after), len(p["shots"]))
        p["shots"].insert(idx, shot)
        # renumber, keeping media file links intact
        for i, s in enumerate(p["shots"], 1):
            s["id"] = f"S{i:02d}"
        p["output"] = {**p.get("output", {}), "stale": True}
        return p["shots"][idx]


@app.delete("/api/projects/{pid}/shots/{sid}")
def delete_shot(pid: str, sid: str):
    with store.edit(pid) as p:
        p["shots"] = [s for s in p["shots"] if s["id"] != sid]
        for i, s in enumerate(p["shots"], 1):
            s["id"] = f"S{i:02d}"
        p["output"] = {**p.get("output", {}), "stale": True}
    return {"ok": True}


@app.post("/api/projects/{pid}/shots/reorder")
def reorder(pid: str, body: dict = Body(...)):
    order = body.get("order") or []
    with store.edit(pid) as p:
        by = {s["id"]: s for s in p["shots"]}
        p["shots"] = [by[i] for i in order if i in by] + [s for s in p["shots"] if s["id"] not in order]
        for i, s in enumerate(p["shots"], 1):
            s["id"] = f"S{i:02d}"
        p["output"] = {**p.get("output", {}), "stale": True}
    return {"ok": True}


# ------------------------------------------------------------------ direct actions (buttons)
def _capped(pid: str, label: str, kwargs: dict, fn):
    """Every QA / repair run gets its own spending cap on top of the project cap (spec §5.4, R7)."""
    cap = float(kwargs.get("run_cap_cny") or settings.load().get("run_cap_cny") or 60)
    with qa.budget_run(pid, cap, label):
        return fn()



ACTIONS = {
    "design_anchors": ("主体设计师 · 提取锚点", lambda r, **k: r.design_anchors(k.get("instruction", ""))),
    "render_anchors": ("美术 · 生成主体设定图", lambda r, **k: _capped(r.pid, "生成主体设定图", k, lambda: r.render_anchor_images(k.get("ids"), k.get("force", False)))),
    "plan_storyboard": ("导演 · 规划分镜", lambda r, **k: r.plan_storyboard(k.get("instruction", ""))),
    "render_keyframes": ("摄影 · 生成分镜首帧", lambda r, **k: _capped(r.pid, "生成分镜首帧", k, lambda: r.render_keyframes(k.get("ids"), k.get("force", False)))),
    "synth": ("配音师 · 合成配音", lambda r, **k: r.synthesize_voice(k.get("ids"), k.get("force", False))),
    "render_videos": ("摄影 · 生成镜头视频", lambda r, **k: _capped(r.pid, "生成镜头视频", k, lambda: r.render_shot_videos(k.get("ids"), k.get("force", False), k.get("mode")))),
    "review_shots": ("质检 · 全量分镜QA", lambda r, **k: _capped(r.pid, "全量分镜QA", k, lambda: pipeline.review_all_shots(r.pid, k.get("ids"), progress=r.progress))),
    "remediate_shot": ("质检 · 修复单个分镜", lambda r, **k: _capped(r.pid, f"修复 {k['shot_id']}", k, lambda: pipeline.remediate_shot(r.pid, k["shot_id"], num_candidates=int(k.get("candidates", 1))))),
    "rescore_shot": ("质检 · 按新规则复评候选", lambda r, **k: _capped(r.pid, f"复评 {k['shot_id']}", k, lambda: pipeline.rescore_shot(r.pid, k["shot_id"]))),
    "fix_timing": ("质检 · 旁白时序检查与修复", lambda r, **k: _capped(r.pid, f"时序 {k['shot_id']}", k, lambda: pipeline.fix_narration_timing(r.pid, k["shot_id"]))),
    "assemble": ("剪辑师 · 合成成片", lambda r, **k: r.assemble_film(k.get("subtitles"))),
    "run_production": ("制片 · 一键成片", lambda r, **k: r.run_production(k.get("from_step", "anchors"))),
}


@app.post("/api/projects/{pid}/action")
def action(pid: str, body: dict = Body(...)):
    _p(pid)
    name = body.get("action")
    if name not in ACTIONS:
        raise HTTPException(400, f"未知操作 {name}")
    label, fn = ACTIONS[name]
    kwargs = {k: v for k, v in body.items() if k != "action"}
    return _busy(orch.run_action(pid, label, lambda r: fn(r, **kwargs), kind=name, params=kwargs))


# ------------------------------------------------------------------ persistent runs (spec §10.1)
@app.get("/api/projects/{pid}/runs")
def list_runs(pid: str):
    _p(pid)
    return {"runs": runs.list_runs(pid), "pending_tasks": store.get(pid).get("pending_tasks") or {}}


@app.post("/api/projects/{pid}/runs/{run_id}/resume")
def resume_run(pid: str, run_id: str):
    _p(pid)
    run = runs.get(pid, run_id)
    if not run:
        raise HTTPException(404, "运行不存在")
    if run["status"] not in (runs.INTERRUPTED, runs.FAILED, runs.CANCELLED):
        raise HTTPException(400, f"该运行状态为 {run['status']}，无需继续")
    kind = run.get("kind")
    if kind not in ACTIONS:
        raise HTTPException(400, "这类运行不能自动继续，请重新发起")
    kwargs = dict(run.get("params") or {})
    _item_prefix = {"review_shots": ("review:", "shots"), "render_videos": ("video:", "shots"),
                    "render_keyframes": ("keyframe:", "shots"), "render_anchors": ("anchor:", "anchors")}
    if kind in _item_prefix:            # only the items not finished last time
        pfx, col = _item_prefix[kind]
        done = {i.split(":", 1)[1] for i in run.get("done_items") or [] if i.startswith(pfx)}
        ids = kwargs.get("ids") or [x["id"] for x in store.get(pid)[col]]
        kwargs["ids"] = [i for i in ids if i not in done]
        if not kwargs["ids"]:
            runs.finish(pid, run_id, runs.DONE, result={"note": "全部项目已完成"})
            return {"ok": True, "nothing_left": True}
    label, fn = ACTIONS[kind]
    return _busy(orch.run_action(pid, f"{label}（继续）", lambda r: fn(r, **kwargs), kind=kind, params=kwargs,
                                 resume_of=run_id))


@app.post("/api/projects/{pid}/shots/{sid}/video")
async def upload_shot_video(pid: str, sid: str, file: UploadFile = File(...)):
    _p(pid)
    try:
        return pipeline.upload_shot_video(pid, sid, file.filename or "clip.mp4", await file.read())
    except KeyError:
        raise HTTPException(404, "分镜不存在")


@app.post("/api/projects/{pid}/shots/{sid}/use_candidate")
def use_candidate(pid: str, sid: str, body: dict = Body(...)):
    _p(pid)
    try:
        return pipeline.use_candidate(pid, sid, int(body.get("attempt")), body.get("reviewer", ""))
    except KeyError:
        raise HTTPException(404, "分镜不存在")
    except (TypeError, ValueError) as e:
        raise HTTPException(400, str(e))


@app.patch("/api/projects/{pid}/meta")
def patch_meta(pid: str, body: dict = Body(...)):
    _p(pid)
    allowed = {k: v for k, v in body.items() if k in ("source_project", "title")}
    if "source_project" in allowed and allowed["source_project"]:
        _p(allowed["source_project"])
    with store.edit(pid) as px:
        px.update(allowed)
    return {"ok": True, **allowed}


# ------------------------------------------------------------------ V1 / V2 blind comparison (spec §8.3)
@app.get("/api/projects/{pid}/ab")
def ab_state(pid: str):
    _p(pid)
    try:
        return ab.state(pid)
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.post("/api/projects/{pid}/ab/{sid}")
def ab_choose(pid: str, sid: str, body: dict = Body(...)):
    _p(pid)
    try:
        return ab.choose(pid, sid, body.get("choice", ""), body.get("reason", ""), body.get("reviewer", ""))
    except KeyError:
        raise HTTPException(404, "该镜头没有可对比的两个版本")
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.post("/api/projects/{pid}/ab_export")
def ab_export(pid: str):
    _p(pid)
    return {"ok": True, "path": str(ab.export(pid))}


# ------------------------------------------------------------------ calibration (spec §5.5)
@app.get("/api/calibration")
def calibration_report():
    return calibration.summarize()


# ------------------------------------------------------------------ homepage covers (spec §3)
@app.get("/api/covers")
def covers_status():
    return covers_tool.status()


@app.post("/api/covers/generate")
def covers_generate(body: dict = Body(default={})):
    ids = body.get("skills") or None
    if ids and any(i not in covers_tool.skill_ids() for i in ids):
        raise HTTPException(400, "未知技能")
    if not covers_tool.generate_async(ids, int(body.get("n", 3))):
        raise HTTPException(409, "封面正在生成中")
    return {"ok": True}


@app.post("/api/covers/select")
def covers_select(body: dict = Body(...)):
    try:
        return covers_tool.select(body.get("skill", ""), body.get("file", ""), body.get("reviewer", ""))
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.get("/covers/candidates/{skill}/{name}")
def cover_candidate(skill: str, name: str):
    f = (covers_tool.CAND_DIR / skill / name).resolve()
    if covers_tool.CAND_DIR.resolve() not in f.parents or not f.exists():
        raise HTTPException(404)
    return FileResponse(f)


# ------------------------------------------------------------------ V3 clone, bundle & Eval Studio bridge (V3 §5.3, §5.4, §6)
@app.post("/api/projects/{pid}/clone")
def clone_project(pid: str, body: dict = Body(default={})):
    _p(pid)
    cloned = pipeline.clone_project_v3(
        pid,
        title=str(body.get("title") or ""),
        keep_keyframes=bool(body.get("keep_keyframes", True)),
        keep_voices=bool(body.get("keep_voices", True)),
    )
    return {"id": cloned["id"], "title": cloned["title"], "source_project": cloned["source_project"]}


@app.get("/api/projects/{pid}/bundle.zip")
def download_bundle(pid: str):
    _p(pid)
    data = pipeline.export_bundle_zip(pid)
    return Response(
        content=data,
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{pid}_bundle.zip"'},
    )


@app.post("/api/projects/{pid}/export_eval")
def export_eval(pid: str, body: dict = Body(default={})):
    _p(pid)
    return eval_bridge.export_jsonl(pid, body.get("out_path") or None)


@app.get("/api/projects/{pid}/export_eval.jsonl")
def download_eval_jsonl(pid: str):
    _p(pid)
    res = eval_bridge.export_jsonl(pid)
    return FileResponse(res["path"], media_type="application/x-ndjson", filename=f"{pid}_eval_export.jsonl")


# ------------------------------------------------------------------ V3 model capability probe (V3 §2.2)
@app.get("/api/model_probe")
def get_model_probe():
    return {"job": dict(probe_models.STATE), "report": probe_models.load_cached(),
            "warnings": settings.model_warnings()}


@app.post("/api/model_probe")
def run_model_probe(body: dict = Body(default={})):
    if not probe_models.probe_async(apply=bool(body.get("apply", True))):
        raise HTTPException(409, "模型能力探测正在进行中")
    return {"ok": True}


# ------------------------------------------------------------------ model comparison (spec §11, V3 §3.1)
@app.get("/api/model_compare")
def mc_status():
    r = model_compare.latest()
    return {"job": dict(model_compare.STATE), "latest": r and {**{k: r.get(k) for k in ("run_id", "project", "models", "resolution",
                                                                                       "spent_cny", "error", "routes_applied", "started", "ended")},
                                                                "items": model_compare.blind_view(r),
                                                                "revealed": [{"type": i["type"], "left_model": i["left_model"],
                                                                              "clips": i["clips"]} for i in r.get("items", [])]
                                                                if len(r.get("choices") or {}) >= len(r.get("items") or [1]) else None},
            "routes": settings.load().get("video_model_routes") or {}}


@app.post("/api/model_compare/run")
def mc_run(body: dict = Body(...)):
    _p(body.get("project", ""))
    models = body.get("models")
    if isinstance(models, str) and models.strip():
        models = [x.strip() for x in models.split(",") if x.strip()]
    if not model_compare.run_async(body["project"], float(body.get("budget", 60)), models=models,
                                   resolution=str(body.get("resolution") or "1080P")):
        raise HTTPException(409, "对比正在进行中")
    return {"ok": True}


@app.post("/api/model_compare/{run_id}/choose")
def mc_choose(run_id: str, body: dict = Body(...)):
    try:
        return model_compare.choose(run_id, body.get("type", ""), body.get("choice", ""), body.get("reason", ""))
    except KeyError:
        raise HTTPException(404)
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.post("/api/model_compare/{run_id}/apply")
def mc_apply(run_id: str):
    try:
        return {"routes": model_compare.apply_routes(run_id)}
    except KeyError:
        raise HTTPException(404)


@app.get("/model_compare/{run_id}/{name}")
def mc_file(run_id: str, name: str):
    f = (model_compare.BASE / run_id / name).resolve()
    if model_compare.BASE.resolve() not in f.parents or not f.exists():
        raise HTTPException(404)
    return FileResponse(f)


# ------------------------------------------------------------------ service status and stop (spec §10.2)
def _active_runs() -> list[dict]:
    out = []
    for pdir in store.PROJECTS_DIR.glob("*"):
        if store.runtime(pdir.name).get("running"):
            rid = store.runtime(pdir.name).get("run_id")
            run = runs.get(pdir.name, rid) if rid else None
            out.append({"project": pdir.name, "run": run and {k: run.get(k) for k in ("id", "label", "progress", "started", "cost_used")}})
    if covers_tool.STATE["running"]:
        out.append({"project": "", "run": {"label": "首页封面生成", "progress": dict(covers_tool.STATE)}})
    if model_compare.STATE["running"]:
        out.append({"project": "", "run": {"label": "模型对比", "progress": dict(model_compare.STATE)}})
    if probe_models.STATE["running"]:
        out.append({"project": "", "run": {"label": "模型能力探测", "progress": dict(probe_models.STATE)}})
    return out


def _today_spend() -> float:
    start = time.mktime(time.localtime()[:3] + (0, 0, 0, 0, 0, -1))
    total = 0.0
    for pdir in store.PROJECTS_DIR.glob("*"):
        if not (pdir / "project.json").exists():
            continue
        try:
            for c in store.get(pdir.name).get("api_calls") or []:
                if float(c.get("ts") or 0) >= start:
                    total += float(c.get("est_cost_cny") or 0)
        except Exception:
            continue
    return round(total, 2)


@app.get("/api/service")
def service_status():
    return {"pid": os.getpid(), "started": STARTED, "uptime_s": round(time.time() - STARTED), "active": _active_runs(),
            "today_spend_cny": _today_spend(), "stop_requested": SERVICE["stop_requested"],
            "startup": SERVICE.get("startup") or {}, "media_mode": settings.media_mode()}


def _exit_soon(delay: float = 1.0):
    threading.Timer(delay, lambda: os._exit(0)).start()


@app.post("/api/service/stop")
def service_stop(body: dict = Body(default={})):
    """Refuse to stop while work is running, unless asked to wait for it (spec §10.2)."""
    active = _active_runs()
    if body.get("when") == "after_runs":
        SERVICE["stop_requested"] = True

        def wait():
            while _active_runs():
                time.sleep(3)
            os._exit(0)
        threading.Thread(target=wait, daemon=True).start()
        return {"ok": True, "waiting_for": len(active)}
    if active:
        raise HTTPException(409, f"有 {len(active)} 个运行正在进行，停止会中断它们。可选择“等待当前运行结束后停止”。")
    if body.get("dry_run"):
        return {"ok": True, "dry_run": True}
    _exit_soon()
    return {"ok": True, "stopping": True}


# ------------------------------------------------------------------ manual review (spec §9.3.1)
@app.get("/api/projects/{pid}/review")
def review_queue(pid: str):
    _p(pid)
    return pipeline.review_queue(pid)


@app.post("/api/projects/{pid}/shots/{sid}/review")
def review_shot(pid: str, sid: str, body: dict = Body(...)):
    _p(pid)
    if store.runtime(pid).get("running"):
        raise HTTPException(409, "Agent 正在工作中，请稍候或先点击停止")
    try:
        rec = pipeline.human_review(pid, sid, body.get("decision", ""), attempt=body.get("attempt"),
                                    reason=body.get("reason", ""), reviewer=body.get("reviewer", ""),
                                    fix_request=body.get("fix_request", ""))
    except KeyError:
        raise HTTPException(404, "分镜不存在")
    except ValueError as e:
        raise HTTPException(400, str(e))
    started = False
    if body.get("decision") == "fail" and body.get("regenerate"):
        label, fn = ACTIONS["remediate_shot"]
        started = orch.run_action(pid, label, lambda r: fn(r, shot_id=sid))
    return {"ok": True, "record": rec, "regenerating": started}


@app.post("/api/projects/{pid}/bgm")
async def bgm(pid: str, file: UploadFile = File(...)):
    item = pipeline.add_upload(pid, file.filename or "bgm.mp3", await file.read(), note="背景音乐")
    with store.edit(pid) as p:
        p["bgm"] = item["path"]
        p["output"] = {**p.get("output", {}), "stale": True}
    return item


@app.delete("/api/projects/{pid}/bgm")
def del_bgm(pid: str):
    with store.edit(pid) as p:
        p["bgm"] = ""
    return {"ok": True}


# ------------------------------------------------------------------ library (资产)
@app.get("/api/library")
def get_library():
    return store.library()


@app.post("/api/projects/{pid}/library_import")
def library_import(pid: str, body: dict = Body(...)):
    return pipeline.import_library_anchor(pid, body["lib_id"])


@app.delete("/api/library/{lib_id}")
def library_delete(lib_id: str):
    store.library_save([x for x in store.library() if x["lib_id"] != lib_id])
    return {"ok": True}


@app.exception_handler(Exception)
def on_error(request, exc):  # noqa: ARG001
    return JSONResponse({"detail": str(exc)[:500]}, status_code=500)
