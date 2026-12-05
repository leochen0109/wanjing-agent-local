"""Browser smoke test of the built UI (skipped when web/ is not built or Playwright has no browser).

Starts the real server on a free port, opens every page, checks there are no console errors, runs the Playground
demo, and walks the v2 entry points (spec v2 U4, U8, U10, hidden review) from the UI. The "real" agent is
tests/fake_wanjing.py, so nothing costs anything."""
import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest
from sqlalchemy import select

from backend.core.db import session
from backend.models import AgentVersion, DatasetSample, Execution, Task
from backend.services import annotation, dataset as dssvc, execution
from tests.fake_wanjing import FakeWanjing
from tests.helpers import bench, make_tasks, make_version

ROOT = Path(__file__).resolve().parents[2]
pw = pytest.importorskip("playwright.sync_api")
if not (ROOT / "web" / "index.html").exists():
    pytest.skip("UI not built (cd frontend && npm run build)", allow_module_level=True)

PAGES = ["/", "/playground/", "/requirements/", "/tasks/", "/taxonomy/", "/rubrics/", "/executions/", "/reviews/",
         "/datasets/", "/benchmarks/", "/failures/", "/improvements/"]


@pytest.fixture(scope="module")
def fake_agent(clip_factory):
    f = FakeWanjing(clip_factory(10, 320, 180, True)).start()
    f.polls_to_finish = None          # a real run goes on until somebody cancels it
    yield f
    f.stop()


@pytest.fixture(scope="module")
def server(fake_agent):
    with socket.socket() as so:
        so.bind(("127.0.0.1", 0))
        port = so.getsockname()[1]
    env = {**os.environ, "VIDEO_AGENT_URL": fake_agent.url, "LDPS_REAL_POLL_S": "0.2"}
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
        pg.on("dialog", lambda d: d.accept())      # "this costs money" confirmations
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


# ------------------------------------------------------------------ v2
@pytest.fixture()
def ui(server, page):
    """The page in English, with a clean error list; every v2 test must end without console errors."""
    page.goto(server + "/", wait_until="networkidle")
    page.evaluate("localStorage.setItem('ldps-lang', 'en')")
    page.errors.clear()
    yield page
    assert page.errors == []


def mock_run(task_id: str, agent_version_id: str = "av_v2") -> str:
    with session() as s:
        exe = execution.execute(s, s.get(Task, task_id), s.get(AgentVersion, agent_version_id), context="manual")
        annotation.evaluate(s, exe)
        return exe.id


def test_requirement_draft_edit_confirm_publish(server, ui):
    ui.goto(server + "/requirements/", wait_until="networkidle")
    text = "Make a 7-second 16:9 video of a violet kite over a quarry"
    ui.locator("textarea").first.fill(text)
    ui.get_by_role("button", name="Save as draft").click()
    editor = ui.get_by_test_id("requirement-editor")
    editor.get_by_label("Setting").fill("quarry at dawn")
    editor.get_by_role("button", name="Save changes").click()
    ui.wait_for_selector("text=Draft saved.")
    editor.get_by_role("button", name="Confirm").click()
    ui.wait_for_selector("[data-testid=generated-tasks]")
    row = ui.locator("tr", has_text=text)
    row.get_by_role("button", name="Publish").click()
    row.get_by_role("button", name="Generate with model").click()       # no key in tests: templates, and it says so
    ui.wait_for_selector("text=used the fixed templates instead")


def test_rubric_regenerate_from_ui(server, ui):
    tid = make_tasks("Generate a 6-second 16:9 video of a copper teapot on a windowsill")[0]
    ui.goto(f"{server}/rubrics/?task={tid}", wait_until="networkidle")
    ui.get_by_role("button", name="Regenerate from template").click()
    ui.wait_for_selector("text=Rubric v2")
    ui.locator("tbody tr").first.locator("input[type=number]").fill("40")
    ui.get_by_role("button", name="Save as v3").click()
    ui.wait_for_selector("text=This draft is not used for scoring until it is approved.")


def test_execution_reevaluate_and_step_artifacts(server, ui):
    eid = mock_run(make_tasks("Generate a 6-second 16:9 video of a heron standing in shallow water")[0])
    ui.goto(f"{server}/executions/?id={eid}", wait_until="networkidle")
    ui.locator("ol button", has_text="generate_video").first.click()
    ui.wait_for_selector("[data-testid=step-artifacts] a")
    ui.get_by_role("button", name="Evaluate again").click()
    ui.wait_for_selector("text=is reused, not repeated")


def test_import_wanjing_project_from_ui(server, ui, tmp_path, clip_factory):
    pdir = tmp_path / "p_ui_import"
    (pdir / "out").mkdir(parents=True)
    (pdir / "out" / "final.mp4").write_bytes(Path(clip_factory(10, 320, 180, True)).read_bytes())
    (pdir / "project.json").write_text(json.dumps({
        "id": "p_ui_import", "title": "UI import", "brief": "做一个 10 秒 16:9 的灯塔短片", "created_at": time.time(),
        "updated_at": time.time(), "chat": [], "shots": [], "anchors": [], "settings": {"aspect": "16:9", "target_duration": 10},
        "output": {"video": "out/final.mp4", "duration": 10.0}}), encoding="utf-8")
    ui.goto(server + "/executions/", wait_until="networkidle")
    ui.get_by_role("button", name="Import a 万镜 project").click()
    ui.get_by_placeholder("project folder").fill(str(pdir))
    ui.get_by_role("button", name="Import", exact=True).click()
    ui.wait_for_url("**/executions/?id=*")
    ui.wait_for_selector("text=UI import")


def test_new_version_of_an_existing_dataset(server, ui):
    base_tasks = make_tasks("Generate a 6-second 16:9 video of a baker folding dough")
    extra = make_tasks("Generate a 6-second 16:9 video of a tram crossing a snowy bridge")[0]
    vid = make_version("ui-new-version", base_tasks)
    ui.goto(f"{server}/datasets/?v={vid}", wait_until="networkidle")
    ui.wait_for_selector("text=hidden set too small")
    ui.get_by_role("button", name="New version from this one").click()
    panel = ui.get_by_test_id("new-version")
    with session() as s:
        title = s.get(Task, extra).title
    panel.locator("label", has_text=title).first.locator("input").check()
    panel.get_by_role("button", name="Create draft version").click()
    ui.wait_for_selector("text=ui-new-version · v2")


def test_compare_filters_warnings_and_regressions(server, ui):
    tasks = make_tasks("Generate a 10-second 16:9 video of a person running on a beach at sunset, ui compare", variants=True)
    vid = make_version("ui-compare", tasks)
    a, b = bench(vid, "av_v1"), bench(vid, "av_v2")
    ui.goto(f"{server}/benchmarks/?ids={a},{b}", wait_until="networkidle")
    filters = ui.get_by_test_id("compare-filters")
    filters.wait_for()
    count = lambda: filters.locator("span", has_text=" tasks").first.inner_text()
    everything = count()
    filters.get_by_label("Source").select_option("synthetic")
    assert count() != everything
    assert filters.locator("span.tag", has_text="success").count() == 2
    for label in ("Difficulty", "Category"):
        assert filters.get_by_label(label).locator("option").count() > 1
    ui.goto(f"{server}/benchmarks/?id={a}", wait_until="networkidle")      # V1 ignores the requested length: it has failures
    ui.get_by_role("button", name="as regression samples").click()
    ui.wait_for_selector("[data-testid=regressions-added]")


def test_hidden_sample_is_only_opened_through_review(server, ui):
    tid = make_tasks("Generate a 6-second 16:9 video of a zzqx-lighthouse blinking over black rocks")[0]
    vid = make_version("ui-hidden", [tid], hidden=(tid,))
    eid = mock_run(tid)
    with session() as s:
        s.scalar(select(DatasetSample).where(DatasetSample.version_id == vid)).reference_execution_id = eid
        s.flush()
        dssvc.prepare_hidden_review(s, s.get(dssvc.DatasetVersion, vid))
    ui.goto(f"{server}/executions/?id={eid}", wait_until="networkidle")
    assert ui.locator("video").count() == 0 and "zzqx-lighthouse" not in ui.content()
    ui.goto(f"{server}/reviews/?id={eid}", wait_until="networkidle")
    ui.wait_for_selector("text=Opening it here is recorded with your name.")
    assert ui.locator("video").count() == 0 and "zzqx-lighthouse" not in ui.content()
    ui.get_by_label("Reviewer").fill("ui-tester")
    ui.get_by_role("button", name="Open for review").click()
    ui.wait_for_selector("video")
    assert "zzqx-lighthouse" in ui.content()
    ui.get_by_role("button", name="Confirm AI verdict").click()
    ui.wait_for_selector("text=AI verdict confirmed.")
    ui.wait_for_selector("text=AI vs human agreement")


def test_cancel_a_real_run_from_ui(server, ui, fake_agent):
    tid = make_tasks("Generate a 10-second 16:9 video of a paper boat in a gutter, ui cancel")[0]
    ui.goto(f"{server}/tasks/?id={tid}", wait_until="networkidle")
    ui.locator("button", has_text="REAL").first.click()
    ui.wait_for_selector("text=Real execution started")
    ui.locator("tr", has_text="REAL").first.click()
    ui.get_by_role("button", name="Cancel run").click()
    ui.wait_for_selector("[data-testid=execution-actions] >> text=Cancel", timeout=10_000)
    ui.wait_for_selector("span.pill:has-text('cancelled')", timeout=30_000)
    with session() as s:
        e = s.scalar(select(Execution).where(Execution.task_id == tid))
        assert e.status == "cancelled" and fake_agent.cancelled

