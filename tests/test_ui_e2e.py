"""Browser-level e2e tests (Playwright): the real UI against a real server.

Excluded from default runs (`pytest -m e2e` to run). One live uvicorn is
started for the whole session with a 50-character limit for concise boundary tests.
"""

import os
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
LIMIT = 50

pytestmark = pytest.mark.e2e


@pytest.fixture(scope="session")
def ui_server():
    """Live uvicorn serving the repo's app + UI on a free port."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    env = {
        **os.environ,
        "STRINGANALYSIS_MAX_INPUT_CHARS": str(LIMIT),
    }
    proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "app.main:app", "--port", str(port)],
        cwd=REPO_ROOT,
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    base = f"http://127.0.0.1:{port}"
    deadline = time.time() + 30
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(f"{base}/health", timeout=1) as r:
                if r.status == 200:
                    break
        except (urllib.error.URLError, OSError, TimeoutError):
            time.sleep(0.25)
    else:
        proc.terminate()
        raise RuntimeError("uvicorn did not become healthy within 30s")
    yield base
    proc.terminate()
    try:
        proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        proc.kill()


def _goto_loaded(page, base):
    """Open the UI and wait until bootstrap finished (checkboxes injected)."""
    page.goto(base + "/")
    page.wait_for_selector("#analyses input[type=checkbox]", timeout=10_000)


def _fill_and_submit(page, text):
    page.fill("#text", text)
    page.click("#analyze")


def test_ui_bootstraps_from_health(ui_server, page):
    _goto_loaded(page, ui_server)
    # every checkbox comes from GET /health — the UI hardcodes none
    boxes = page.locator("#analyses input[type=checkbox]")
    assert boxes.count() == 5
    assert page.locator("#status-line").inner_text().startswith("API ")
    assert f"limit {LIMIT} chars" in page.locator("#status-line").inner_text()
    assert page.locator("#analyses input[value=word_count]").is_checked()
    assert not page.locator("#analyses input[value=top_words]").is_checked()


def test_happy_path_renders_results(ui_server, page):
    _goto_loaded(page, ui_server)
    page.check("#analyses input[value=top_words]")
    text = "The cat sat on the mat. The cat slept."
    _fill_and_submit(page, text)
    page.wait_for_selector("#results-card:not([hidden])")
    rows = page.locator("#results tbody tr")
    assert rows.count() >= 2
    labels = [rows.nth(i).locator("th").inner_text() for i in range(rows.count())]
    assert "word count" in labels
    assert "top words" in labels


def test_xss_input_is_rendered_as_text(ui_server, page):
    _goto_loaded(page, ui_server)
    fired = []
    page.on("dialog", lambda d: fired.append(d.message))
    payload = "<img src=x onerror=window.__pwned=1>"
    _fill_and_submit(page, payload)
    page.wait_for_selector("#results-card:not([hidden])")
    page.wait_for_timeout(300)  # any stray execution would have happened
    assert not fired
    assert page.evaluate("window.__pwned") is None


def test_over_limit_disables_submit_and_shows_counter(ui_server, page):
    _goto_loaded(page, ui_server)
    page.fill("#text", "x" * (LIMIT + 1))
    counter = page.locator("#counter")
    assert "over" in counter.get_attribute("class")
    assert f"{LIMIT + 1} / {LIMIT}" in counter.inner_text()
    assert page.locator("#analyze").is_disabled()
    # back within the limit → enabled again
    page.fill("#text", "x" * LIMIT)
    assert page.locator("#analyze").is_enabled()


def test_api_error_is_shown_in_the_ui(ui_server, page):
    _goto_loaded(page, ui_server)
    page.fill("#text", "x" * (LIMIT + 1))
    page.locator("#analyze").evaluate("(button) => { button.disabled = false; }")
    page.locator("#analyze").click()
    page.wait_for_function("document.getElementById('banner').textContent.length > 0")
    assert "50-character limit" in page.locator("#banner").inner_text()
