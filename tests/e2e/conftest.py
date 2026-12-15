"""One shared browser/server session prevents nested Playwright event loops."""
import threading
import pytest


@pytest.fixture(scope="session")
def base_url(tmp_path_factory):
    import app as app_module
    from werkzeug.serving import make_server
    old = {k: app_module.app.config.get(k) for k in ("DATABASE_URL", "DIRECT_DATABASE_URL", "TESTING", "DB_PATH", "RATELIMIT_ENABLED")}
    old_limiter = app_module.limiter.enabled
    app_module.app.config.update(DATABASE_URL="", DIRECT_DATABASE_URL="", TESTING=False, DB_PATH=str(tmp_path_factory.mktemp("e2e") / "e2e.db"), RATELIMIT_ENABLED=False)
    app_module.limiter.enabled = False
    app_module.init_db()
    server = make_server("127.0.0.1", 0, app_module.app, threaded=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()
    thread.join(timeout=5)
    app_module.app.config.update(old)
    app_module.limiter.enabled = old_limiter


@pytest.fixture(scope="session")
def browser():
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        b = p.chromium.launch()
        yield b
        b.close()
