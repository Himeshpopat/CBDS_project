import base64
import json
import os
import re
import subprocess
import sys
import zlib
from pathlib import Path
from unittest.mock import patch

import pytest

# Set required env vars before importing app
os.environ.setdefault(
    "SECRET_KEY", "test-only-secret-key-at-least-32-characters-long"
)
os.environ.setdefault("OTP_SENDER_EMAIL", "test-sender@example.com")
os.environ.setdefault("OTP_SENDER_PASSWORD", "test-only-app-password")
os.environ["FLASK_ENV"] = "development"
os.environ["SESSION_COOKIE_SECURE"] = "0"

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

import app as app_module  # noqa: E402


PG_BACKEND = os.environ.get("CBDS_TEST_BACKEND", "").strip().lower() == "postgres"


def _pg_test_urls() -> tuple[str, str]:
    pooled = os.environ.get("TEST_DATABASE_URL", "").strip()
    direct = os.environ.get("TEST_DIRECT_DATABASE_URL", "").strip() or pooled
    if not pooled:
        raise RuntimeError("CBDS_TEST_BACKEND=postgres requires TEST_DATABASE_URL.")
    if pooled == os.environ.get("DATABASE_URL", "").strip():
        raise RuntimeError("TEST_DATABASE_URL must be a throwaway DB, not DATABASE_URL.")
    return pooled, direct


@pytest.fixture()
def client(tmp_path, request):
    """Isolated Flask test client: fresh SQLite DB per test, or a truncated throwaway
    PostgreSQL DB when CBDS_TEST_BACKEND=postgres (tests marked sqlite_only stay on SQLite)."""
    import db as db_mod

    db_file = tmp_path / "test_isolated.db"
    use_pg = PG_BACKEND and request.node.get_closest_marker("sqlite_only") is None
    app_module.app.config["DB_PATH"] = str(db_file)
    app_module.app.config["TESTING"] = True
    if use_pg:
        pooled, direct = _pg_test_urls()
        app_module.app.config["DATABASE_URL"] = pooled
        app_module.app.config["DIRECT_DATABASE_URL"] = direct
        app_module.init_db()
        with app_module.get_db() as conn:
            conn.execute(
                "TRUNCATE TABLE test_results, users, otp_codes, login_attempts "
                "RESTART IDENTITY CASCADE"
            )
    else:
        app_module.app.config["DATABASE_URL"] = ""
        app_module.app.config["DIRECT_DATABASE_URL"] = ""
        app_module.init_db()
    db_mod._invalidate_global_stats_cache()
    app_module.limiter.reset()
    try:
        yield app_module.app.test_client()
    finally:
        app_module.app.config["DATABASE_URL"] = ""
        app_module.app.config["DIRECT_DATABASE_URL"] = ""


def _extract_csrf(html_bytes: bytes) -> str:
    html = html_bytes.decode("utf-8", errors="replace")
    m = re.search(r'name="csrf_token"\s+value="([^"]+)"', html)
    if m:
        return m.group(1)
    m = re.search(r'<meta\s+name="csrf-token"\s+content="([^"]+)"', html)
    if m:
        return m.group(1)
    raise AssertionError("CSRF token not found in HTML")


def _decode_flask_cookie(cookie_value: str) -> dict:
    """Decode the payload of a Flask session cookie (without secret key)."""
    compressed = False
    payload = cookie_value
    if payload.startswith("."):
        compressed = True
        payload = payload[1:]
    data_b64 = payload.split(".")[0]
    padded = data_b64 + "=" * (-len(data_b64) % 4)
    raw = base64.urlsafe_b64decode(padded)
    if compressed:
        raw = zlib.decompress(raw)
    return json.loads(raw.decode("utf-8"))


def _register_and_login(client, username, email, password="StrongPassword123!"):
    signup_page = client.get("/signup")
    csrf = _extract_csrf(signup_page.data)

    captured_otps = []

    def fake_send(recipient, otp_code):
        captured_otps.append((recipient, otp_code))
        return True, ""

    with patch.object(app_module, "_send_otp_email", side_effect=fake_send):
        resp = client.post(
            "/send-otp",
            json={"email": email},
            headers={"X-CSRFToken": csrf},
        )
        assert resp.status_code == 200
        assert resp.get_json()["ok"] is True

    assert len(captured_otps) == 1
    otp_code = captured_otps[0][1]

    resp = client.post(
        "/verify-otp",
        json={"email": email, "otp": otp_code},
        headers={"X-CSRFToken": csrf},
    )
    assert resp.status_code == 200
    token = resp.get_json()["token"]

    resp = client.post(
        "/signup",
        data={
            "csrf_token": csrf,
            "name": f"User {username}",
            "username": username,
            "email": email,
            "age": "28",
            "gender": "Prefer not to say",
            "password": password,
            "password2": password,
            "otp_token": token,
        },
        follow_redirects=False,
    )
    assert resp.status_code == 302

    login_page = client.get("/login")
    login_csrf = _extract_csrf(login_page.data)
    resp = client.post(
        "/login",
        data={
            "csrf_token": login_csrf,
            "login_identity": username,
            "password": password,
        },
        follow_redirects=False,
    )
    assert resp.status_code == 302


def _extract_served_plates(html_bytes: bytes) -> list[dict]:
    m = re.search(
        rb'<script[^>]*id="plate-data"[^>]*>(.*?)</script>',
        html_bytes,
        re.S,
    )
    assert m, "plate-data JSON script tag not found in /test response"
    served = json.loads(m.group(1).decode("utf-8"))
    by_id = {p["id"]: p for p in app_module.ISHIHARA_PLATES}
    return [by_id[item["id"]] for item in served]


# ---------------------------------------------------------------------------
# Security attack tests (Phase 3)
# ---------------------------------------------------------------------------
def test_fail_fast_missing_secrets(tmp_path):
    env = os.environ.copy()
    env.pop("SECRET_KEY", None)
    env.pop("OTP_SENDER_PASSWORD", None)
    env["FLASK_ENV"] = "production"
    proc = subprocess.run(
        [sys.executable, "-c", "import app"],
        cwd=str(ROOT_DIR),
        env=env,
        capture_output=True,
        text=True,
    )
    assert proc.returncode != 0
    assert "Missing required environment variable" in proc.stderr


def test_csrf_less_post_rejected(client):
    assert client.post("/login", data={"login_identity": "a", "password": "b"}).status_code == 400
    assert client.post("/send-otp", json={"email": "a@example.com"}).status_code == 400
    assert client.post("/verify-otp", json={"email": "a@example.com", "otp": "123456"}).status_code == 400
    assert client.post("/send-reset-otp", json={"email": "a@example.com"}).status_code == 400
    assert client.post("/submit-d15", data={"disc_order": "[]"}).status_code == 400
    assert client.post("/ishihara-submit", data={"answersJson": "[]"}).status_code == 400
    assert client.post("/submit-mosaic", data={"mosaicAnswersJson": "[]"}).status_code == 400
    # Logout is POST-only and requires CSRF
    assert client.get("/logout").status_code == 405
    assert client.post("/logout").status_code == 400


def test_idor_user_a_cannot_access_user_b_report_or_pdf(client):
    _register_and_login(client, "alice", "alice@example.com")
    test_page = client.get("/test")
    csrf = _extract_csrf(test_page.data)
    answers = [{"plateId": p["id"], "userAnswer": p["normal_answer"]} for p in _extract_served_plates(test_page.data)]
    res = client.post(
        "/ishihara-submit",
        data={"csrf_token": csrf, "answersJson": json.dumps(answers)},
        follow_redirects=False,
    )
    assert res.status_code == 302

    with app_module.get_db() as conn:
        alice_report_id = conn.execute("SELECT MAX(id) AS max_id FROM test_results").fetchone()["max_id"]

    # Log out Alice
    csrf_dash = _extract_csrf(client.get("/dashboard").data)
    client.post("/logout", data={"csrf_token": csrf_dash})

    # Unauthenticated visitor gets 404 on Alice's report
    assert client.get(f"/report/{alice_report_id}").status_code == 404

    # Register & log in Bob
    _register_and_login(client, "bob", "bob@example.com")
    assert client.get(f"/report/{alice_report_id}").status_code == 404
    assert client.get(f"/download-ishihara-report?id={alice_report_id}").status_code == 404
    assert client.get(f"/download-report?id={alice_report_id}").status_code == 404
    assert client.get(f"/download-mosaic-report?id={alice_report_id}").status_code == 404

    bob_csrf = _extract_csrf(client.get("/reports").data)
    del_resp = client.post(
        f"/reports/{alice_report_id}/delete",
        data={"csrf_token": bob_csrf, "password": "StrongPassword123!"},
    )
    assert del_resp.status_code == 404


def test_otp_not_in_session_cookie_and_6th_wrong_attempt_rejected(client):
    signup_page = client.get("/signup")
    csrf = _extract_csrf(signup_page.data)

    sent = []

    def fake_send(recipient, otp_code):
        sent.append(otp_code)
        return True, ""

    with patch.object(app_module, "_send_otp_email", side_effect=fake_send):
        r = client.post(
            "/send-otp",
            json={"email": "cookiecheck@example.com"},
            headers={"X-CSRFToken": csrf},
        )
        assert r.status_code == 200

    real_otp = sent[0]
    # Inspect session cookie payload — OTP must NOT be present
    session_cookie = client.get_cookie("session")
    assert session_cookie is not None
    decoded = _decode_flask_cookie(session_cookie.value)
    serialized = json.dumps(decoded)
    assert real_otp not in serialized
    assert "otp_data" not in decoded
    assert "reset_otp_data" not in decoded

    # 5 wrong attempts allowed; 5th exhausts, 6th (even with real code!) is rejected
    wrong_otp = "000000" if real_otp != "000000" else "999999"
    for i in range(5):
        vr = client.post(
            "/verify-otp",
            json={"email": "cookiecheck@example.com", "otp": wrong_otp},
            headers={"X-CSRFToken": csrf},
        )
        assert vr.get_json()["ok"] is False

    # 6th attempt using the REAL OTP must still be rejected
    sixth = client.post(
        "/verify-otp",
        json={"email": "cookiecheck@example.com", "otp": real_otp},
        headers={"X-CSRFToken": csrf},
    )
    assert sixth.status_code in (400, 429)
    assert sixth.get_json()["ok"] is False


def test_otp_resend_cooldown(client):
    csrf = _extract_csrf(client.get("/signup").data)
    with patch.object(app_module, "_send_otp_email", return_value=(True, "")):
        first = client.post(
            "/send-otp",
            json={"email": "cool@example.com"},
            headers={"X-CSRFToken": csrf},
        )
        assert first.status_code == 200

        second = client.post(
            "/send-otp",
            json={"email": "cool@example.com"},
            headers={"X-CSRFToken": csrf},
        )
        assert second.status_code == 429
        assert second.get_json()["ok"] is False


def test_login_rate_limit_triggers(client):
    csrf = _extract_csrf(client.get("/login").data)
    statuses = []
    for _ in range(12):
        r = client.post(
            "/login",
            data={
                "csrf_token": csrf,
                "login_identity": "nonexistent",
                "password": "WrongPassword123!",
            },
        )
        statuses.append(r.status_code)
    assert 429 in statuses


def test_account_conflict_and_login_anti_enumeration(client):
    _register_and_login(client, "enumuser", "existing@example.com")
    csrf_out = _extract_csrf(client.get("/dashboard").data)
    client.post("/logout", data={"csrf_token": csrf_out})

    # Clear OTP cooldown so we can test conflict base cases directly
    with app_module.get_db() as conn:
        conn.execute("DELETE FROM otp_codes")

    # Signup base cases: existing email and existing username give clear messages
    csrf_signup = _extract_csrf(client.get("/signup").data)
    r_exist_email = client.post(
        "/send-otp",
        json={"email": "existing@example.com"},
        headers={"X-CSRFToken": csrf_signup},
    )
    assert r_exist_email.status_code == 409
    assert "already exists" in r_exist_email.get_json()["error"].lower()

    r_exist_user = client.post(
        "/send-otp",
        json={"email": "brandnew@example.com", "username": "enumuser"},
        headers={"X-CSRFToken": csrf_signup},
    )
    assert r_exist_user.status_code == 409
    assert "already taken" in r_exist_user.get_json()["error"].lower()

    # Forgot password base case: unregistered email gives clear message
    csrf_reset = _extract_csrf(client.get("/forgot-password").data)
    rr_none = client.post(
        "/send-reset-otp",
        json={"email": "nobody@example.com"},
        headers={"X-CSRFToken": csrf_reset},
    )
    assert rr_none.status_code == 404
    assert "no account found" in rr_none.get_json()["error"].lower()

    # Login still uses identical generic error message for unknown user vs wrong password
    csrf_login = _extract_csrf(client.get("/login").data)
    bad_user = client.post(
        "/login",
        data={"csrf_token": csrf_login, "login_identity": "nobody", "password": "WrongPassword10!"},
    )
    bad_pw = client.post(
        "/login",
        data={"csrf_token": csrf_login, "login_identity": "enumuser", "password": "WrongPassword10!"},
    )
    assert bad_user.status_code == bad_pw.status_code == 401
    assert b"Invalid username/email or password." in bad_user.data
    assert b"Invalid username/email or password." in bad_pw.data


def test_test_email_route_removed(client):
    assert client.get("/test-email").status_code == 404


def test_security_headers_present(client):
    resp = client.get("/")
    assert resp.status_code == 200
    csp = resp.headers.get("Content-Security-Policy", "")
    assert "frame-ancestors 'none'" in csp
    assert "script-src 'self';" in csp
    assert "'unsafe-inline'" not in csp.split("script-src")[1].split(";")[0]
    assert resp.headers.get("X-Frame-Options") == "DENY"
    assert resp.headers.get("X-Content-Type-Options") == "nosniff"
    assert resp.headers.get("Referrer-Policy") == "strict-origin-when-cross-origin"
    assert "geolocation=()" in resp.headers.get("Permissions-Policy", "")

    login_resp = client.get("/login")
    assert "no-store" in login_resp.headers.get("Cache-Control", "")


def test_infra_seo_and_error_pages(client):
    assert client.get("/healthz").status_code == 200
    assert client.get("/robots.txt").status_code == 200
    assert client.get("/sitemap.xml").status_code == 200
    assert client.get("/favicon.ico").status_code == 200
    not_found = client.get("/nonexistent-page-check")
    assert not_found.status_code == 404
    assert b"Page Not Found" in not_found.data


def test_malformed_json_returns_clean_400(client):
    csrf = _extract_csrf(client.get("/signup").data)
    for ep in ("/send-otp", "/verify-otp", "/send-reset-otp", "/verify-reset-otp"):
        r = client.post(
            ep,
            data="{not-valid-json",
            content_type="application/json",
            headers={"X-CSRFToken": csrf},
        )
        assert r.status_code == 400
        body = r.get_json()
        assert body["ok"] is False

        # Non-dict valid JSON must also return clean 400
        r2 = client.post(
            ep,
            data="[1, 2, 3]",
            content_type="application/json",
            headers={"X-CSRFToken": csrf},
        )
        assert r2.status_code == 400
        assert r2.get_json()["ok"] is False


def test_server_side_scoring_ignores_client_tampering(client):
    # 1. Ishihara ignores client normalScore=10 when submitted answers are wrong
    test_page = client.get("/test")
    csrf = _extract_csrf(test_page.data)
    wrong_answers = [{"plateId": p["id"], "userAnswer": "999"} for p in _extract_served_plates(test_page.data)]
    res = client.post(
        "/ishihara-submit",
        data={
            "csrf_token": csrf,
            "normalScore": "10",
            "answersJson": json.dumps(wrong_answers),
        },
        follow_redirects=True,
    )
    assert res.status_code == 200
    assert b"0 / 10" in res.data

    # 2. Mosaic ignores client true_group & type tampering
    m_csrf = _extract_csrf(client.get("/mosaic").data)
    forged_rounds = []
    for plate in app_module.MOSAIC_PLATES:
        forged_rounds.append(
            {
                "id": plate["id"],
                "type": "control",
                "tiles": [
                    {
                        "color": t["color"],
                        "true_group": 0,  # forged!
                        "assigned_group": 0,
                    }
                    for t in plate["tiles"]
                ],
            }
        )
    m_res = client.post(
        "/submit-mosaic",
        data={"csrf_token": m_csrf, "mosaicAnswersJson": json.dumps(forged_rounds)},
        follow_redirects=True,
    )
    assert m_res.status_code == 200
    # Only 9 of 36 tiles per plate actually belong to group 0 -> 27 / 108, NOT 108 / 108
    assert b"27 / 108" in m_res.data

    # 3. D-15 rejects invalid cap permutation with 400
    d_csrf = _extract_csrf(client.get("/d15").data)
    bad_d15 = client.post(
        "/submit-d15",
        data={"csrf_token": d_csrf, "disc_order": json.dumps([0] * 16)},
    )
    assert bad_d15.status_code == 400


# ---------------------------------------------------------------------------
# End-to-end functional walkthrough (Phase 3)
# ---------------------------------------------------------------------------
def test_full_functional_walkthrough(client):
    # 1. Public pages render
    for path in ("/", "/about", "/dashboard", "/simulation", "/test", "/d15", "/mosaic"):
        assert client.get(path).status_code == 200

    # 2. Signup + Login
    _register_and_login(client, "patient1", "patient1@example.com", "MySecurePass10!")

    # 3. Ishihara test -> Result -> Report view -> PDF download
    test_page = client.get("/test")
    t_csrf = _extract_csrf(test_page.data)
    answers = [{"plateId": p["id"], "userAnswer": p["normal_answer"]} for p in _extract_served_plates(test_page.data)]
    assert client.post(
        "/ishihara-submit",
        data={"csrf_token": t_csrf, "answersJson": json.dumps(answers)},
        follow_redirects=True,
    ).status_code == 200
    pdf1 = client.get("/download-ishihara-report")
    assert pdf1.status_code == 200
    assert pdf1.data.startswith(b"%PDF-")

    # 4. D-15 test -> PDF download
    d_csrf = _extract_csrf(client.get("/d15").data)
    assert client.post(
        "/submit-d15",
        data={"csrf_token": d_csrf, "disc_order": json.dumps(list(range(16)))},
        follow_redirects=True,
    ).status_code == 200
    pdf2 = client.get("/download-report")
    assert pdf2.status_code == 200
    assert pdf2.data.startswith(b"%PDF-")

    # 5. Mosaic test -> PDF download
    m_csrf = _extract_csrf(client.get("/mosaic").data)
    rounds = [
        {
            "id": plate["id"],
            "tiles": [{"color": t["color"], "assigned_group": t["true_group"]} for t in plate["tiles"]],
        }
        for plate in app_module.MOSAIC_PLATES
    ]
    assert client.post(
        "/submit-mosaic",
        data={"csrf_token": m_csrf, "mosaicAnswersJson": json.dumps(rounds)},
        follow_redirects=True,
    ).status_code == 200
    pdf3 = client.get("/download-mosaic-report")
    assert pdf3.status_code == 200
    assert pdf3.data.startswith(b"%PDF-")

    # 6. Reports list + report detail + delete single report
    reports_resp = client.get("/reports")
    assert reports_resp.status_code == 200
    assert b"Ishihara" in reports_resp.data
    with app_module.get_db() as conn:
        ids = [r["id"] for r in conn.execute("SELECT id FROM test_results ORDER BY id").fetchall()]
    assert len(ids) == 3
    assert client.get(f"/report/{ids[0]}").status_code == 200

    del_csrf = _extract_csrf(reports_resp.data)
    client.post(
        f"/reports/{ids[0]}/delete",
        data={"csrf_token": del_csrf, "password": "MySecurePass10!"},
        follow_redirects=True,
    )
    with app_module.get_db() as conn:
        remaining = conn.execute("SELECT COUNT(*) AS cnt FROM test_results").fetchone()["cnt"]
    assert remaining == 2

    # 7. Password reset + session invalidation
    r_csrf = _extract_csrf(client.get("/forgot-password").data)
    reset_otps = []
    with patch.object(app_module, "_send_otp_email", side_effect=lambda e, c: (reset_otps.append(c) or True, "")):
        assert client.post(
            "/send-reset-otp",
            json={"email": "patient1@example.com"},
            headers={"X-CSRFToken": r_csrf},
        ).status_code == 200

    vr = client.post(
        "/verify-reset-otp",
        json={"email": "patient1@example.com", "otp": reset_otps[0]},
        headers={"X-CSRFToken": r_csrf},
    )
    assert vr.status_code == 200
    reset_token = vr.get_json()["token"]

    reset_res = client.post(
        "/forgot-password",
        data={
            "csrf_token": r_csrf,
            "email": "patient1@example.com",
            "password": "NewStrongPassword20!",
            "password2": "NewStrongPassword20!",
            "reset_token": reset_token,
        },
        follow_redirects=False,
    )
    assert reset_res.status_code == 302

    # Login with new password
    l_csrf = _extract_csrf(client.get("/login").data)
    assert client.post(
        "/login",
        data={
            "csrf_token": l_csrf,
            "login_identity": "patient1",
            "password": "NewStrongPassword20!",
        },
        follow_redirects=False,
    ).status_code == 302

    # 8. Account deletion removes user and remaining results
    acct_csrf = _extract_csrf(client.get("/reports").data)
    acct_del = client.post(
        "/account/delete",
        data={"csrf_token": acct_csrf, "password": "NewStrongPassword20!"},
        follow_redirects=True,
    )
    assert acct_del.status_code == 200
    with app_module.get_db() as conn:
        assert conn.execute("SELECT COUNT(*) AS cnt FROM users").fetchone()["cnt"] == 0
        assert conn.execute("SELECT COUNT(*) AS cnt FROM test_results").fetchone()["cnt"] == 0


def test_password_reset_invalidates_prior_sessions(client):
    _register_and_login(client, "victim", "victim@example.com", "OldStrongPass10!")
    assert b"Welcome, victim" in client.get("/dashboard").data

    # Simulate a second browser client resetting the password
    client2 = app_module.app.test_client()
    r_csrf = _extract_csrf(client2.get("/forgot-password").data)
    otps = []
    with patch.object(app_module, "_send_otp_email", side_effect=lambda e, c: (otps.append(c) or True, "")):
        assert client2.post(
            "/send-reset-otp",
            json={"email": "victim@example.com"},
            headers={"X-CSRFToken": r_csrf},
        ).status_code == 200

    vr = client2.post(
        "/verify-reset-otp",
        json={"email": "victim@example.com", "otp": otps[0]},
        headers={"X-CSRFToken": r_csrf},
    )
    token = vr.get_json()["token"]
    client2.post(
        "/forgot-password",
        data={
            "csrf_token": r_csrf,
            "email": "victim@example.com",
            "password": "NewerStrongPass20!",
            "password2": "NewerStrongPass20!",
            "reset_token": token,
        },
        follow_redirects=False,
    )

    # Prior session on client 1 must be invalidated immediately
    dash = client.get("/dashboard")
    assert b"Welcome, victim" not in dash.data
    assert client.get("/reports").data.find(b"No reports yet") != -1


def test_guest_session_ownership_and_safe_pending_download(client):
    # Guest takes D-15 test
    d_csrf = _extract_csrf(client.get("/d15").data)
    res = client.post(
        "/submit-d15",
        data={"csrf_token": d_csrf, "disc_order": json.dumps(list(range(16)))},
        follow_redirects=False,
    )
    assert res.status_code == 302
    with app_module.get_db() as conn:
        guest_rid = conn.execute("SELECT MAX(id) AS max_id FROM test_results").fetchone()["max_id"]

    # Same guest can view AND download own report PDF without logging in
    assert client.get(f"/report/{guest_rid}").status_code == 200
    guest_pdf_by_id = client.get(f"/download-report?id={guest_rid}")
    assert guest_pdf_by_id.status_code == 200
    assert guest_pdf_by_id.data.startswith(b"%PDF-")
    guest_pdf_session = client.get("/download-report")
    assert guest_pdf_session.status_code == 200
    assert guest_pdf_session.data.startswith(b"%PDF-")

    # A different browser/guest gets 404 for both HTML and PDF download
    other_guest = app_module.app.test_client()
    assert other_guest.get(f"/report/{guest_rid}").status_code == 404
    assert other_guest.get(f"/download-report?id={guest_rid}").status_code == 404

    # Host header mismatch (cookie not sent) returns 404 cleanly
    dl_mismatch = client.get(
        f"/download-report?id={guest_rid}",
        headers={"Host": "evil.attacker.example"},
        follow_redirects=False,
    )
    assert dl_mismatch.status_code == 404

    # Guest result is adopted cleanly upon registration & login
    _register_and_login(client, "adopter", "adopter@example.com")
    reps = client.get("/reports")
    assert f"/report/{guest_rid}".encode() in reps.data
    pdf_dl = client.get(f"/download-report?id={guest_rid}")
    assert pdf_dl.status_code == 200
    assert pdf_dl.data.startswith(b"%PDF-")


def test_expired_otp_cleanup_on_issue(client):
    with app_module.get_db() as conn:
        conn.execute(
            "INSERT INTO otp_codes (email, purpose, code_hash, expires_at, attempts, used, created_at) "
            "VALUES (%s, %s, %s, %s, 0, 1, %s)",
            (
                "stale@example.com",
                "signup",
                "deadbeef",
                "2020-01-01T00:00:00+00:00",
                "2020-01-01T00:00:00+00:00",
            ),
        )
        assert conn.execute("SELECT COUNT(*) AS cnt FROM otp_codes").fetchone()["cnt"] == 1

    csrf = _extract_csrf(client.get("/signup").data)
    with patch.object(app_module, "_send_otp_email", return_value=(True, "")):
        r = client.post(
            "/send-otp",
            json={"email": "fresh@example.com"},
            headers={"X-CSRFToken": csrf},
        )
        assert r.status_code == 200

    with app_module.get_db() as conn:
        emails = [
            row["email"]
            for row in conn.execute("SELECT email FROM otp_codes").fetchall()
        ]
    assert "stale@example.com" not in emails
    assert "fresh@example.com" in emails


def test_proxyfix_active_in_render_production():
    env = os.environ.copy()
    env["SECRET_KEY"] = "prod-test-secret-key-at-least-32-chars-long"
    env["OTP_SENDER_EMAIL"] = "sender@example.com"
    env["OTP_SENDER_PASSWORD"] = "prod-app-password"
    env["RENDER"] = "true"
    env["FLASK_ENV"] = "production"
    script = (
        "import app; "
        "from werkzeug.middleware.proxy_fix import ProxyFix; "
        "assert isinstance(app.app.wsgi_app, ProxyFix); "
        "c = app.app.test_client(); "
        "r = c.get('/', headers={'X-Forwarded-Proto': 'https', 'X-Forwarded-For': '203.0.113.42'}); "
        "assert 'Strict-Transport-Security' in r.headers"
    )
    proc = subprocess.run(
        [sys.executable, "-c", script],
        cwd=str(ROOT_DIR),
        env=env,
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stderr


def test_send_otp_uses_configured_brevo_smtp(monkeypatch):
    monkeypatch.setattr(app_module, "BREVO_API_KEY", "")
    monkeypatch.setattr(app_module, "SMTP_HOST", "smtp-relay.brevo.com")
    monkeypatch.setattr(app_module, "SMTP_PORT", 587)
    monkeypatch.setattr(app_module, "SMTP_USER", "brevo-login@smtp-brevo.com")
    monkeypatch.setattr(app_module, "OTP_SENDER_EMAIL", "verified@example.com")
    monkeypatch.setattr(app_module, "OTP_SENDER_PASSWORD", "brevo-smtp-key")

    calls = {}

    class DummySMTP:
        def __init__(self, host, port, timeout=None):
            calls["init"] = (host, port, timeout)

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def starttls(self):
            calls["starttls"] = True

        def login(self, user, password):
            calls["login"] = (user, password)

        def sendmail(self, from_addr, to_addr, msg):
            calls["sendmail"] = (from_addr, to_addr, "123456" in msg)

    with patch.object(app_module.smtplib, "SMTP", DummySMTP):
        ok, err = app_module._send_otp_email("user@example.com", "123456")

    assert ok is True
    assert err == ""
    assert calls["init"] == ("smtp-relay.brevo.com", 587, 15)
    assert calls["starttls"] is True
    assert calls["login"] == ("brevo-login@smtp-brevo.com", "brevo-smtp-key")
    assert calls["sendmail"] == ("verified@example.com", "user@example.com", True)


def test_send_otp_uses_brevo_https_api(monkeypatch):
    monkeypatch.setattr(app_module, "BREVO_API_KEY", "xkeysib-test-api-key")
    monkeypatch.setattr(app_module, "OTP_SENDER_EMAIL", "verified@example.com")

    calls = {}

    class DummyResponse:
        status = 201

        def read(self):
            return b'{"messageId":"<abc@brevo>"}'

    class DummyHTTPSConnection:
        def __init__(self, host, port, timeout=None):
            calls["init"] = (host, port, timeout)

        def request(self, method, path, body=None, headers=None):
            calls["request"] = (method, path, json.loads(body), headers)

        def getresponse(self):
            return DummyResponse()

        def close(self):
            calls["closed"] = True

    with patch.object(app_module.http.client, "HTTPSConnection", DummyHTTPSConnection):
        ok, err = app_module._send_otp_email("user@example.com", "654321")

    assert ok is True
    assert err == ""
    assert calls["init"] == ("api.brevo.com", 443, 15)
    method, path, body, headers = calls["request"]
    assert method == "POST"
    assert path == "/v3/smtp/email"
    assert body["sender"]["email"] == "verified@example.com"
    assert body["to"] == [{"email": "user@example.com"}]
    assert "654321" in body["htmlContent"]
    assert headers["api-key"] == "xkeysib-test-api-key"
    assert calls["closed"] is True


def test_display_readiness_parsing_and_persistence(client):
    # Optimal user-verified check
    opt = app_module._parse_display_readiness(
        json.dumps(
            {
                "checked": True,
                "contrast_ok": True,
                "filters_off": True,
                "lighting_ok": True,
                "bw_mode": False,
                "gamut": "p3",
            }
        )
    )
    assert opt["status"] == "Optimal (User-Verified)"
    assert opt["tone"] == "good"

    # Suboptimal when B/W mode active or warm filter not confirmed
    sub = app_module._parse_display_readiness(
        json.dumps(
            {
                "checked": True,
                "contrast_ok": True,
                "filters_off": False,
                "lighting_ok": True,
                "bw_mode": False,
            }
        )
    )
    assert sub["status"] == "Suboptimal (Conditions Flagged)"
    assert sub["tone"] == "warn"

    # Malformed / oversized falls back safely to Unverified
    assert app_module._parse_display_readiness("{bad-json")["status"] == "Unverified"
    assert app_module._parse_display_readiness("x" * 2048)["status"] == "Unverified"

    # Submitted D-15 carries verified readiness onto /result
    d_csrf = _extract_csrf(client.get("/d15").data)
    res = client.post(
        "/submit-d15",
        data={
            "csrf_token": d_csrf,
            "disc_order": json.dumps(list(range(16))),
            "displayReadinessJson": json.dumps(
                {
                    "checked": True,
                    "contrast_ok": True,
                    "filters_off": True,
                    "lighting_ok": True,
                    "bw_mode": False,
                    "gamut": "srgb",
                }
            ),
        },
        follow_redirects=True,
    )
    assert res.status_code == 200
    assert b"Optimal (User-Verified)" in res.data


def test_unified_profile_synthesis_edge_cases():
    # 1. Incomplete (1/3) + Inconclusive Mosaic excluded
    prof_inc = app_module.build_unified_profile(
        [
            {
                "id": 2,
                "test_type": "mosaic",
                "score": 12,
                "total_questions": 108,
                "diagnosis": "Test Inconclusive (Control Plate Accuracy Below Threshold)",
                "timestamp": "2026-12-10 10:00:00",
                "report_data": json.dumps({"summary": {}}),
            }
        ]
    )
    assert prof_inc["agreement_level"] == "Inconclusive"
    assert len(prof_inc["inconclusive_notes"]) == 1
    assert prof_inc["simulator_preset"]["is_estimated"] is False

    # 2. Clinical Split: Ishihara Protan + D-15 Normal -> Mild Protan Screening Signal
    prof_split = app_module.build_unified_profile(
        [
            {
                "id": 10,
                "test_type": "ishihara",
                "score": 7,
                "total_questions": 10,
                "diagnosis": "Mild Protanomaly (Weak Red Sensitivity)",
                "timestamp": "2026-12-10 10:05:00",
                "report_data": json.dumps({"summary": {}}),
            },
            {
                "id": 11,
                "test_type": "d15",
                "score": 100,
                "total_questions": 100,
                "diagnosis": "Normal Color Vision",
                "timestamp": "2026-12-10 10:10:00",
                "report_data": json.dumps({"summary": {"confusion_axis": None}}),
            },
        ]
    )
    assert "Expected Clinical Split" in prof_split["agreement_level"]
    assert prof_split["simulator_preset"]["axis"] == "protanopia"
    assert prof_split["simulator_preset"]["severity"] == 100
    assert "Illustrative" in prof_split["simulator_preset"]["label"]
    assert prof_split["simulator_preset"]["is_estimated"] is True

    # 3. Conflicting axes: Protan + Tritan
    prof_conf = app_module.build_unified_profile(
        [
            {
                "id": 20,
                "test_type": "ishihara",
                "score": 4,
                "total_questions": 10,
                "diagnosis": "Protanopia (Severe Red-Green Deficiency — Red Blind)",
                "timestamp": "2026-12-10 10:05:00",
                "report_data": json.dumps({"summary": {}}),
            },
            {
                "id": 21,
                "test_type": "d15",
                "score": 60,
                "total_questions": 100,
                "diagnosis": "Tritanopia (Severe Blue-Yellow Deficiency — Blue Blind)",
                "timestamp": "2026-12-10 10:10:00",
                "report_data": json.dumps({"summary": {"confusion_axis": "Tritan"}}),
            },
        ]
    )
    assert prof_conf["agreement_level"] == "Conflicting Axes"


def test_unified_report_pdf_and_personalized_simulator(client):
    # Guest with no tests in session redirects cleanly to /reports (no forced login)
    anon_dl = client.get("/download-unified-report")
    assert anon_dl.status_code == 302
    assert "/reports" in anon_dl.location

    # Guest who completed a test CAN download session-scoped unified PDF directly
    d_csrf = _extract_csrf(client.get("/d15").data)
    client.post(
        "/submit-d15",
        data={"csrf_token": d_csrf, "disc_order": json.dumps(list(range(16)))},
        follow_redirects=False,
    )
    guest_updf = client.get("/download-unified-report")
    assert guest_updf.status_code == 200
    assert guest_updf.data.startswith(b"%PDF-")

    _register_and_login(client, "unified_u", "unified@example.com", "MySecurePass10!")

    # Submit Ishihara (with Protan answers) & D-15 (Protan crossing)
    test_page = client.get("/test")
    t_csrf = _extract_csrf(test_page.data)
    answers = []
    for p in _extract_served_plates(test_page.data):
        ans = p.get("protan_answer") or "0"
        answers.append({"plateId": p["id"], "userAnswer": ans})
    client.post(
        "/ishihara-submit",
        data={"csrf_token": t_csrf, "answersJson": json.dumps(answers)},
        follow_redirects=True,
    )

    ur = client.get("/unified-report")
    assert ur.status_code == 200
    assert b"Unified Screening Report" in ur.data

    pdf = client.get("/download-unified-report")
    assert pdf.status_code == 200
    assert pdf.data.startswith(b"%PDF-")

    sim = client.get("/simulation")
    assert sim.status_code == 200
    assert b"simSeverityRange" in sim.data
    assert b"sim-preset-data" in sim.data
    assert b"Apply My Profile" in sim.data


def test_medical_scoring_plate4_control_and_mosaic_thresholds(client):
    # 1. Plate 4 is vanishing "2"
    plate4 = next(p for p in app_module.ISHIHARA_PLATES if p["id"] == 4)
    assert plate4["type"] == "vanishing"
    assert plate4["normal_answer"] == "2"
    assert app_module._score_plate(plate4, "2")["result"] == "normal"
    assert app_module._score_plate(plate4, "0")["result"] == "colorblind"

    # 2. Control Plate #1 missed -> Inconclusive Ishihara result
    test_page = client.get("/test")
    t_csrf = _extract_csrf(test_page.data)
    served = _extract_served_plates(test_page.data)
    missed_ctrl = [
        {"plateId": p["id"], "userAnswer": "0" if p["id"] == 1 else p["normal_answer"]}
        for p in served
    ]
    res_inc = client.post(
        "/ishihara-submit",
        data={"csrf_token": t_csrf, "answersJson": json.dumps(missed_ctrl)},
        follow_redirects=True,
    )
    assert res_inc.status_code == 200
    assert b"Test Inconclusive" in res_inc.data

    # 3. Mosaic significant & general thresholds are now reachable
    assert "Significant Red-Green" in app_module.diagnose_mosaic(
        {"control_accuracy": 1.0, "total_rg_errors": 6, "total_tritan_errors": 0, "total_tiles": 108, "rg_total": 36, "by_total": 36}
    )
    assert "Significant Blue-Yellow" in app_module.diagnose_mosaic(
        {"control_accuracy": 1.0, "total_rg_errors": 0, "total_tritan_errors": 6, "total_tiles": 108, "rg_total": 36, "by_total": 36}
    )
    assert "Multiple Axes Affected" in app_module.diagnose_mosaic(
        {"control_accuracy": 1.0, "total_rg_errors": 5, "total_tritan_errors": 5, "total_tiles": 108, "rg_total": 36, "by_total": 36}
    )

    # 4. Accessibility landmarks present across pages
    for path in ("/", "/login", "/test", "/d15", "/mosaic", "/simulation", "/reports", "/privacy"):
        page = client.get(path)
        assert page.status_code == 200
        assert b'id="main-content"' in page.data
        assert b"skip-link" in page.data


def test_rate_limit_exempts_static_and_healthz(client):
    # Static assets and /healthz must not consume global rate limits
    for _ in range(150):
        r = client.get("/static/css/style.css")
        assert r.status_code == 200
    hz = client.get("/healthz")
    assert hz.status_code == 200
    hz_json = hz.get_json()
    assert hz_json["status"] == "ok"
    assert "metrics" in hz_json


def test_privacy_policy_and_seo_routes(client):
    priv = client.get("/privacy")
    assert priv.status_code == 200
    assert b"Privacy Policy" in priv.data
    assert b"100% locally in your browser" in priv.data

    smap = client.get("/sitemap.xml")
    assert smap.status_code == 200
    assert b"/privacy</loc>" in smap.data

    rob = client.get("/robots.txt")
    assert rob.status_code == 200
    assert b"Disallow: /download-unified-report" in rob.data


@pytest.mark.sqlite_only
def test_database_backup_and_recovery(client, tmp_path):
    import db_backup

    # Seed a test result into the active isolated DB
    d_csrf = _extract_csrf(client.get("/d15").data)
    client.post(
        "/submit-d15",
        data={"csrf_token": d_csrf, "disc_order": json.dumps(list(range(16)))},
        follow_redirects=False,
    )
    db_path = app_module.app.config["DB_PATH"]
    backup_dir = tmp_path / "backups"

    bak_file = db_backup.backup_database(source_path=db_path, backup_dir=str(backup_dir), keep_last=5)
    ok, msg = db_backup.verify_database_integrity(bak_file)
    assert ok is True, msg

    # Wipe rows in live DB to simulate data loss, then restore from backup
    with app_module.get_db() as conn:
        conn.execute("DELETE FROM test_results")
        assert conn.execute("SELECT COUNT(*) AS cnt FROM test_results").fetchone()["cnt"] == 0

    db_backup.restore_database(bak_file, target_path=db_path)
    ok_after, msg_after = db_backup.verify_database_integrity(db_path)
    assert ok_after is True, msg_after

    with app_module.get_db() as conn:
        restored_cnt = conn.execute("SELECT COUNT(*) AS cnt FROM test_results").fetchone()["cnt"]
        assert restored_cnt == 1


def test_sql_placeholder_scanner_preserves_quotes_and_comments():
    import db as db_mod

    sql = (
        "-- comment with %s placeholder\n"
        "SELECT 'literal %s inside quotes', 'escaped '' %s '' quote', "
        "'backslash \\' %s', \"col_%s\" /* block %s comment */ "
        "FROM users WHERE email = %s AND username = %s"
    )
    converted = db_mod.convert_pg_to_sqlite_placeholders(sql)
    expected = (
        "-- comment with %s placeholder\n"
        "SELECT 'literal %s inside quotes', 'escaped '' %s '' quote', "
        "'backslash \\' %s', \"col_%s\" /* block %s comment */ "
        "FROM users WHERE email = ? AND username = ?"
    )
    assert converted == expected


def test_postgres_init_requires_direct_database_url(monkeypatch):
    import db as db_mod

    monkeypatch.setitem(
        app_module.app.config,
        "DATABASE_URL",
        "postgresql://user:pass@ep-pooler.example.neon.tech/neondb?sslmode=require",
    )
    monkeypatch.setitem(app_module.app.config, "DIRECT_DATABASE_URL", "")
    with pytest.raises(RuntimeError, match="DIRECT_DATABASE_URL is required"):
        db_mod.init_db()


def test_d15_reversed_and_screening_signal_classification(client):
    # Reversed arrangement (TES=26, cross<=1) must be flagged Inconclusive, never Borderline
    rev_summary = app_module.score_d15([0] + list(range(14, 0, -1)) + [15])
    rev_diag = app_module.diagnose_d15(rev_summary)
    assert "Inconclusive" in rev_diag

    # High non-crossing error (error > 4, cross == 0) must not say Mild
    high_non_cross = app_module.diagnose_d15(
        {"total_error_score": 10, "crossings": 0, "confusion_axis": None, "axis_crossings": {}}
    )
    assert "Significant Arrangement Deviation" in high_non_cross

    # Severe crossings use screening-signal wording rather than clinical "Blind" diagnosis
    sev_protan = app_module.diagnose_d15(
        {
            "total_error_score": 28,
            "crossings": 3,
            "confusion_axis": "Protan",
            "axis_crossings": {"Protan": 3, "Deutan": 0, "Tritan": 0},
        }
    )
    assert "Severe Protan Screening Signal" in sev_protan
    assert "Blind" not in sev_protan

    # Guest /result includes Unified Report button & Screening Limitations spacing
    d_csrf = _extract_csrf(client.get("/d15").data)
    res = client.post(
        "/submit-d15",
        data={"csrf_token": d_csrf, "disc_order": json.dumps(list(range(16)))},
        follow_redirects=True,
    )
    assert res.status_code == 200
    assert b"/unified-report" in res.data
    assert b"Screening Limitations:" in res.data


def test_neon_postgres_end_to_end_when_configured():
    """
    Run full end-to-end integration against a disposable Neon test branch/database
    when TEST_DATABASE_URL and TEST_DIRECT_DATABASE_URL are explicitly set.
    Refuses to run against production or when TEST_DATABASE_URL == DATABASE_URL.
    """
    test_pooled = os.environ.get("TEST_DATABASE_URL", "").strip()
    test_direct = os.environ.get("TEST_DIRECT_DATABASE_URL", "").strip()
    if not test_pooled or not test_direct:
        pytest.skip("TEST_DATABASE_URL / TEST_DIRECT_DATABASE_URL not set for disposable Neon test.")

    prod_url = os.environ.get("DATABASE_URL", "").strip()
    if os.environ.get("FLASK_ENV") == "production" or os.environ.get("RENDER"):
        raise RuntimeError("Refusing to run destructive Neon tests in production.")
    if prod_url and test_pooled == prod_url:
        raise RuntimeError("TEST_DATABASE_URL must point to a separate disposable branch/DB, not DATABASE_URL.")

    import db as db_mod
    import db_backup

    prev_db_url = app_module.app.config.get("DATABASE_URL", "")
    prev_direct_url = app_module.app.config.get("DIRECT_DATABASE_URL", "")
    try:
        app_module.app.config["DATABASE_URL"] = test_pooled
        app_module.app.config["DIRECT_DATABASE_URL"] = test_direct
        app_module.app.config["TESTING"] = True
        app_module.limiter.reset()

        # 1. One-time idempotent schema init via direct URL + schema verification
        db_mod.init_db()
        ok, msg = db_backup.verify_postgres_schema(test_direct)
        assert ok is True, msg

        # Clean disposable test tables before running E2E flow
        with db_mod.get_db() as conn:
            conn.execute("TRUNCATE TABLE test_results, users, otp_codes, login_attempts RESTART IDENTITY CASCADE")

        c = app_module.app.test_client()
        _register_and_login(c, "neonuser", "neonuser@example.com", "NeonStrongPass10!")

        # 2. Submit Ishihara, D-15, and Mosaic
        t_page = c.get("/test")
        t_csrf = _extract_csrf(t_page.data)
        ish_res = c.post(
            "/ishihara-submit",
            data={
                "csrf_token": t_csrf,
                "answersJson": json.dumps(
                    [{"plateId": p["id"], "userAnswer": p["normal_answer"] or "0"} for p in _extract_served_plates(t_page.data)]
                ),
            },
            follow_redirects=False,
        )
        assert ish_res.status_code == 302
        ish_pdf = c.get("/download-ishihara-report")
        assert ish_pdf.status_code == 200
        assert ish_pdf.data.startswith(b"%PDF-")

        d_csrf = _extract_csrf(c.get("/d15").data)
        d15_res = c.post(
            "/submit-d15",
            data={"csrf_token": d_csrf, "disc_order": json.dumps(list(range(16)))},
            follow_redirects=False,
        )
        assert d15_res.status_code == 302
        d15_pdf = c.get("/download-report")
        assert d15_pdf.status_code == 200
        assert d15_pdf.data.startswith(b"%PDF-")

        m_csrf = _extract_csrf(c.get("/mosaic").data)
        m_rounds = [
            {
                "id": p["id"],
                "tiles": [
                    {"color": t["color"], "assigned_group": t["true_group"]}
                    for t in p["tiles"]
                ],
            }
            for p in app_module.MOSAIC_PLATES
        ]
        mos_res = c.post(
            "/submit-mosaic",
            data={"csrf_token": m_csrf, "mosaicAnswersJson": json.dumps(m_rounds)},
            follow_redirects=False,
        )
        assert mos_res.status_code == 302
        mos_pdf = c.get("/download-mosaic-report")
        assert mos_pdf.status_code == 200
        assert mos_pdf.data.startswith(b"%PDF-")

        # 3. Verify persistence across pool close/recreate (simulated restart)
        db_mod.close_pg_pools()
        reps = c.get("/reports")
        assert reps.status_code == 200
        assert b"Ishihara" in reps.data
        assert b"D-15" in reps.data or b"Farnsworth" in reps.data
        assert b"Mosaic" in reps.data

        ur = c.get("/unified-report")
        assert ur.status_code == 200
        pdf = c.get("/download-unified-report")
        assert pdf.status_code == 200
        assert pdf.data.startswith(b"%PDF-")

        # 4. User isolation check
        other = app_module.app.test_client()
        with db_mod.get_db() as conn:
            rid = conn.execute("SELECT MAX(id) AS max_id FROM test_results").fetchone()["max_id"]
        assert other.get(f"/report/{rid}").status_code == 404
        assert c.get("/healthz").get_json()["backend"] == "postgresql"
    finally:
        db_mod.close_pg_pools()
        app_module.app.config["DATABASE_URL"] = prev_db_url
        app_module.app.config["DIRECT_DATABASE_URL"] = prev_direct_url


# ---------------------------------------------------------------------------
# Task 6: throttled login_attempts pruning (runs on SQLite and PostgreSQL)
# ---------------------------------------------------------------------------
def test_login_attempts_older_than_24h_are_pruned_throttled(client):
    import auth_service as auth_mod
    from datetime import datetime, timedelta

    now = datetime(2030, 1, 2, 12, 0, 0)
    old_ts = (now - timedelta(hours=25)).isoformat()
    fresh_ts = (now - timedelta(hours=23)).isoformat()
    key = "test-prune-key"
    auth_mod._LOGIN_PRUNE_LAST.pop(key, None)
    with app_module.get_db() as conn:
        for ip, ts in (("10.0.0.1", old_ts), ("10.0.0.2", fresh_ts)):
            conn.execute(
                "INSERT INTO login_attempts (ip, failed_count, locked_until, last_attempt_at) "
                "VALUES (%s, %s, %s, %s)",
                (ip, 1, None, ts),
            )
        # First call prunes only the >24h row
        assert auth_mod._prune_login_attempts(conn, now, key=key) is True
        ips = {r["ip"] for r in conn.execute("SELECT ip FROM login_attempts").fetchall()}
        assert ips == {"10.0.0.2"}

        # Within the throttle interval a second call is a no-op even with a new stale row
        conn.execute(
            "INSERT INTO login_attempts (ip, failed_count, locked_until, last_attempt_at) "
            "VALUES (%s, %s, %s, %s)",
            ("10.0.0.3", 1, None, old_ts),
        )
        assert auth_mod._prune_login_attempts(conn, now, key=key) is False
        assert conn.execute("SELECT COUNT(*) AS c FROM login_attempts").fetchone()["c"] == 2

        # force=True (or an elapsed interval) prunes again
        assert auth_mod._prune_login_attempts(conn, now, key=key, force=True) is True
        ips = {r["ip"] for r in conn.execute("SELECT ip FROM login_attempts").fetchall()}
        assert ips == {"10.0.0.2"}


def test_failed_ip_attempt_write_path_triggers_prune(client):
    import auth_service as auth_mod
    from datetime import datetime, timedelta

    now = datetime(2030, 1, 2, 12, 0, 0)
    auth_mod._LOGIN_PRUNE_LAST.clear()
    with app_module.get_db() as conn:
        conn.execute(
            "INSERT INTO login_attempts (ip, failed_count, locked_until, last_attempt_at) "
            "VALUES (%s, %s, %s, %s)",
            ("10.9.9.9", 3, None, (now - timedelta(hours=30)).isoformat()),
        )
        auth_mod._record_failed_ip_attempt(conn, "10.1.1.1", now)
        ips = {r["ip"] for r in conn.execute("SELECT ip FROM login_attempts").fetchall()}
    assert ips == {"10.1.1.1"}


# ---------------------------------------------------------------------------
# Task 1: %s -> ? placeholder converter unit tests
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "sql, expected",
    [
        ("SELECT * FROM t WHERE a = %s", "SELECT * FROM t WHERE a = ?"),
        ("a = %s AND b = %s AND c = %s", "a = ? AND b = ? AND c = ?"),
        # single-quoted literals are preserved, including '' and backslash escapes
        ("SELECT '%s' WHERE a = %s", "SELECT '%s' WHERE a = ?"),
        ("SELECT 'it''s %s' WHERE a = %s", "SELECT 'it''s %s' WHERE a = ?"),
        ("SELECT 'a\\'%s' WHERE a = %s", "SELECT 'a\\'%s' WHERE a = ?"),
        # double-quoted identifiers
        ('SELECT "col_%s" FROM t WHERE a = %s', 'SELECT "col_%s" FROM t WHERE a = ?'),
        ('SELECT "a""%s" FROM t WHERE a = %s', 'SELECT "a""%s" FROM t WHERE a = ?'),
        # comments
        ("-- %s here\nSELECT %s", "-- %s here\nSELECT ?"),
        ("SELECT /* %s */ %s", "SELECT /* %s */ ?"),
        ("SELECT 1 -- trailing %s", "SELECT 1 -- trailing %s"),
        # LIKE patterns written the way psycopg requires ('%%' == literal '%')
        ("WHERE n LIKE '%%x%%' AND a = %s", "WHERE n LIKE '%x%' AND a = ?"),
        ("WHERE n LIKE %s", "WHERE n LIKE ?"),
        # a LIKE pattern with single % inside quotes (no %s) is untouched
        ("WHERE n LIKE '%x%'", "WHERE n LIKE '%x%'"),
        # %% outside quotes is a literal percent (modulo operator)
        ("SELECT a %% 2 FROM t WHERE b = %s", "SELECT a % 2 FROM t WHERE b = ?"),
        # no placeholders / empty
        ("SELECT 1", "SELECT 1"),
        ("", ""),
        # unterminated quote must not hang or raise
        ("SELECT 'abc %s", "SELECT 'abc %s"),
    ],
)
def test_placeholder_converter_vectors(sql, expected):
    import db as db_mod

    assert db_mod.convert_pg_to_sqlite_placeholders(sql) == expected


def test_placeholder_converter_runs_like_query_on_active_backend(client):
    """'%%' LIKE patterns must behave identically on SQLite and PostgreSQL."""
    with app_module.get_db() as conn:
        conn.execute(
            "INSERT INTO users (name, username, email, password) VALUES (%s, %s, %s, %s)",
            ("Ada Lovelace", "ada", "ada@example.com", "x"),
        )
        conn.execute(
            "INSERT INTO users (name, username, email, password) VALUES (%s, %s, %s, %s)",
            ("Bob", "bob", "bob@example.com", "x"),
        )
        rows = conn.execute(
            "SELECT username FROM users WHERE name LIKE '%%ove%%' AND email = %s",
            ("ada@example.com",),
        ).fetchall()
        assert [r["username"] for r in rows] == ["ada"]
        rows = conn.execute(
            "SELECT username FROM users WHERE name LIKE %s ORDER BY username",
            ("%o%",),
        ).fetchall()
        assert [r["username"] for r in rows] == ["ada", "bob"]


# ---------------------------------------------------------------------------
# Task 5: rate-limiter storage configuration parsing
# ---------------------------------------------------------------------------
def test_ratelimit_storage_uri_parsing():
    import config as cfg

    assert cfg.resolve_ratelimit_storage_uri({}) == "memory://"
    assert cfg.resolve_ratelimit_storage_uri({"RATELIMIT_STORAGE_URI": "  "}) == "memory://"
    assert (
        cfg.resolve_ratelimit_storage_uri({"RATELIMIT_STORAGE_URI": " redis://h:6379/0 "})
        == "redis://h:6379/0"
    )
    assert cfg.resolve_ratelimit_storage_uri({"RATELIMIT_STORAGE_URI": "rediss://h/1"}) == "rediss://h/1"
    with pytest.raises(RuntimeError):
        cfg.resolve_ratelimit_storage_uri({"RATELIMIT_STORAGE_URI": "ftp://nope"})


def test_worker_detection_and_startup_warning():
    import config as cfg

    assert cfg.detect_worker_count({}) == 1
    assert cfg.detect_worker_count({"WEB_CONCURRENCY": "3"}) == 3
    assert cfg.detect_worker_count({"WEB_CONCURRENCY": "abc"}) == 1
    assert cfg.detect_worker_count({"GUNICORN_CMD_ARGS": "--workers 4 --threads 2"}) == 4
    assert cfg.detect_worker_count({"GUNICORN_CMD_ARGS": "--workers=2"}) == 2
    assert cfg.detect_worker_count({"GUNICORN_CMD_ARGS": "-w 5"}) == 5

    assert cfg.ratelimit_startup_warning("memory://", 1) is None
    assert cfg.ratelimit_startup_warning("redis://h:6379/0", 4) is None
    warning = cfg.ratelimit_startup_warning("memory://", 2)
    assert warning and "RATELIMIT_STORAGE_URI" in warning


def test_ratelimit_warning_logged_at_startup_with_multiple_workers(tmp_path):
    """A fresh interpreter importing app with WEB_CONCURRENCY=2 logs the warning."""
    env = dict(os.environ, WEB_CONCURRENCY="2", CBDS_DB_PATH=str(tmp_path / "w.db"))
    env.pop("RATELIMIT_STORAGE_URI", None)
    env.pop("DATABASE_URL", None)
    proc = subprocess.run(
        [sys.executable, "-c", "import app"],
        cwd=str(ROOT_DIR),
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert proc.returncode == 0, proc.stderr[-500:]
    assert "Rate limiter uses memory:// storage with 2 workers" in proc.stderr

    env["WEB_CONCURRENCY"] = "1"
    proc = subprocess.run(
        [sys.executable, "-c", "import app"],
        cwd=str(ROOT_DIR), env=env, capture_output=True, text=True, timeout=60,
    )
    assert proc.returncode == 0
    assert "Rate limiter uses memory://" not in proc.stderr


# ---------------------------------------------------------------------------
# Task 7: Mosaic rejects submissions with zero assigned tiles
# ---------------------------------------------------------------------------
def _mosaic_rounds(assign):
    return [
        {
            "id": p["id"],
            "tiles": [
                {"color": t["color"], "assigned_group": assign(p, i, t)}
                for i, t in enumerate(p["tiles"])
            ],
        }
        for p in app_module.MOSAIC_PLATES
    ]


def test_mosaic_rejects_zero_assigned_tiles_and_saves_nothing(client):
    csrf = _extract_csrf(client.get("/mosaic").data)
    app_module._invalidate_global_stats_cache()
    before = app_module._get_global_stats()["total"]
    res = client.post(
        "/submit-mosaic",
        data={
            "csrf_token": csrf,
            "mosaicAnswersJson": json.dumps(_mosaic_rounds(lambda p, i, t: -1)),
        },
        follow_redirects=False,
    )
    assert res.status_code == 400
    with app_module.get_db() as conn:
        assert conn.execute("SELECT COUNT(*) AS c FROM test_results").fetchone()["c"] == 0
    app_module._invalidate_global_stats_cache()
    assert app_module._get_global_stats()["total"] == before
    with client.session_transaction() as sess:
        assert not sess.get("guest_test_ids") and "last_report" not in sess


def test_mosaic_partial_assignment_remains_valid(client):
    csrf = _extract_csrf(client.get("/mosaic").data)
    # Only the very first tile of the first round is assigned; everything else is skipped.
    res = client.post(
        "/submit-mosaic",
        data={
            "csrf_token": csrf,
            "mosaicAnswersJson": json.dumps(
                _mosaic_rounds(
                    lambda p, i, t: t["true_group"]
                    if (p is app_module.MOSAIC_PLATES[0] and i == 0)
                    else -1
                )
            ),
        },
        follow_redirects=False,
    )
    assert res.status_code == 302
    with app_module.get_db() as conn:
        assert conn.execute("SELECT COUNT(*) AS c FROM test_results").fetchone()["c"] == 1


# ---------------------------------------------------------------------------
# Task 4: guests with session data see Reports / Unified Report links
# ---------------------------------------------------------------------------
def _guest_submit_d15(client):
    csrf = _extract_csrf(client.get("/d15").data)
    return client.post(
        "/submit-d15",
        data={"csrf_token": csrf, "disc_order": json.dumps(list(range(16)))},
        follow_redirects=True,
    )


def test_guest_without_data_has_no_report_links_in_navbar(client):
    html = client.get("/").data.decode()
    nav = html[html.index("<nav") : html.index("</nav>")]
    assert 'href="/reports"' not in nav and 'href="/unified-report"' not in nav


def test_guest_with_data_sees_report_links_everywhere(client):
    res = _guest_submit_d15(client)
    assert res.status_code == 200
    result_html = res.data.decode()
    # /result: navbar + buttons
    nav = result_html[result_html.index("<nav") : result_html.index("</nav>")]
    assert 'href="/reports"' in nav and 'href="/unified-report"' in nav
    assert 'data-href="/reports"' in result_html
    assert 'data-href="/unified-report"' in result_html

    # /reports: navbar link, session rows listed, no empty state
    rep = client.get("/reports")
    html = rep.data.decode()
    assert rep.status_code == 200
    assert "No reports yet" not in html
    assert 'class="empty-state"' not in html
    assert "/report/" in html
    nav = html[html.index("<nav") : html.index("</nav>")]
    assert 'href="/reports"' in nav and 'href="/unified-report"' in nav
    assert "Manage" not in html  # guests cannot delete rows

    # other pages carry the navbar links too
    about = client.get("/about").data.decode()
    assert 'href="/unified-report"' in about[about.index("<nav") : about.index("</nav>")]


def test_guest_reports_only_lists_own_session_rows(client):
    _guest_submit_d15(client)
    other = app_module.app.test_client()
    html = other.get("/reports").data.decode()
    assert "No reports yet" in html  # a different guest has no data
    nav = html[html.index("<nav") : html.index("</nav>")]
    assert 'href="/reports"' not in nav


def test_about_page_has_text_only_methodology_without_accuracy_claims(client):
    html = client.get("/about").data.decode()
    assert 'id="methodology"' in html and "Scoring Methodology" in html
    start = html.index('id="methodology"')
    sect = html[start : html.index('<div class="glass-panel global-stats-card">', start)]
    assert "not diagnosis" in sect and "not calibrated" in sect
    assert "%" not in sect and "<img" not in sect and "<script" not in sect


def test_static_css_and_js_are_gzipped_and_roundtrip(client):
    import gzip

    for rel, ctype in (("css/style.css", "text/css"), ("js/script.js", "javascript")):
        raw = (ROOT_DIR / "static" / rel).read_bytes()
        res = client.get(f"/static/{rel}?v=1", headers={"Accept-Encoding": "gzip"})
        assert res.status_code == 200 and ctype in res.headers["Content-Type"]
        assert res.headers.get("Content-Encoding") == "gzip"
        assert len(res.data) < len(raw) * 0.5
        assert gzip.decompress(res.data) == raw
        assert "immutable" in res.headers["Cache-Control"]
        plain = client.get(f"/static/{rel}?v=1")
        assert plain.headers.get("Content-Encoding") is None and plain.data == raw
    png = client.get("/static/images/plate1.png?v=1", headers={"Accept-Encoding": "gzip"})
    assert png.headers.get("Content-Encoding") is None  # already compressed, left alone


# ---------------------------------------------------------------------------
# CSP: style-src without 'unsafe-inline' (no inline styles anywhere)
# ---------------------------------------------------------------------------
def test_templates_and_js_contain_no_inline_styles():
    for tpl in sorted((ROOT_DIR / "templates").glob("*.html")):
        text = tpl.read_text(encoding="utf-8")
        assert not re.search(r"<style[\s>]", text, re.I), f"<style> block in {tpl.name}"
        assert not re.search(r"""\sstyle\s*=""", text, re.I), f"style= attribute in {tpl.name}"
    for js in sorted((ROOT_DIR / "static" / "js").glob("*.js")):
        text = js.read_text(encoding="utf-8")
        assert not re.search(r"setAttribute\(\s*['\"]style['\"]", text), js.name
        assert not re.search(r"""<[a-z][^>]*\sstyle\s*=""", text, re.I), js.name


def test_csp_style_src_has_no_unsafe_inline_and_other_directives_unchanged(client):
    for path in ("/", "/about", "/test", "/d15", "/mosaic", "/simulation", "/login", "/signup", "/nope"):
        csp = client.get(path).headers["Content-Security-Policy"]
        directives = {d.strip().split(" ")[0]: d.strip() for d in csp.split(";") if d.strip()}
        assert directives["style-src"] == "style-src 'self'"
        assert "unsafe-inline" not in csp and "unsafe-eval" not in csp
        assert directives["script-src"] == "script-src 'self'"
        assert directives["default-src"] == "default-src 'self'"
        assert directives["img-src"] == "img-src 'self' data: blob:"
        assert directives["frame-ancestors"] == "frame-ancestors 'none'"
        assert directives["object-src"] == "object-src 'none'"


def test_d15_swatch_classes_cover_every_cap_colour():
    css = (ROOT_DIR / "static" / "css" / "style.css").read_text(encoding="utf-8")
    for cap in app_module.D15_CAPS:
        assert f".sw-{cap['hex'].lstrip('#').lower()} " in css
    assert ".c-err " in css and ".c-inherit " in css


def test_audit_remediation_eight_findings(client):
    # 1 & 2. Single-plate rejection, session binding, and zero answer-key leak in /test
    test_page = client.get("/test")
    assert test_page.status_code == 200
    csrf = _extract_csrf(test_page.data)
    raw_json_match = re.search(
        rb'<script[^>]*id="plate-data"[^>]*>(.*?)</script>',
        test_page.data,
        re.S,
    )
    assert raw_json_match
    client_plates = json.loads(raw_json_match.group(1).decode("utf-8"))
    assert len(client_plates) == 10
    for item in client_plates:
        assert set(item.keys()) == {"id", "image"}
    for pl in app_module.ISHIHARA_PLATES:
        assert "description" not in pl

    app_module._invalidate_global_stats_cache()
    before_total = app_module._get_global_stats()["total"]

    # Single-plate POST rejected with 400 and does not pollute DB or global stats
    one_plate = client.post(
        "/ishihara-submit",
        data={"csrf_token": csrf, "answersJson": json.dumps([{"plateId": 1, "userAnswer": "12"}])},
    )
    assert one_plate.status_code == 400
    assert "Inconclusive" in app_module.build_ishihara_diagnosis(1, 0, 0, 1, [{"type": "control", "result": "normal"}])
    app_module._invalidate_global_stats_cache()
    assert app_module._get_global_stats()["total"] == before_total

    # 3 & 4. D-15 greedy dichromat classification and disjoint crossings (no Protan->Tritan bleed)
    protan_order = [0, 13, 14, 1, 12, 2, 11, 3, 10, 4, 9, 5, 8, 7, 6, 15]
    deutan_order = [0, 14, 1, 13, 2, 12, 3, 11, 4, 10, 5, 9, 6, 8, 7, 15]
    tritan_order = [0, 1, 2, 3, 4, 5, 6, 14, 13, 7, 8, 12, 11, 9, 10, 15]
    assert app_module.score_d15(protan_order)["confusion_axis"] == "Protan"
    assert app_module.score_d15(deutan_order)["confusion_axis"] == "Deutan"
    assert app_module.score_d15(tritan_order)["confusion_axis"] == "Tritan"
    assert app_module._count_crossings([2, 14])["Protan"] == 0  # no +/-1 overlap

    # Random D-15 submission flagged Inconclusive and excluded from global stats distribution
    import random as _rnd

    mid = list(range(1, 15))
    _rnd.Random(7).shuffle(mid)
    d_csrf = _extract_csrf(client.get("/d15").data)
    d_res = client.post(
        "/submit-d15",
        data={"csrf_token": d_csrf, "disc_order": json.dumps([0] + mid + [15])},
        follow_redirects=True,
    )
    assert d_res.status_code == 200
    assert b"Inconclusive" in d_res.data
    app_module._invalidate_global_stats_cache()
    g_stats = app_module._get_global_stats()
    assert g_stats["total"] == before_total
    assert g_stats["inconclusive_count"] >= 1
    assert all("Inconclusive" not in lbl for lbl in g_stats["labels"])

    # 5. Mosaic RG/BY Machado simulation causes real dichromat confusion while Normal passes 36/36
    def _lin_to_luv(r, g, b):
        x = 0.4124564 * r + 0.3575761 * g + 0.1804375 * b
        y = 0.2126729 * r + 0.7151522 * g + 0.0721750 * b
        z = 0.0193339 * r + 0.1191920 * g + 0.9503041 * b
        den = x + 15.0 * y + 3.0 * z
        up, vp = (4.0 * x / den, 9.0 * y / den) if den > 1e-12 else (0.0, 0.0)
        dn = 0.95047 + 15.0 + 3.0 * 1.08883
        un, vn = 4.0 * 0.95047 / dn, 9.0 / dn
        l_star = 116.0 * (y ** (1.0 / 3.0)) - 16.0 if y > (6.0 / 29.0) ** 3 else ((29.0 / 3.0) ** 3) * y
        return l_star, 13.0 * l_star * (up - un), 13.0 * l_star * (vp - vn)

    def _hex_to_lin(hx):
        hx = hx.lstrip("#")
        return [
            (c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4)
            for c in (int(hx[i : i + 2], 16) / 255.0 for i in (0, 2, 4))
        ]

    matrices = {
        "normal": (1, 0, 0, 0, 1, 0, 0, 0, 1),
        "protan": (0.152286, 1.052583, -0.204868, 0.114503, 0.786281, 0.099216, -0.003882, -0.048116, 1.051998),
        "deutan": (0.367322, 0.860646, -0.227968, 0.280085, 0.672501, 0.047413, -0.011820, 0.042940, 0.968881),
        "tritan": (1.255528, -0.076749, -0.178779, -0.078411, 0.930809, 0.147602, 0.004733, 0.691367, 0.303900),
    }

    def _sim_mosaic_plate(plate, m):
        cents = []
        for gi in range(4):
            pts = []
            for t in plate["tiles"]:
                if t["true_group"] == gi:
                    lr, lg, lb = _hex_to_lin(t["color"])
                    pts.append(
                        _lin_to_luv(
                            max(0.0, min(1.0, m[0] * lr + m[1] * lg + m[2] * lb)),
                            max(0.0, min(1.0, m[3] * lr + m[4] * lg + m[5] * lb)),
                            max(0.0, min(1.0, m[6] * lr + m[7] * lg + m[8] * lb)),
                        )
                    )
            cents.append([sum(p[k] for p in pts) / len(pts) for k in range(3)])
        recs = []
        for t in plate["tiles"]:
            lr, lg, lb = _hex_to_lin(t["color"])
            luv = _lin_to_luv(
                max(0.0, min(1.0, m[0] * lr + m[1] * lg + m[2] * lb)),
                max(0.0, min(1.0, m[3] * lr + m[4] * lg + m[5] * lb)),
                max(0.0, min(1.0, m[6] * lr + m[7] * lg + m[8] * lb)),
            )
            pred = min(range(4), key=lambda k: sum((luv[c] - cents[k][c]) ** 2 for c in range(3)))
            recs.append({"color": t["color"], "assigned_group": pred})
        return app_module._score_mosaic_plate(plate, recs)

    rg_plate = next(p for p in app_module.MOSAIC_PLATES if p["type"] == "rg")
    by_plate = next(p for p in app_module.MOSAIC_PLATES if p["type"] == "by")
    assert _sim_mosaic_plate(rg_plate, matrices["normal"])["correct"] == 36
    assert _sim_mosaic_plate(by_plate, matrices["normal"])["correct"] == 36
    assert _sim_mosaic_plate(rg_plate, matrices["protan"])["rg_errors"] >= 6
    assert _sim_mosaic_plate(rg_plate, matrices["deutan"])["rg_errors"] >= 6
    assert _sim_mosaic_plate(by_plate, matrices["tritan"])["tritan_errors"] >= 4

    # 6 & 7. No invented Ishihara mild/moderate/strong severity or simulator fake percentages
    ish_diag = app_module.build_ishihara_diagnosis(4, 2, 0, 10, [{"type": "control", "result": "normal"}])
    assert all(word not in ish_diag for word in ("Mild", "Moderate", "Strong"))
    prof = app_module.build_unified_profile(
        [{"id": 1, "test_type": "ishihara", "score": 4, "total_questions": 10, "diagnosis": ish_diag, "timestamp": "2026-12-15 10:00:00", "report_data": "{}"}]
    )
    assert all(pct not in prof["simulator_preset"]["label"] for pct in ("35%", "45%", "65%", "70%"))
    assert "Illustrative" in prof["simulator_preset"]["label"]


def test_mosaic_control_only_and_replay_bypass_prevented(client):
    # 1. Posting Mosaic without visiting /mosaic first is rejected (missing session set)
    login_csrf = _extract_csrf(client.get("/login").data)
    no_visit = client.post(
        "/submit-mosaic",
        data={
            "csrf_token": login_csrf,
            "mosaicAnswersJson": json.dumps(_mosaic_rounds(lambda p, i, t: t["true_group"])),
        },
    )
    assert no_visit.status_code == 400

    # 2. Control-plate-only payload (1 round instead of 3) is rejected with 400
    m_csrf = _extract_csrf(client.get("/mosaic").data)
    ctrl_only = [
        {
            "id": app_module.MOSAIC_PLATES[0]["id"],
            "tiles": [{"color": t["color"], "assigned_group": t["true_group"]} for t in app_module.MOSAIC_PLATES[0]["tiles"]],
        }
    ]
    assert client.post(
        "/submit-mosaic",
        data={"csrf_token": m_csrf, "mosaicAnswersJson": json.dumps(ctrl_only)},
    ).status_code == 400

    # 3. Full control (36/36) + 0 assigned tiles on RG & BY must NEVER return "Normal Color Vision"
    app_module._invalidate_global_stats_cache()
    before_valid = app_module._get_global_stats()["total"]
    m_csrf2 = _extract_csrf(client.get("/mosaic").data)
    bypass_payload = _mosaic_rounds(
        lambda p, i, t: t["true_group"] if p["type"] == "control" else -1
    )
    res = client.post(
        "/submit-mosaic",
        data={"csrf_token": m_csrf2, "mosaicAnswersJson": json.dumps(bypass_payload)},
        follow_redirects=True,
    )
    assert res.status_code == 200
    assert b"Test Inconclusive" in res.data
    assert b"Normal Color Vision" not in res.data
    app_module._invalidate_global_stats_cache()
    assert app_module._get_global_stats()["total"] == before_valid

    # 4. Replaying the same Mosaic session nonce a second time returns 400
    replay = client.post(
        "/submit-mosaic",
        data={"csrf_token": m_csrf2, "mosaicAnswersJson": json.dumps(_mosaic_rounds(lambda p, i, t: t["true_group"]))},
    )
    assert replay.status_code == 400


def test_d15_session_nonce_replay_and_home_validation_claims(client):
    home = client.get("/")
    assert home.status_code == 200
    assert b"Validated Tests" not in home.data
    assert b"3 Color Vision Screenings" in home.data

    # Posting D-15 without visiting /d15 fails 400
    login_csrf = _extract_csrf(client.get("/login").data)
    assert client.post(
        "/submit-d15",
        data={"csrf_token": login_csrf, "disc_order": json.dumps(list(range(16)))},
    ).status_code == 400

    # First submission after GET /d15 succeeds; replay without reloading /d15 fails 400
    d_csrf = _extract_csrf(client.get("/d15").data)
    ok_res = client.post(
        "/submit-d15",
        data={"csrf_token": d_csrf, "disc_order": json.dumps(list(range(16)))},
        follow_redirects=False,
    )
    assert ok_res.status_code == 302
    replay_res = client.post(
        "/submit-d15",
        data={"csrf_token": d_csrf, "disc_order": json.dumps(list(range(16)))},
    )
    assert replay_res.status_code == 400


def test_mosaic_low_accuracy_25_percent_is_inconclusive():
    diag = app_module.diagnose_mosaic(
        {
            "control_accuracy": 1.0,
            "rg_assigned": 36,
            "rg_total": 36,
            "by_assigned": 36,
            "by_total": 36,
            "total_rg_errors": 0,
            "total_tritan_errors": 0,
            "total_tiles": 108,
            "total_correct": 27,  # 25% accuracy
        }
    )
    assert "Inconclusive" in diag and "Normal" not in diag


def test_sensitive_caching_headers_on_unified_and_auth_dashboard(client):
    ur = client.get("/unified-report")
    assert "no-store" in ur.headers.get("Cache-Control", "")
    assert ur.headers.get("Pragma") == "no-cache"

    _register_and_login(client, "cache_u", "cacheu@example.com", "MySecurePass10!")
    dash = client.get("/dashboard")
    assert "no-store" in dash.headers.get("Cache-Control", "")
    assert dash.headers.get("Pragma") == "no-cache"


def test_otp_delivery_failure_does_not_burn_cooldown(client, monkeypatch):
    csrf = _extract_csrf(client.get("/signup").data)
    monkeypatch.setattr(
        app_module, "_send_otp_email", lambda email, code: (False, "SMTP down")
    )
    r1 = client.post(
        "/send-otp",
        json={"email": "retry@example.com"},
        headers={"X-CSRFToken": csrf},
    )
    assert r1.status_code == 500
    monkeypatch.setattr(app_module, "_send_otp_email", lambda email, code: (True, ""))
    r2 = client.post(
        "/send-otp",
        json={"email": "retry@example.com"},
        headers={"X-CSRFToken": csrf},
    )
    assert r2.status_code == 200


def test_unrelated_login_does_not_reset_ip_lockout(client):
    _register_and_login(client, "victim_u", "victim@example.com", "MySecurePass10!")
    client.post("/logout", data={"csrf_token": _extract_csrf(client.get("/dashboard").data)})
    _register_and_login(client, "attacker_u", "attacker@example.com", "MySecurePass10!")
    client.post("/logout", data={"csrf_token": _extract_csrf(client.get("/dashboard").data)})

    # 3 failed attempts for victim from this IP
    for _ in range(3):
        csrf = _extract_csrf(client.get("/login").data)
        client.post(
            "/login",
            data={"csrf_token": csrf, "login_identity": "victim_u", "password": "WrongPassword99!"},
        )
    # Successful login to unrelated attacker account must NOT delete IP login_attempts row
    csrf_att = _extract_csrf(client.get("/login").data)
    ok = client.post(
        "/login",
        data={"csrf_token": csrf_att, "login_identity": "attacker_u", "password": "MySecurePass10!"},
        follow_redirects=False,
    )
    assert ok.status_code == 302
    with app_module.get_db() as conn:
        row = conn.execute("SELECT failed_count FROM login_attempts").fetchone()
        assert row is not None and row["failed_count"] == 3


def test_sitemap_and_robots_reject_untrusted_host_injection(client):
    evil = {"Host": "evil.attacker.example<evil>"}
    rob = client.get("/robots.txt", headers=evil)
    smap = client.get("/sitemap.xml", headers=evil)
    assert b"evil.attacker.example" not in rob.data
    assert b"evil.attacker.example" not in smap.data
    assert b"<evil>" not in smap.data
    spoof = {"Host": "evil.attacker.example"}
    assert b"evil.attacker.example" not in client.get("/robots.txt", headers=spoof).data
    assert b"evil.attacker.example" not in client.get("/sitemap.xml", headers=spoof).data


def test_d15_pdf_includes_indices_and_wraps_long_user_info():
    from pdf_reports import build_pdf_buffer
    buf = build_pdf_buffer(
        {
            "test_name": "Farnsworth D-15 Screening",
            "kind": "d15",
            "diagnosis": "Deutan Screening Signal",
            "summary": {
                "total_error_score": 18,
                "crossings": 4,
                "confusion_axis": "Deutan",
                "c_index": 2.45,
                "s_index": 3.12,
                "confusion_angle": -8.4,
                "axis_crossings": {"Deutan": 4},
                "sequence": [],
            },
        },
        user_info={
            "name": "A" * 60 + " " + "B" * 60,
            "username": "long_user_" + "x" * 20,
            "email": "very.long.email.address." + "z" * 40 + "@example.com",
            "age": 30,
            "gender": "Other",
        },
    )
    data = buf.getvalue()
    assert data.startswith(b"%PDF-") and len(data) > 1000
