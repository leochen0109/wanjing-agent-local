"""FastAPI entry: API + the prebuilt Next.js UI (web/)."""
from __future__ import annotations

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles

from .api.routes import api
from .core import config
from .core.db import init_db

init_db()
app = FastAPI(title="LLM Data Processing Solution", version="1.1")
app.add_middleware(CORSMiddleware, allow_origins=["http://localhost:3000", "http://127.0.0.1:3000"], allow_methods=["*"], allow_headers=["*"])
app.include_router(api)

if (config.WEB_DIR / "index.html").exists():
    app.mount("/", StaticFiles(directory=config.WEB_DIR, html=True), name="web")
else:
    @app.get("/", response_class=HTMLResponse)
    def _no_ui():
        return "<h3>UI not built.</h3><p>Run <code>cd frontend && npm install && npm run build</code>, or use the API at <a href='/docs'>/docs</a>.</p>"
