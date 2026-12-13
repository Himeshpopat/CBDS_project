"""Playwright end-to-end tests (NOT part of the default run).

Run locally:
    pip install playwright pytest && python -m playwright install chromium
    npm install --no-save axe-core            # optional, enables the axe checks
    pytest -m e2e tests/e2e -q
Every test asserts zero console errors, zero page errors and zero CSP violations.
"""
import json
import os
import sys
import threading
from pathlib import Path
from unittest.mock import patch

import pytest

os.environ.setdefault("SECRET_KEY", "test-only-secret-key-at-least-32-characters-long")
os.environ.setdefault("OTP_SENDER_EMAIL", "test-sender@example.com")
os.environ.setdefault("OTP_SENDER_PASSWORD", "test-only-app-password")
os.environ["FLASK_ENV"] = "development"
os.environ["SESSION_COOKIE_SECURE"] = "0"
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

pytest.importorskip("playwright.sync_api")
from playwright.sync_api import sync_playwright  # noqa: E402

pytestmark = pytest.mark.e2e

WIDTHS = [320, 375, 768, 1024, 1440]
AXE_CANDIDATES = [
    os.environ.get("AXE_CORE_PATH", ""),
    str(ROOT / "node_modules/axe-core/axe.min.js"),
    "/tmp/axe/node_modules/axe-core/axe.min.js",
]
CSP_HOOK = (
    "window.__csp=[];document.addEventListener('securitypolicyviolation',"
    "e=>window.__csp.push(e.violatedDirective+' '+e.blockedURI));"
)


@pytest.fixture(scope="session")
def base_url(tmp_path_factory):
    import app as app_module
    from werkzeug.serving import make_server

    app_module.app.config.update(
        DATABASE_URL="", DIRECT_DATABASE_URL="", TESTING=False,
        DB_PATH=str(tmp_path_factory.mktemp("e2e") / "e2e.db"),
        RATELIMIT_ENABLED=False,
    )
    app_module.limiter.enabled = False
    app_module.init_db()
    server = make_server("127.0.0.1", 0, app_module.app, threaded=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()


@pytest.fixture(scope="session")
def browser():
    with sync_playwright() as p:
        b = p.chromium.launch()
        yield b
        b.close()


class Page:
    def __init__(self, browser, width=1280, height=900):
        self.ctx = browser.new_context(
            viewport={"width": width, "height": height}, accept_downloads=True
        )
        self.ctx.add_init_script(CSP_HOOK)
        self.page = self.ctx.new_page()
        self.errors = []
        self.page.on("console", lambda m: m.type == "error" and self.errors.append(m.text))
        self.page.on("pageerror", lambda e: self.errors.append(f"pageerror: {e}"))
        self.page.on("dialog", lambda d: d.accept())

    def assert_clean(self):
        csp = self.page.evaluate("window.__csp || []")
        assert self.errors == [], self.errors
        assert csp == [], csp

    def axe(self):
        path = next((c for c in AXE_CANDIDATES if c and os.path.exists(c)), None)
        if not path:
            pytest.skip("axe-core not installed (npm install --no-save axe-core)")
        self.page.evaluate(Path(path).read_text(encoding="utf-8"))
        res = self.page.evaluate(
            "axe.run(document,{runOnly:['wcag2a','wcag2aa']}).then(r=>r.violations.map(v=>"
            "({id:v.id,impact:v.impact,n:v.nodes.length})))"
        )
        return res

    def close(self):
        self.ctx.close()


@pytest.fixture()
def pg(browser):
    holder = Page(browser)
    yield holder
    holder.close()


def test_guest_journey_ishihara_d15_mosaic_unified_pdf(pg, base_url):
    p = pg.page
    # --- Ishihara: 10 plates, control plate answered correctly
    p.goto(base_url + "/test")
    for i in range(10):
        p.fill("#answerInput", "12" if i == 0 else "0")
        p.click("#nextPlateBtn")
    p.wait_for_url("**/result")
    assert p.locator("text=Screening Limitations").count() == 1
    assert p.locator("nav a[href='/reports']").count() == 1  # guest report links (task 4)
    pg.assert_clean()

    # --- D-15 by keyboard only: select a disc, move it, submit with Enter
    p.goto(base_url + "/d15")
    p.wait_for_selector(".seq-slot .disc")
    first = p.locator(".seq-slot .disc").first
    first.focus()
    p.keyboard.press("Space")
    p.keyboard.press("ArrowRight")
    p.keyboard.press("Escape")
    p.focus("#d15SubmitBtn")
    p.keyboard.press("Enter")
    p.wait_for_url("**/result")
    pg.assert_clean()

    # --- Mosaic: assign one tile per round (partial assignment is valid)
    p.goto(base_url + "/mosaic")
    for _ in range(3):
        p.wait_for_selector(".group-btn")
        p.locator(".group-btn").first.click()
        p.locator(".m-tile").first.click()
        p.click("#mosaicNextBtn")  # confirm dialog is auto-accepted
    p.wait_for_url("**/result")
    pg.assert_clean()

    # --- Unified report + PDF download
    p.goto(base_url + "/unified-report")
    assert "Unified" in p.content()
    with p.expect_download() as dl:
        p.evaluate("window.location.href='/download-unified-report'")
    path = dl.value.path()
    assert Path(path).read_bytes().startswith(b"%PDF-")
    p.goto(base_url + "/reports")
    assert p.locator("text=No reports yet").count() == 0
    pg.assert_clean()


def test_signup_login_logout(pg, base_url):
    import app as app_module

    p = pg.page
    otps = []
    with patch.object(app_module, "_send_otp_email", side_effect=lambda r, c: (otps.append(c), (True, ""))[1]):
        p.goto(base_url + "/signup")
        p.fill("#s1_name", "E2E User")
        p.fill("#s1_username", "e2e_user")
        p.fill("#s1_email", "e2e_user@example.com")
        p.click("#toStep2Btn")
        p.wait_for_selector("#step2.active")
        for _ in range(50):
            if otps:
                break
            p.wait_for_timeout(100)
        assert otps, "OTP was not requested"
        p.fill("#s2_otp", otps[-1])
        p.click("#verifyOtpBtn")
        p.wait_for_selector("#step3.active")
        p.fill("#s3_pw", "E2eStrongPass#2026")
        p.fill("#s3_pw2", "E2eStrongPass#2026")
        p.click("#finalSubmitBtn")
    p.wait_for_url("**/login*")  # signup redirects to login; the account is not auto-signed-in
    assert p.locator(".nav-logout-form").count() == 0

    p.goto(base_url + "/login")
    p.fill("#loginIdentity", "e2e_user")
    p.fill("#loginPassword", "E2eStrongPass#2026")
    p.click("form button[type=submit]")
    p.wait_for_load_state("networkidle")
    assert p.locator(".nav-logout-form").count() == 1
    p.evaluate("document.querySelector('.nav-logout-form').submit()")
    p.wait_for_load_state("networkidle")
    assert p.locator(".nav-logout-form").count() == 0
    pg.assert_clean()


@pytest.mark.parametrize("width", WIDTHS)
def test_simulator_image_upload_at_widths(browser, base_url, width, tmp_path):
    from PIL import Image

    img = tmp_path / "t.png"
    Image.new("RGB", (64, 48), (200, 40, 40)).save(img)
    pg = Page(browser, width=width, height=900)
    try:
        p = pg.page
        p.goto(base_url + "/simulation")
        p.set_input_files("#imageUpload", str(img))
        p.wait_for_function("document.getElementById('simulatedImage').naturalWidth>0||document.getElementById('simulatedImage').src!==''")
        assert p.evaluate("document.documentElement.scrollWidth<=window.innerWidth+1"), "horizontal overflow"
        pg.assert_clean()
    finally:
        pg.close()


@pytest.mark.parametrize("path", ["/", "/about", "/test", "/d15", "/mosaic", "/simulation", "/login", "/signup", "/privacy"])
def test_axe_wcag_a_aa(pg, base_url, path):
    pg.page.goto(base_url + path)
    pg.page.wait_for_load_state("networkidle")
    violations = pg.axe()
    serious = [v for v in violations if v["impact"] in ("serious", "critical")]
    print(path, json.dumps(violations))
    assert serious == [], serious
    pg.assert_clean()
