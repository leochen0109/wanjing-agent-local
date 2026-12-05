"""制片人 (Producer) agent: the conversational entry point of Agent mode.

It talks with the user, and drives the specialist agents and production steps
through function calling. Runs in a background thread per user message; the UI
follows progress through the project's chat transcript (store.chat_*)."""
from __future__ import annotations

import inspect
import json
import threading
import time
import traceback

from .. import llm, pipeline, qa, runs, settings, store
from . import crew
from . import skills as sk

SYSTEM = """你是「万镜 Agent」的制片人，一个本地运行的 AI 视频创作智能体（复刻阿里云万镜一刻的 Agent 模式）。
你带领一支多 Agent 团队：编剧、主体设计师（锚点）、导演/分镜师、提示词工程师、摄影（图/视频生成）、配音师、剪辑师、质检。
你通过调用工具让团队干活，用户在右侧面板能实时看到 剧本 / 主体 / 故事板 / 成片。

标准流水线（一键成片）：
  write_script → design_anchors → run_production(from_step="anchors")
  其中 run_production 会依次完成：主体设定图 → 分镜规划+提示词 → 分镜首帧 → 配音 → 镜头视频 → 剪辑合成。

工作原则：
1. 用户给出创意/剧本后，先用一两句话说明你的计划（片名方向、风格、画幅、时长、镜头数量级），然后立即开始调用工具，不要等待确认。
   只有当需求严重缺失（例如只说了"做个视频"）时，才先问一个最关键的问题。
2. 默认一口气完成整条流水线直到出成片；如果用户说"先出剧本/先看分镜/一步一步来"，就做到那一步停下，总结并询问是否继续。
3. 用户上传了图片：商品/人物/场景照片应通过 create_anchor_from_upload 变成锁定的主体锚点（在 design_anchors 之后调用，名字与剧本保持一致）；
   用户上传了文本：它就是剧本/小说素材，交给 write_script；上传了音频：用 set_bgm 设为配乐。
4. 修改时只返工受影响的部分：改剧本→write_script(instruction)；改角色外观→edit_anchor(rerender=true) 后重画相关分镜；
   改某个镜头→edit_shot(rerender=...)；最后 assemble_film 重新合成。不要无谓地全部重做。
5. 模式为「图片」时用 quick_image，「视频」时用 quick_video，不走完整流水线。
6. 每个阶段完成后用简短中文汇报结果（不要复述全部内容，用户能在面板里看到）；最后告诉用户成片已就绪，并给出 1-2 条可以继续优化的建议。
7. 工具报错时，读懂错误并给用户可行的解决办法（例如 API Key 没配置 → 去设置页填写；模型不可用 → 在设置中换模型）。
8. 回答简洁，用中文，语气专业友好。"""


def _fn(name, desc, props=None, required=None):
    return {"type": "function", "function": {"name": name, "description": desc,
            "parameters": {"type": "object", "properties": props or {}, "required": required or []}}}


_IDS = {"type": "array", "items": {"type": "string"}}
TOOLS = [
    _fn("get_project_state", "查看当前项目的设置、剧本概要、主体锚点、分镜和成片状态。"),
    _fn("update_settings", "修改项目设置（画幅、时长、叙事方式、视觉风格）。", {
        "aspect": {"type": "string", "enum": ["16:9", "9:16", "1:1"]},
        "target_duration": {"type": "integer", "description": "目标总时长（秒）"},
        "narrative_mode": {"type": "string", "enum": ["dialogue", "narration", "first_person"]},
        "style_id": {"type": "string", "description": "风格预设 id，见 list_styles"},
        "style_prompt": {"type": "string", "description": "自定义画风提示词（英文或中文）"}}),
    _fn("list_styles", "列出可用的视觉风格预设。"),
    _fn("write_script", "编剧 Agent：根据创意写剧本，或按 instruction 修改现有剧本。", {
        "brief": {"type": "string", "description": "完整的创意/故事/素材文本"},
        "instruction": {"type": "string", "description": "额外要求或修改意见"}}),
    _fn("design_anchors", "主体设计师 Agent：从剧本提取/更新角色、场景、道具锚点（并为角色分配音色）。", {
        "instruction": {"type": "string"}}),
    _fn("create_anchor_from_upload", "把用户上传的图片设为锁定的主体锚点（如商品图、真人照、场景照）。", {
        "upload_path": {"type": "string"}, "type": {"type": "string", "enum": ["character", "scene", "prop"]},
        "name": {"type": "string", "description": "锚点名，需与剧本中的名字一致"},
        "description": {"type": "string", "description": "外观描述，留空则由视觉模型自动识别"},
        "restyle": {"type": "boolean", "description": "true=以上传图为参考按项目画风重绘设定图；false=直接使用原图"}},
        ["upload_path", "type", "name"]),
    _fn("edit_anchor", "修改一个主体锚点（外观、名称、音色、锁定），可选择立刻重画设定图。", {
        "anchor_id": {"type": "string"}, "name": {"type": "string"}, "description": {"type": "string"},
        "visual_prompt": {"type": "string"}, "voice": {"type": "string"}, "locked": {"type": "boolean"},
        "rerender": {"type": "boolean"}}, ["anchor_id"]),
    _fn("render_anchor_images", "为主体锚点生成设定图（角色三视图/场景空镜/道具特写）。", {"anchor_ids": _IDS, "force": {"type": "boolean"}}),
    _fn("plan_storyboard", "导演 + 提示词工程师：根据剧本和锚点规划分镜（景别/角度/运镜/时长/台词）并写好生图生视频提示词；带 instruction 时修改现有分镜。", {
        "instruction": {"type": "string"}}),
    _fn("edit_shot", "修改单个分镜字段，可选择重新生成首帧或视频。", {
        "shot_id": {"type": "string"}, "shot_size": {"type": "string"}, "angle": {"type": "string"}, "movement": {"type": "string"},
        "duration": {"type": "integer"}, "action": {"type": "string"}, "dialogue": {"type": "string"}, "speaker": {"type": "string"},
        "narration": {"type": "string"}, "image_prompt": {"type": "string"}, "video_prompt": {"type": "string"},
        "characters": _IDS, "scene": {"type": "string"}, "props": _IDS,
        "rerender": {"type": "string", "enum": ["none", "keyframe", "video", "both"]}}, ["shot_id"]),
    _fn("delete_shot", "删除一个分镜。", {"shot_id": {"type": "string"}}, ["shot_id"]),
    _fn("render_keyframes", "摄影 Agent：用锚点参考图为分镜生成首帧画面。", {"shot_ids": _IDS, "force": {"type": "boolean"}}),
    _fn("synthesize_voice", "配音 Agent：为台词和旁白合成配音（按角色音色）。", {"shot_ids": _IDS, "force": {"type": "boolean"}}),
    _fn("render_shot_videos", "摄影 Agent：把分镜生成视频（默认首帧图生视频，台词配音驱动口型）。", {
        "shot_ids": _IDS, "force": {"type": "boolean"},
        "mode": {"type": "string", "enum": ["i2v", "r2v", "animatic"], "description": "i2v 图生视频；r2v 参考图生视频；animatic 免费的动态分镜"}}),
    _fn("assemble_film", "剪辑 Agent：拼接所有镜头、混音、加字幕和配乐，导出成片。", {"subtitles": {"type": "boolean"}}),
    _fn("run_production", "一键执行从某一步开始的剩余全部流水线直到出成片。", {
        "from_step": {"type": "string", "enum": ["anchors", "storyboard", "keyframes", "videos", "assemble"]}}, ["from_step"]),
    _fn("set_bgm", "把用户上传的音频设为背景音乐。", {"upload_path": {"type": "string"}}, ["upload_path"]),
    _fn("quick_image", "图片模式：直接生成一张图片。", {"prompt": {"type": "string"}, "ref_paths": _IDS,
        "aspect": {"type": "string", "enum": ["16:9", "9:16", "1:1"]}}, ["prompt"]),
    _fn("quick_video", "视频模式：直接生成一段短视频（可指定首帧图）。", {"prompt": {"type": "string"},
        "image_path": {"type": "string"}, "duration": {"type": "integer"}}, ["prompt"]),
]

LABELS = {
    "get_project_state": "查看项目", "update_settings": "更新设置", "list_styles": "风格库",
    "write_script": "编剧 · 撰写剧本", "design_anchors": "主体设计师 · 提取锚点",
    "create_anchor_from_upload": "主体设计师 · 上传图转锚点", "edit_anchor": "主体设计师 · 修改锚点",
    "render_anchor_images": "美术 · 生成主体设定图", "plan_storyboard": "导演 · 规划分镜",
    "edit_shot": "导演 · 修改分镜", "delete_shot": "导演 · 删除分镜", "render_keyframes": "摄影 · 生成分镜首帧",
    "synthesize_voice": "配音师 · 合成配音", "render_shot_videos": "摄影 · 生成镜头视频",
    "assemble_film": "剪辑师 · 合成成片", "run_production": "制片 · 一键成片", "set_bgm": "剪辑师 · 设置配乐",
    "quick_image": "图片生成", "quick_video": "视频生成",
}


# ====================================================================== state summaries
def state_summary(p: dict) -> dict:
    sc = p.get("script") or {}
    return {
        "title": p.get("title"), "settings": p["settings"], "media_mode": settings.media_mode(),
        "script": {"title": sc.get("title"), "logline": sc.get("logline"), "scenes": len(sc.get("scenes") or []),
                   "lines": sum(len(s.get("lines") or []) for s in sc.get("scenes") or [])} if sc else None,
        "anchors": [{"id": a["id"], "type": a["type"], "name": a["name"], "has_image": bool(a.get("image")),
                     "locked": a.get("locked", False), "voice": a.get("voice", "")} for a in p["anchors"]],
        "shots": [{"id": s["id"], "size": s.get("shot_size"), "dur": s.get("duration"), "action": (s.get("action") or "")[:40],
                   "dialogue": (s.get("dialogue") or "")[:30], "keyframe": bool(s.get("keyframe")), "video": bool(s.get("video")),
                   "status": s.get("status", {})} for s in p["shots"]],
        "uploads": [{"path": u["path"], "name": u["name"], "kind": u["kind"]} for u in p.get("uploads", [])],
        "output": p.get("output"), "bgm": p.get("bgm"),
    }


# ====================================================================== tool implementations
class Runner:
    def __init__(self, pid: str):
        self.pid = pid
        self.entry_id: str | None = None

    def progress(self, done: int, total: int, label: str) -> None:
        runs.progress(self.pid, done, total, label)
        if self.entry_id:
            store.chat_update(self.pid, self.entry_id, progress={"done": done, "total": total, "label": label})

    # --- each returns a JSON-able dict for the LLM
    def get_project_state(self):
        return state_summary(store.snapshot(self.pid))

    def list_styles(self):
        return [{"id": s["id"], "name": s["name_zh"], "desc": s.get("subtitle_zh")} for s in sk.styles()]

    def update_settings(self, **kw):
        with store.edit(self.pid) as p:
            st = p["settings"]
            for k in ("aspect", "target_duration", "narrative_mode", "style_prompt"):
                if kw.get(k):
                    st[k] = kw[k]
            if kw.get("style_id"):
                s = sk.style(kw["style_id"])
                if s:
                    st.update(style_id=s["id"], style_name=s["name_zh"], style_prompt=s["positive_prompt"],
                              negative_prompt=s["negative_prompt"])
            if kw.get("style_prompt") and not kw.get("style_id"):
                st.update(style_id="custom", style_name="自定义")
            return {"settings": st}

    def write_script(self, brief: str = "", instruction: str = ""):
        p = store.get(self.pid)
        texts = [u.get("text", "") for u in p.get("uploads", []) if u["kind"] == "text"]
        full = "\n\n".join([brief or p.get("brief", "")] + texts)
        data = crew.write_script(p, full, instruction)
        sc = pipeline.apply_script(self.pid, data)
        n_lines = sum(len(s.get("lines", [])) for s in sc["scenes"])
        return {"title": sc.get("title"), "logline": sc.get("logline"), "scenes": len(sc["scenes"]), "lines": n_lines,
                "style": store.get(self.pid)["settings"].get("style_name")}

    def design_anchors(self, instruction: str = ""):
        data = crew.design_anchors(store.get(self.pid), instruction)
        anchors = pipeline.apply_anchors(self.pid, data)
        return {"anchors": [{"id": a["id"], "type": a["type"], "name": a["name"], "voice": a.get("voice", "")} for a in anchors]}

    def create_anchor_from_upload(self, upload_path: str, type: str, name: str, description: str = "", restyle: bool = False):  # noqa: A002
        src = store.abspath(self.pid, upload_path)
        if not src.exists():
            return {"error": f"找不到上传文件 {upload_path}"}
        if not description:
            try:
                description = crew.describe_upload(str(src), name).get("description", "")
            except Exception as e:  # noqa: BLE001
                description = f"（自动识别失败：{e}）以上传图片为准"
        with store.edit(self.pid) as p:
            ex = next((a for a in p["anchors"] if a["name"] == name), None)
            if not ex:
                n = sum(1 for a in p["anchors"] if a["type"] == type) + 1
                ex = {"id": f"{pipeline._PREFIX[type]}_{n}_u", "type": type, "name": name, "status": {}}
                if type == "character":
                    ex["voice"] = pipeline._default_voice(p, "")
                p["anchors"].append(ex)
            ex.update({"description": description, "visual_prompt": description, "upload": upload_path, "locked": True})
            if not restyle:
                ex.update({"image": upload_path, "uploaded": True})
                ex.setdefault("status", {})["image"] = "done"
            else:
                ex.update({"image": "", "uploaded": False})
                ex.setdefault("status", {})["image"] = "pending"
            aid = ex["id"]
        if restyle:
            pipeline.render_anchors(self.pid, [aid], force=True, progress=self.progress)
        return {"anchor_id": aid, "name": name, "description": description[:120]}

    def edit_anchor(self, anchor_id: str, rerender: bool = False, **kw):
        renamed = None
        with store.edit(self.pid) as p:
            a = next((x for x in p["anchors"] if x["id"] == anchor_id or x["name"] == anchor_id), None)
            if not a:
                return {"error": "找不到该锚点"}
            if kw.get("name") and kw["name"] != a["name"]:
                renamed = (a["name"], kw["name"])
            for k in ("name", "description", "visual_prompt", "voice"):
                if kw.get(k):
                    a[k] = kw[k]
            if kw.get("description") and not kw.get("visual_prompt"):
                a["visual_prompt"] = kw["description"]
            if "locked" in kw and kw["locked"] is not None:
                a["locked"] = bool(kw["locked"])
            if renamed:
                old, new = renamed
                for s in p["shots"]:
                    s["characters"] = [new if c == old else c for c in s.get("characters", [])]
                    s["props"] = [new if c == old else c for c in s.get("props", [])]
                    if s.get("scene") == old:
                        s["scene"] = new
                    if s.get("speaker") == old:
                        s["speaker"] = new
            aid = a["id"]
            name = a["name"]
            affected = [s["id"] for s in p["shots"] if name in (s.get("characters", []) + s.get("props", []) + [s.get("scene")])]
        res = {"anchor_id": aid, "affected_shots": affected}
        if rerender:
            res["render"] = pipeline.render_anchors(self.pid, [aid], force=True, progress=self.progress)
            with store.edit(self.pid) as p:
                for s in p["shots"]:
                    if s["id"] in affected and s.get("keyframe"):
                        s.setdefault("status", {})["keyframe"] = "stale"
            res["note"] = "相关分镜首帧已标记为待更新，可调用 render_keyframes 重画"
        return res

    def render_anchor_images(self, anchor_ids=None, force=False):
        return pipeline.render_anchors(self.pid, anchor_ids, force, self.progress)

    def plan_storyboard(self, instruction: str = ""):
        p = store.get(self.pid)
        if not p.get("script"):
            return {"error": "还没有剧本，请先 write_script"}
        if not p["anchors"]:
            self.design_anchors()
            p = store.get(self.pid)
        data = crew.plan_storyboard(p, instruction)
        self.progress(1, 2, "提示词工程师撰写提示词")
        shots = pipeline.apply_storyboard(self.pid, data)
        self.progress(2, 2, "分镜完成")
        return {"shots": len(shots), "total_duration": sum(s["duration"] for s in shots),
                "list": [f"{s['id']} {s['shot_size']} {s['duration']}s {s['action'][:24]}" for s in shots]}

    def edit_shot(self, shot_id: str, rerender: str = "none", **kw):
        with store.edit(self.pid) as p:
            s = next((x for x in p["shots"] if x["id"] == shot_id), None)
            if not s:
                return {"error": "找不到该分镜"}
            visual_changed = False
            for k, v in kw.items():
                if v is None or k not in ("shot_size", "angle", "movement", "duration", "action", "dialogue", "speaker",
                                          "narration", "image_prompt", "video_prompt", "characters", "scene", "props"):
                    continue
                if k in ("shot_size", "angle", "action", "image_prompt", "characters", "scene", "props") and s.get(k) != v:
                    visual_changed = True
                s[k] = v
                if k == "dialogue":
                    s.pop("audio", None)
                if k == "narration":
                    s.pop("narr_audio", None)
            if visual_changed and not kw.get("image_prompt") and kw.get("action"):
                s["image_prompt"] = f"{s.get('shot_size')}，{s.get('angle')}：{kw['action']}"
            if visual_changed and s.get("keyframe"):
                s.setdefault("status", {})["keyframe"] = "stale"
            p["output"] = {**p.get("output", {}), "stale": True}
        res = {"shot_id": shot_id}
        if rerender in ("keyframe", "both"):
            res["keyframe"] = pipeline.render_keyframes(self.pid, [shot_id], force=True, progress=self.progress)
        if rerender in ("video", "both"):
            res["video"] = pipeline.render_videos(self.pid, [shot_id], force=True, progress=self.progress)
        return res

    def delete_shot(self, shot_id: str):
        with store.edit(self.pid) as p:
            p["shots"] = [s for s in p["shots"] if s["id"] != shot_id]
            p["output"] = {**p.get("output", {}), "stale": True}
        return {"deleted": shot_id}

    def render_keyframes(self, shot_ids=None, force=False):
        return pipeline.render_keyframes(self.pid, shot_ids, force, self.progress)

    def synthesize_voice(self, shot_ids=None, force=False):
        return pipeline.synth_voices(self.pid, shot_ids, force, self.progress)

    def render_shot_videos(self, shot_ids=None, force=False, mode=None):
        return pipeline.render_videos(self.pid, shot_ids, force, self.progress, mode=mode)

    def assemble_film(self, subtitles=None):
        out = pipeline.assemble(self.pid, subtitles, self.progress)
        return {"video": out["video"], "duration": out["duration"], "real_video_shots": out["real_shots"], "shots": out["shots"]}

    def run_production(self, from_step: str = "anchors"):
        order = ["anchors", "storyboard", "keyframes", "videos", "assemble"]
        res = {}
        start = order.index(from_step) if from_step in order else 0
        has_run = bool((store.get(self.pid).get("cost") or {}).get("run"))
        cap = float(settings.load().get("run_cap_cny") or 60.0)

        def _exec():
            for step in order[start:]:
                pipeline._check(self.pid)
                if step == "anchors":
                    if not store.get(self.pid)["anchors"]:
                        self.design_anchors()
                    res["anchors"] = pipeline.render_anchors(self.pid, progress=self.progress)
                elif step == "storyboard":
                    if not store.get(self.pid)["shots"]:
                        res["storyboard"] = self.plan_storyboard()
                elif step == "keyframes":
                    res["keyframes"] = pipeline.render_keyframes(self.pid, progress=self.progress)
                elif step == "videos":
                    pipeline.synth_voices(self.pid, progress=self.progress)
                    res["videos"] = pipeline.render_videos(self.pid, progress=self.progress)
                elif step == "assemble":
                    out = pipeline.assemble(self.pid, progress=self.progress)
                    res["film"] = {"video": out["video"], "duration": out["duration"], "real_video_shots": out["real_shots"]}
            return res

        if has_run:
            return _exec()
        with qa.budget_run(self.pid, cap, "一键成片"):
            return _exec()

    def set_bgm(self, upload_path: str):
        with store.edit(self.pid) as p:
            p["bgm"] = upload_path
            p["output"] = {**p.get("output", {}), "stale": True}
        return {"bgm": upload_path}

    def quick_image(self, prompt: str, ref_paths=None, aspect=None):
        path = pipeline.quick_image(self.pid, prompt, ref_paths, aspect)
        return {"image": path}

    def quick_video(self, prompt: str, image_path=None, duration=5):
        path = pipeline.quick_video(self.pid, prompt, image_path, int(duration or 5))
        return {"video": path}


# ====================================================================== the loop
def _trim_history(msgs: list[dict], keep: int = 48) -> list[dict]:
    if len(msgs) <= keep:
        return msgs
    cut = msgs[-keep:]
    while cut and cut[0].get("role") != "user":
        cut = cut[1:]
    return cut


def _user_context(p: dict, text: str, mode: str, skill: str, attachments: list[dict]) -> str:
    st = p["settings"]
    lines = [f"[模式：{ {'create':'创作','image':'图片','video':'视频','music':'音乐'}.get(mode, '创作') }]"]
    s = sk.SKILL_MAP.get(skill)
    if s:
        lines.append(f"[技能：/{s['name']}]")
    lines.append(f"[项目设置：画幅 {st['aspect']}，目标时长 {st['target_duration']}s，叙事 {st['narrative_mode']}，风格 {st.get('style_name') or '未定'}；"
                 f"生成模式：{'真实模型' if settings.media_mode() == 'real' else '模拟（未配置 DashScope Key，画面为占位图）'}]")
    for a in attachments:
        lines.append(f"[附件：{a['kind']} {a['name']} → upload_path={a['path']}]")
    lines.append(text)
    return "\n".join(lines)


def run_turn(pid: str, text: str, mode: str = "create", skill: str = "", attachments: list[dict] | None = None) -> None:
    rt = store.runtime(pid)
    rt.update(running=True, cancel=False)
    runner = Runner(pid)
    run = runs.start(pid, "agent_turn", f"Agent：{text[:30]}", {"mode": mode, "skill": skill})
    status, err = runs.DONE, ""
    try:
        p = store.get(pid)
        history = _trim_history(p.get("llm_messages", []))
        user_msg = {"role": "user", "content": _user_context(p, text, mode, skill, attachments or [])}
        history.append(user_msg)
        for _ in range(18):
            if rt.get("cancel"):
                store.chat_add(pid, {"role": "assistant", "text": "已停止。"})
                break
            r = llm.chat([{"role": "system", "content": SYSTEM}] + history, tools=TOOLS, temperature=0.5)
            asst = {"role": "assistant", "content": r["content"] or ""}
            if r["tool_calls"]:
                asst["tool_calls"] = [{"id": c["id"], "type": "function",
                                       "function": {"name": c["name"], "arguments": c["arguments"]}} for c in r["tool_calls"]]
            history.append(asst)
            if r["content"].strip():
                store.chat_add(pid, {"role": "assistant", "text": r["content"].strip()})
            if not r["tool_calls"]:
                break
            for c in r["tool_calls"]:
                try:
                    args = json.loads(c["arguments"] or "{}")
                except Exception:
                    args = {}
                eid = store.chat_add(pid, {"role": "tool", "name": c["name"], "label": LABELS.get(c["name"], c["name"]),
                                           "args": args, "status": "running", "started": time.time()})
                runner.entry_id = eid
                t0 = time.time()
                try:
                    if rt.get("cancel"):
                        raise pipeline.Cancelled()
                    fn = getattr(runner, c["name"], None) if not c["name"].startswith("_") else None
                    if not fn or c["name"] not in LABELS:
                        raise RuntimeError(f"未知工具 {c['name']}")
                    sig = inspect.signature(fn)
                    if not any(pp.kind == pp.VAR_KEYWORD for pp in sig.parameters.values()):
                        args = {k: v for k, v in args.items() if k in sig.parameters}
                    result = fn(**args)
                    ok = not (isinstance(result, dict) and result.get("error"))
                    store.chat_update(pid, eid, status="done" if ok else "failed", result=result,
                                      elapsed=round(time.time() - t0, 1))
                except pipeline.Cancelled:
                    result = {"error": "用户已取消"}
                    store.chat_update(pid, eid, status="cancelled", result=result)
                except Exception as e:  # noqa: BLE001
                    traceback.print_exc()
                    result = {"error": str(e)[:600]}
                    store.chat_update(pid, eid, status="failed", result=result, elapsed=round(time.time() - t0, 1))
                history.append({"role": "tool", "tool_call_id": c["id"],
                                "content": json.dumps(result, ensure_ascii=False)[:6000]})
            with store.edit(pid) as px:
                px["llm_messages"] = history
        with store.edit(pid) as px:
            px["llm_messages"] = history
    except llm.LLMError as e:
        status, err = runs.FAILED, str(e)
        store.chat_add(pid, {"role": "assistant", "text": f"⚠️ {e}", "error": True})
    except Exception as e:  # noqa: BLE001
        status, err = runs.FAILED, str(e)
        traceback.print_exc()
        store.chat_add(pid, {"role": "assistant", "text": f"⚠️ 出错了：{e}", "error": True})
    finally:
        if rt.get("cancel"):
            status = runs.CANCELLED
        runs.finish(pid, run["id"], status, error=err)
        rt.update(running=False, cancel=False)


def start_turn(pid: str, text: str, mode: str = "create", skill: str = "", attachments: list[dict] | None = None) -> bool:
    rt = store.runtime(pid)
    if rt.get("running"):
        return False
    store.chat_add(pid, {"role": "user", "text": text, "mode": mode, "skill": skill, "attachments": attachments or []})
    rt["running"] = True
    threading.Thread(target=run_turn, args=(pid, text, mode, skill, attachments), daemon=True).start()
    return True


def run_action(pid: str, label: str, fn, *args, kind: str = "", params: dict | None = None,
               resume_of: str = "", **kwargs) -> bool:
    """Run a direct UI action (button on a card) in the background, shown in the chat as a tool card.
    Every action is a persistent run (spec §10.1) so it survives a refresh and can be continued."""
    rt = store.runtime(pid)
    if rt.get("running"):
        return False
    rt.update(running=True, cancel=False)
    run = runs.start(pid, kind or "action", label, params or {}, resume_of=resume_of)

    def work():
        runner = Runner(pid)
        eid = store.chat_add(pid, {"role": "tool", "name": "ui_action", "label": label, "status": "running",
                                   "started": time.time(), "run_id": run["id"]})
        runner.entry_id = eid
        t0 = time.time()
        try:
            res = fn(runner, *args, **kwargs)
            store.chat_update(pid, eid, status="done", result=res, elapsed=round(time.time() - t0, 1))
            runs.finish(pid, run["id"], runs.DONE, result=res)
        except pipeline.Cancelled:
            store.chat_update(pid, eid, status="cancelled")
            runs.finish(pid, run["id"], runs.CANCELLED)
        except Exception as e:  # noqa: BLE001
            traceback.print_exc()
            store.chat_update(pid, eid, status="failed", result={"error": str(e)[:500]})
            runs.finish(pid, run["id"], runs.FAILED, error=str(e))
        finally:
            rt.update(running=False, cancel=False)

    threading.Thread(target=work, daemon=True).start()
    return True
