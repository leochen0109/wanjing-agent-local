"""Browser smoke test of the built UI (skipped when web/ is not built or Playwright has no browser).

Starts the real server on a free port, opens every page, checks there are no console errors, and runs the
Playground demo from the UI."""
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
pw = pytest.importorskip("playwright.sync_api")
if not (ROOT / "web" / "index.html").exists():
    pytest.skip("UI not built (cd frontend && npm run build)", allow_module_level=True)

PAGES = ["/", "/playground/", "/requirements/", "/tasks/", "/taxonomy/", "/rubrics/", "/executions/", "/reviews/",
         "/datasets/", "/benchmarks/", "/failures/", "/improvements/"]


@pytest.fixture(scope="module")
def server():
    with socket.socket() as so:
        so.bind(("127.0.0.1", 0))
        port = so.getsockname()[1]
    env = {**os.environ}
    p = subprocess.Popen([sys.executable, "-m", "uvicorn", "backend.main:app", "--port", str(port)], cwd=ROOT, env=env,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    import urllib.request
    for _ in range(100):
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{port}/api/meta", timeout=1)
            break
        except Exception:
            time.sleep(0.2)
    yield f"http://127.0.0.1:{port}"
    p.terminate()


@pytest.fixture(scope="module")
def page(server):
    with pw.sync_playwright() as p:
        try:
            b = p.chromium.launch()
        except Exception as e:  # browser not installed
            pytest.skip(f"no chromium: {e}")
        pg = b.new_page(viewport={"width": 1440, "height": 900})
        pg.errors = []
        pg.on("pageerror", lambda e: pg.errors.append(str(e)))
        pg.on("console", lambda m: pg.errors.append(m.text) if m.type == "error" else None)
        yield pg
        b.close()


def test_all_pages_render(server, page):
    for path in PAGES:
        page.goto(server + path, wait_until="networkidle")
        page.wait_for_selector("h1")
    assert page.errors == []


def test_playground_demo_from_ui(server, page):
    page.goto(server + "/playground/", wait_until="networkidle")
    page.get_by_role("button", name="Beach demo").click()
    page.get_by_role("button", name="Run evaluation").click()
    page.wait_for_selector("#stage-7", timeout=90_000)
    assert page.locator("text=Constraint Violation").count() >= 1
    assert page.locator("text=PASS").count() >= 1


def test_language_switch(server, page):
    page.goto(server + "/", wait_until="networkidle")
    page.evaluate("localStorage.setItem('ldps-lang', 'en')")
    page.reload(wait_until="networkidle")
    page.wait_for_selector("h1:has-text('Overview')")
    page.locator("button", has_text="中文").click()
    page.wait_for_selector("h1:has-text('总览')")
    assert page.locator("text=实时评测台").count() >= 1
    page.goto(server + "/benchmarks/", wait_until="networkidle")      # the choice is remembered across pages
    page.wait_for_selector("h1:has-text('基准对比')")
    page.locator("button", has_text="EN").first.click()
    page.wait_for_selector("h1:has-text('Benchmark Comparison')")
    assert page.errors == []
