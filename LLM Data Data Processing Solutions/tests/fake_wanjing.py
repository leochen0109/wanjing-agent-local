"""A stand-in for the 万镜 video agent's HTTP API, for tests. No models, no cost.

It mimics only what the adapter uses: /api/meta, project creation, chat, action, polling, cancel and files.
"""
from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

VERSION = {"app_version": "0.1.0", "code": "aaaaaaaaaaaa", "qa_version": "3.1.0",
           "models": {"llm_model": "qwen3.7-plus", "video_model": "wan3.0-video"}, "settings": {"video_mode": "i2v"}}


class FakeWanjing:
    def __init__(self, clip: str):
        self.clip = Path(clip).read_bytes()
        self.version: dict | None = json.loads(json.dumps(VERSION))
        self.media_mode = "real"
        self.polls_to_finish = 2          # None: never finishes on its own
        self.video_versions = 1           # generated video versions per shot (drives the cost estimate)
        self.shot_seconds = 5
        self.projects: dict[str, dict] = {}
        self.cancelled: list[str] = []
        self.plan_only = False            # True: stop after planning, as the agent does when it wants a confirmation
        self.actions: list[str] = []
        self.created = 0
        self.url = ""

    # ------------------------------------------------------------ project simulation
    def create(self, body: dict) -> dict:
        self.created += 1
        pid = f"p{self.created}_{int(time.time() * 1000)}"
        self.projects[pid] = {"id": pid, "title": "fake film", "brief": body.get("brief"), "running": False, "polls": 0,
                              "chat": [], "shots": [], "anchors": [], "output": {},
                              "settings": {"aspect": body.get("aspect"), "target_duration": body.get("target_duration")}}
        return {"id": pid}

    def chat(self, pid: str, text: str) -> None:
        p = self.projects[pid]
        now = time.time()
        p["running"], p["polls"] = True, 0
        p["chat"] = [{"role": "user", "text": text, "ts": now},
                     {"role": "tool", "name": "plan", "label": "分镜规划", "status": "done", "result": {"shots": 2},
                      "elapsed": 1.0, "ts": now + 1}]
        p["shots"] = [{"id": f"S{i}", "duration": self.shot_seconds, "video_real": True, "keyframe": f"kf/S{i}.png",
                       "video": f"clips/S{i}.mp4", "history": [f"kf/S{i}.png"],
                       "history_video": [f"clips/S{i}_{k}.mp4" for k in range(self.video_versions - 1)] + [f"clips/S{i}.mp4"]}
                      for i in (1, 2)]

    def action(self, pid: str, name: str) -> None:
        self.actions.append(name)
        self.projects[pid]["running"], self.projects[pid]["polls"] = True, 0

    def view(self, pid: str) -> dict:
        p = self.projects[pid]
        if p["running"]:
            p["polls"] += 1
            if self.polls_to_finish is not None and p["polls"] >= self.polls_to_finish:
                p["running"] = False
                if self.plan_only and not self.actions:
                    return p
                p["output"] = {"video": "out/final.mp4", "srt": "out/final.srt", "duration": 10.0, "resolution": "1920x1080",
                               "made_at": time.time()}
                p["chat"].append({"role": "tool", "name": "compose", "label": "成片合成", "status": "done",
                                  "result": {"video": "out/final.mp4"}, "elapsed": 2.0, "ts": time.time()})
        return p

    def cancel(self, pid: str) -> None:
        self.cancelled.append(pid)
        self.projects[pid]["running"] = False

    # ------------------------------------------------------------ server
    def start(self) -> "FakeWanjing":
        fake = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _send(self, code: int, body: bytes, ctype: str = "application/json"):
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def _json(self, obj, code: int = 200):
                self._send(code, json.dumps(obj, ensure_ascii=False).encode())

            def do_GET(self):
                parts = self.path.strip("/").split("/")
                if self.path == "/api/meta":
                    meta = {"settings": {"_media_effective": fake.media_mode, "_llm_ready": True}}
                    if fake.version is not None:
                        meta["version"] = fake.version
                    return self._json(meta)
                if parts[:2] == ["api", "projects"] and len(parts) == 3 and parts[2] in fake.projects:
                    return self._json(fake.view(parts[2]))
                if parts[0] == "files":
                    rel = "/".join(parts[2:])
                    if rel.endswith(".mp4"):
                        return self._send(200, fake.clip, "video/mp4")
                    if rel.endswith(".srt"):
                        return self._send(200, b"1\n00:00:00,000 --> 00:00:01,000\nhi\n", "text/plain")
                    return self._send(200, b"\x89PNG fake keyframe", "image/png")
                self._json({"detail": "not found"}, 404)

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
                parts = self.path.strip("/").split("/")
                if self.path == "/api/projects":
                    return self._json(fake.create(body))
                if len(parts) == 4 and parts[2] in fake.projects:
                    if parts[3] == "chat":
                        fake.chat(parts[2], body.get("text", ""))
                    elif parts[3] == "action":
                        fake.action(parts[2], body.get("action", ""))
                    elif parts[3] == "cancel":
                        fake.cancel(parts[2])
                    return self._json({"ok": True})
                self._json({"detail": "not found"}, 404)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        return self

    def stop(self) -> None:
        self.server.shutdown()
        self.server.server_close()
