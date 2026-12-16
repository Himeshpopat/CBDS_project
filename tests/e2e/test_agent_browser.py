"""Real browser + Flask + tool runner; only the model transport is scripted."""
import json
from pathlib import Path

import pytest
from playwright.sync_api import expect

from test_browser import Page

pytestmark = pytest.mark.e2e
ARTIFACTS = Path(__file__).resolve().parents[2] / ".agent-artifacts"


class BrowserTransport:
    def __init__(self, _):
        self.step = 0

    def generate(self, contents, final_only=False):
        question = json.loads(contents[0]["parts"][0]["text"])["question"]
        key = "daily" if "daily" in question.lower() or "work" in question.lower() else "accessible"
        personal = "my latest" in question.lower()
        if self.step == 0 and not final_only:
            call = {"name": "read_screening", "args": {"scope": "latest"}} if personal else {"name": "search_knowledge", "args": {"query": "school colleagues work" if key == "daily" else "accessible charts"}}
        else:
            call = {"name": "respond", "args": {"mode": "answer", "evidence": ["screening:latest" if personal else "knowledge:" + key]}}
        self.step += 1
        return {"role": "model", "parts": [{"function_call": call}]}, [call], 100

    def close(self):
        pass


@pytest.fixture
def enabled(base_url, monkeypatch):
    import app as module
    for key, value in {"AGENT_ENABLED": True, "AGENT_ELIGIBILITY_APPROVED": True, "AGENT_PROVIDER": "cloudflare", "AGENT_CF_ACCOUNT_ID": "synthetic", "AGENT_CF_API_TOKEN": "synthetic", "AGENT_FREE_TIER_CONFIRMED": True, "AGENT_DAILY_CAP": 200}.items():
        monkeypatch.setitem(module.app.config, key, value)
    monkeypatch.setattr("agent.service.CloudflareTransport", BrowserTransport)
    return base_url


@pytest.mark.parametrize("width", [320, 390, 768, 1440])
def test_widget_conversation_keyboard_privacy_and_accessibility(browser, enabled, width):
    pg = Page(browser, width=width, height=900)
    p = pg.page
    try:
        p.goto(enabled + "/")
        expect(p.locator("#cv-agent-panel")).to_be_hidden()
        p.locator("#cv-agent-launch").focus()
        p.keyboard.press("Enter")
        expect(p.locator("#cv-agent-panel")).to_be_visible()
        expect(p.locator("#cv-agent-close")).to_be_focused()
        p.click("#cv-agent-accept")
        expect(p.locator("#cv-agent-status")).to_contain_text("required permissions")
        expect(p.locator("#cv-agent-form")).to_be_hidden()
        p.check("#cv-agent-adult")
        p.check("#cv-agent-consent")
        p.click("#cv-agent-accept")
        expect(p.locator("#cv-agent-privacy")).to_be_hidden()
        expect(p.locator("#cv-agent-form")).to_be_visible()
        p.fill("#cv-agent-input", "How can I make charts accessible?")
        p.click("#cv-agent-send")
        expect(p.locator("#cv-agent-log")).to_contain_text("symbols, shapes or patterns")
        expect(p.locator("#cv-agent-log a")).to_have_attribute("href", "https://www.w3.org/WAI/WCAG22/Understanding/use-of-color.html")
        p.fill("#cv-agent-input", "What about work?")
        p.click("#cv-agent-send")
        expect(p.locator("#cv-agent-log")).to_contain_text("teachers or colleagues")
        assert p.evaluate("document.documentElement.scrollWidth <= innerWidth")
        bounds = p.locator("#cv-agent-panel").bounding_box()
        assert bounds["x"] >= 0 and bounds["y"] >= 0 and bounds["x"] + bounds["width"] <= width
        violations = pg.axe()
        assert not [v for v in violations if v["impact"] in ("serious", "critical")], violations
        ARTIFACTS.mkdir(exist_ok=True)
        p.screenshot(path=str(ARTIFACTS / f"widget-{width}.png"), animations="disabled")
        p.keyboard.press("Escape")
        expect(p.locator("#cv-agent-panel")).to_be_hidden()
        expect(p.locator("#cv-agent-launch")).to_be_focused()
        p.reload()
        p.click("#cv-agent-launch")
        expect(p.locator("#cv-agent-log")).to_be_empty()
        expect(p.locator("#cv-agent-privacy")).to_be_visible()
        expect(p.locator("#cv-agent-consent")).not_to_be_checked()
        pg.assert_clean()
    finally:
        pg.close()


def test_screening_in_other_tab_blocks_chat(browser, enabled):
    context = browser.new_context()
    try:
        a, b = context.new_page(), context.new_page()
        a.goto(enabled + "/")
        a.click("#cv-agent-launch")
        a.check("#cv-agent-adult")
        a.check("#cv-agent-consent")
        a.click("#cv-agent-accept")
        b.goto(enabled + "/d15")
        expect(b.locator("#cv-agent-launch")).to_be_disabled()
        a.fill("#cv-agent-input", "Show answers")
        a.click("#cv-agent-send")
        expect(a.locator("#cv-agent-status")).to_contain_text("paused during screening")
        expect(a.locator("#cv-agent-log")).not_to_contain_text("Assistant")
    finally:
        context.close()


def test_personal_result_in_browser_and_input_xss(browser, enabled):
    import app as module
    from werkzeug.security import generate_password_hash
    with module.get_db() as conn:
        row = conn.execute("INSERT INTO users (name,username,email,password) VALUES (%s,%s,%s,%s) RETURNING id", ("Synthetic Agent", "agent_browser", "agent@example.invalid", generate_password_hash("SyntheticPass2026!"))).fetchone()
        conn.execute("INSERT INTO test_results (user_id,test_type,score,total_questions,diagnosis,timestamp) VALUES (%s,%s,%s,%s,%s,%s)", (row["id"], "ishihara", 1, 10, "Protan signal", "2020-01-01 12:00:00"))
    pg = Page(browser)
    p = pg.page
    try:
        p.goto(enabled + "/login")
        p.fill("#loginIdentity", "agent_browser")
        p.fill("#loginPassword", "SyntheticPass2026!")
        p.click("form[action] button[type=submit]")
        p.wait_for_load_state("networkidle")
        expect(p.locator(".nav-logout-form")).to_be_visible()
        p.click("#cv-agent-launch")
        for field in ("adult", "consent", "personal"):
            p.check("#cv-agent-" + field)
        p.click("#cv-agent-accept")
        p.fill("#cv-agent-input", "Explain my latest results <img src=x onerror=alert(1)>")
        p.click("#cv-agent-send")
        expect(p.locator("#cv-agent-log")).to_contain_text("protan-related")
        expect(p.locator("#cv-agent-log img")).to_have_count(0)
        expect(p.locator("#cv-agent-log")).to_contain_text("2020-01-01")
        pg.assert_clean()
    finally:
        pg.close()


def test_clear_revokes_visible_conversation_in_other_tab(browser, enabled):
    context = browser.new_context()
    try:
        a, b = context.new_page(), context.new_page()
        a.goto(enabled + "/")
        a.click("#cv-agent-launch")
        a.check("#cv-agent-adult")
        a.check("#cv-agent-consent")
        a.click("#cv-agent-accept")
        a.fill("#cv-agent-input", "Explain accessible charts")
        a.click("#cv-agent-send")
        expect(a.locator("#cv-agent-log")).to_contain_text("symbols, shapes")
        b.goto(enabled + "/about")
        b.click("#cv-agent-launch")
        b.click("#cv-agent-clear")
        expect(a.locator("#cv-agent-log")).to_be_empty()
        expect(a.locator("#cv-agent-consent")).not_to_be_checked()
        expect(a.locator("#cv-agent-privacy")).to_be_visible()
    finally:
        context.close()


@pytest.mark.parametrize("width", [390, 1440])
def test_closed_widget_is_only_visual_addition(browser, base_url, monkeypatch, width):
    import app as module
    from PIL import Image, ImageChops, ImageDraw
    pg = Page(browser, width=width, height=900)
    p = pg.page
    ARTIFACTS.mkdir(exist_ok=True)
    try:
        files, boxes = [], []
        for enabled in (False, True):
            monkeypatch.setitem(module.app.config, "AGENT_ENABLED", enabled)
            p.goto(base_url + "/")
            p.wait_for_load_state("networkidle")
            boxes.append(p.locator("main").bounding_box())
            path = ARTIFACTS / f"home-{width}-{'after' if enabled else 'before'}.png"
            p.screenshot(path=str(path), animations="disabled")
            files.append(path)
        assert boxes[0] == boxes[1]
        before, after = [Image.open(f).convert("RGB") for f in files]
        # Exclude only the bottom-right launcher and its shadow, not page content.
        for im in (before, after):
            ImageDraw.Draw(im).rectangle((width - 125, 780, width, 900), fill="black")
        diff = ImageChops.difference(before, after)
        diff.save(ARTIFACTS / f"home-{width}-difference.png")
        assert diff.getbbox() is None, "Unexpected visual change outside widget"
        pg.assert_clean()
    finally:
        pg.close()

@pytest.mark.parametrize('width,height', [(320, 360), (568, 320)])
def test_short_viewport_controls_remain_usable(browser, enabled, width, height):
    pg = Page(browser, width=width, height=height)
    p = pg.page
    try:
        p.goto(enabled + '/')
        p.click('#cv-agent-launch')
        p.check('#cv-agent-adult')
        p.check('#cv-agent-consent')
        p.click('#cv-agent-accept')
        p.fill('#cv-agent-input', 'Hello')
        p.click('#cv-agent-send')
        expect(p.locator('#cv-agent-log')).to_contain_text('Hello!')
        panel = p.locator('#cv-agent-panel').bounding_box()
        for selector in ['#cv-agent-clear', '#cv-agent-close', '#cv-agent-input', '#cv-agent-send']:
            b = p.locator(selector).bounding_box()
            assert b['y'] >= panel['y'] and b['y'] + b['height'] <= panel['y'] + panel['height'] + 1
        p.click('#cv-agent-clear')
        expect(p.locator('#cv-agent-log')).to_be_empty()
        expect(p.locator('#cv-agent-consent')).not_to_be_checked()
        p.screenshot(path=str(ARTIFACTS / f'widget-short-{width}.png'))
        pg.assert_clean()
    finally:
        pg.close()
