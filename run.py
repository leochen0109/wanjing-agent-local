"""Start 万镜 Agent (local).  python run.py [--port 8765] [--no-browser]"""
import argparse
import threading
import webbrowser

import uvicorn

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--no-browser", action="store_true")
    ap.add_argument("--demo", action="store_true", help="offline demo: fixed story, mock media, no API key needed")
    a = ap.parse_args()
    url = f"http://{a.host}:{a.port}"
    print(f"\n  万镜 Agent 本地版已启动 → {url}\n  （关闭此窗口即停止服务）\n")
    if not a.no_browser:
        threading.Timer(1.5, lambda: webbrowser.open(url)).start()
    if a.demo:
        from app import llm, settings
        from app.demo_llm import DemoLLM
        llm.set_backend(DemoLLM())
        settings.DEMO = True
        print("  [演示模式] 固定剧本 + 模拟画面，不调用任何模型\n")
        from app.main import app as _app
        uvicorn.run(_app, host=a.host, port=a.port, log_level="warning")
    else:
        uvicorn.run("app.main:app", host=a.host, port=a.port, log_level="warning")
