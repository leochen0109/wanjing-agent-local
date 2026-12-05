"""Wan 3.0 vs Wan 2.7 comparison (spec §11).

    python -m app.tools.model_compare run [--project PID] [--budget 40]
    python -m app.tools.model_compare status

Three shot types (portrait, state change, scenic) are taken from an existing project: the same
first frame and video prompt go to both models at 720P, 5 s, no audio. Results, timings and errors
are kept in data/model_compare/<run_id>/results.json. The two clips of each type are shown blind
(random left/right); a choice for Wan 3.0 can then be turned into a route in
settings.video_model_routes. Lip-sync shots are never routed away from wan2.7-i2v.
"""
from __future__ import annotations

import argparse
import json
import random
import threading
import time
from pathlib import Path

from .. import settings, store
from ..pipeline import WIDE_SIZES, shot_type

BASE = settings.DATA_DIR / "model_compare"
MODELS = ("wan2.7-i2v", "wan3.0-video")
TYPES = ("portrait", "state_change", "scenic")
EST_COST = 0.35 * 5          # 720P, 5 s (Wan 3.0 price not published for this key: same estimate, marked)
STATE = {"running": False, "run_id": "", "done": 0, "total": 0, "error": ""}


def _read(p: Path, d):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return d


def _write(p: Path, data) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(p)


def pick_shots(pid: str) -> dict:
    """One shot per type that has a first frame; dialogue shots are skipped (they use lip-sync)."""
    p = store.get(pid)
    out = {}
    for s in p.get("shots", []):
        if not s.get("keyframe") or s.get("dialogue"):
            continue
        t = shot_type(s)
        if t == "other" and s.get("shot_size") in WIDE_SIZES:
            t = "scenic"
        if t in TYPES and t not in out:
            out[t] = s
    return out


def runs_list() -> list[dict]:
    if not BASE.exists():
        return []
    return [r for r in (_read(d / "results.json", None) for d in sorted(BASE.iterdir(), reverse=True)) if r]


def latest() -> dict | None:
    rs = runs_list()
    return rs[0] if rs else None


def run(pid: str, budget_cny: float = 60.0, models: tuple[str, str] | list[str] | None = None,
        resolution: str = "1080P") -> dict:
    from ..providers.dashscope import DashScope
    s = settings.load()
    if settings.media_mode(s) != "real":
        raise RuntimeError("模型对比需要真实模式（已配置 DashScope Key）")
    pair = list(models) if models and len(models) == 2 else list(MODELS)
    res_norm = (resolution or "1080P").upper()
    unit = (0.70 if "1080" in res_norm else 0.35) * 5
    shots = pick_shots(pid)
    missing = [t for t in TYPES if t not in shots]
    if missing:
        raise RuntimeError(f"项目 {pid} 中找不到这些类型的镜头：{missing}")
    rid = time.strftime("%Y%m%d-%H%M%S")
    d = BASE / rid
    res = {"run_id": rid, "project": pid, "models": pair, "resolution": res_norm, "started": time.time(),
           "spent_cny": 0.0, "budget_cny": budget_cny, "items": [], "choices": {}, "routes_applied": None}
    STATE.update(running=True, run_id=rid, done=0, total=len(TYPES) * len(pair), error="")
    try:
        for t in TYPES:
            sh = shots[t]
            kf = store.abspath(pid, sh["keyframe"])
            prompt = (sh.get("video_prompt") or sh.get("action", "")) + f" 镜头运动：{sh.get('movement', '固定')}。"
            side = random.choice(pair)
            item = {"type": t, "shot": sh["id"], "prompt": prompt, "left_model": side, "clips": {}}
            for m in pair:
                if res["spent_cny"] + unit > budget_cny:
                    raise RuntimeError(f"对比预算用尽：已用约 ¥{res['spent_cny']:.2f}")
                audit: dict = {}
                ds = DashScope({**s, "video_resolution": res_norm}, audit_hook=lambda r, a=audit: a.update(r))
                out = d / f"{t}_{m}.mp4"
                t0 = time.time()
                try:
                    ds.video(prompt, out, mode="i2v", image=kf, duration=5, ratio=store.get(pid)["settings"]["aspect"],
                             model=m)
                    item["clips"][m] = {"ok": True, "file": out.name, "elapsed_s": round(time.time() - t0, 1),
                                        "task_id": audit.get("task_id", ""), "est_cost_cny": round(unit, 2)}
                    res["spent_cny"] = round(res["spent_cny"] + unit, 2)
                except Exception as e:  # noqa: BLE001
                    item["clips"][m] = {"ok": False, "error": str(e)[:300], "elapsed_s": round(time.time() - t0, 1),
                                        "category": getattr(e, "category", "")}
                STATE["done"] += 1
                _write(d / "results.json", {**res, "items": res["items"] + [item]})
            res["items"].append(item)
            _write(d / "results.json", res)
    except Exception as e:  # noqa: BLE001
        STATE["error"] = str(e)[:300]
        res["error"] = str(e)[:300]
        _write(d / "results.json", res)
        raise
    finally:
        STATE["running"] = False
        res["ended"] = time.time()
        _write(d / "results.json", res)
    return res


def run_async(pid: str, budget_cny: float = 60.0, models: list[str] | None = None, resolution: str = "1080P") -> bool:
    if STATE["running"]:
        return False
    STATE["running"] = True
    threading.Thread(target=lambda: _safe(run, pid, budget_cny, models, resolution), daemon=True).start()
    return True


def _safe(fn, *a):
    try:
        fn(*a)
    except Exception:
        pass


def blind_view(r: dict) -> list[dict]:
    """What the page shows: clip URLs left/right without model names, plus the choice if made."""
    pair = list(r.get("models") or MODELS)
    out = []
    for it in r.get("items", []):
        lm = it["left_model"]
        rm = next((m for m in pair if m != lm), pair[-1])
        clip = lambda m: it["clips"].get(m) or {}  # noqa: E731
        url = lambda m: f"/model_compare/{r['run_id']}/{clip(m)['file']}" if clip(m).get("ok") else ""  # noqa: E731
        out.append({"type": it["type"], "shot": it["shot"], "left": url(lm), "right": url(rm),
                    "left_ok": clip(lm).get("ok"), "right_ok": clip(rm).get("ok"),
                    "choice": (r.get("choices") or {}).get(it["type"], {}).get("choice")})
    return out


def choose(run_id: str, shot_type_: str, choice: str, reason: str = "") -> dict:
    if choice not in ("left", "right", "same"):
        raise ValueError("choice 必须是 left / right / same")
    p = BASE / run_id / "results.json"
    r = _read(p, None)
    if not r:
        raise KeyError(run_id)
    pair = list(r.get("models") or MODELS)
    it = next((i for i in r["items"] if i["type"] == shot_type_), None)
    if it is None:
        raise KeyError(shot_type_)
    lm = it["left_model"]
    rm = next((m for m in pair if m != lm), pair[-1])
    winner = "same" if choice == "same" else (lm if choice == "left" else rm)
    r.setdefault("choices", {})[shot_type_] = {"choice": choice, "winner": winner, "reason": reason, "ts": time.time()}
    _write(p, r)
    return r["choices"][shot_type_]


def apply_routes(run_id: str) -> dict:
    """Route a shot type to the model that won it. Against the legacy 2.7 baseline only the newer
    model needs a route; between two Wan 3.0 models either one may differ from the default."""
    r = _read(BASE / run_id / "results.json", None)
    if not r:
        raise KeyError(run_id)
    pair = list(r.get("models") or MODELS)
    baseline = pair[0]
    routes = {t: c["winner"] for t, c in (r.get("choices") or {}).items()
              if c.get("winner") and c["winner"] != "same"
              and (c["winner"] != baseline or not baseline.startswith("wan2"))}
    settings.save({"video_model_routes": routes})
    r["routes_applied"] = {"routes": routes, "ts": time.time()}
    _write(BASE / run_id / "results.json", r)
    return routes


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python -m app.tools.model_compare")
    sub = ap.add_subparsers(dest="cmd", required=True)
    rp = sub.add_parser("run")
    rp.add_argument("--project", required=True)
    rp.add_argument("--budget", type=float, default=60.0)
    rp.add_argument("--models", default="", help="comma-separated model pair, e.g. wan3.0-video,wan3.0-video-prime")
    rp.add_argument("--resolution", default="1080P")
    sub.add_parser("status")
    a = ap.parse_args(argv)
    if a.cmd == "run":
        ms = [x.strip() for x in a.models.split(",") if x.strip()] if a.models else None
        print(json.dumps(run(a.project, a.budget, ms, a.resolution), ensure_ascii=False, indent=1))
    else:
        print(json.dumps(latest(), ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
