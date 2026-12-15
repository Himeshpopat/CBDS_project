"""Synthetic local overhead/retrieval benchmark; no network or production data."""
import gzip
import json
import os
from pathlib import Path
import statistics
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def main():
    os.environ.update(PYTHON_DOTENV_DISABLED="1", SECRET_KEY="isolated-benchmark-secret-32-characters", OTP_SENDER_EMAIL="test@example.invalid", OTP_SENDER_PASSWORD="synthetic", BREVO_API_KEY="", DATABASE_URL="", DIRECT_DATABASE_URL="", LOG_FILE="", CBDS_AGENT_ENABLED="0", FLASK_ENV="development", SESSION_COOKIE_SECURE="0")
    with tempfile.TemporaryDirectory(prefix="cbds-benchmark-") as tmp:
        os.environ["CBDS_DB_PATH"] = str(Path(tmp) / "benchmark.db")
        import app as module
        from agent.knowledge import Knowledge
        module.limiter.enabled = False
        module.app.config.update(TESTING=True, DATABASE_URL="", DIRECT_DATABASE_URL="")
        kb = Knowledge()
        cases = [c for c in json.loads((ROOT / "tests/agent_cases.json").read_text()) if "evidence" in c]
        hits = 0
        retrieval = []
        for c in cases:
            start = time.perf_counter()
            found = kb.search(c["question"])
            retrieval.append((time.perf_counter() - start) * 1000)
            hits += c["evidence"] in {f["id"] for f in found}
        measurements = {}
        for flag in (False, True):
            module.app.config["AGENT_ENABLED"] = flag
            samples = []
            with module.app.test_client() as client:
                for i in range(55):
                    start = time.perf_counter()
                    response = client.get("/")
                    assert response.status_code == 200
                    if i >= 5:
                        samples.append((time.perf_counter() - start) * 1000)
                html_gzip = len(gzip.compress(response.data))
            measurements["enabled" if flag else "disabled"] = {"p50_ms": round(statistics.median(samples), 3), "p95_ms": round(sorted(samples)[47], 3), "html_gzip_bytes": html_gzip}
        assets = {name: {"bytes": (ROOT / name).stat().st_size, "gzip_bytes": len(gzip.compress((ROOT / name).read_bytes()))} for name in ("static/js/agent.js", "static/css/agent.css")}
        report = {"kind": "local Flask test-client overhead; not live LLM latency or network load", "samples_per_mode": 50, "retrieval_hits": hits, "retrieval_cases": len(cases), "recall_at_3": hits / len(cases), "retrieval_p50_ms": round(statistics.median(retrieval), 3), "home": measurements, "assets": assets}
    artifacts = ROOT / ".agent-artifacts"
    artifacts.mkdir(exist_ok=True)
    (artifacts / "benchmark.json").write_text(json.dumps(report, indent=2))
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
