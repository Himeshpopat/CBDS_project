"""Run offline agent/regression checks with isolated synthetic configuration.

Usage: py scripts/verify_agent.py [unit|browser|all]
Never loads .env, contacts a model, sends mail or touches application data.
"""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]


def main():
    mode = sys.argv[1] if len(sys.argv) > 1 else "all"
    if mode not in {"unit", "browser", "all"}:
        raise SystemExit("Use unit, browser or all")
    env = os.environ.copy()
    for key in list(env):
        if key.startswith(("CBDS_AGENT_", "CBDS_GEMINI_", "CLOUDFLARE_", "TEST_DATABASE", "TEST_DIRECT", "GOOGLE_", "GEMINI_")) or key in {"RENDER", "CBDS_TEST_BACKEND", "GUNICORN_CMD_ARGS", "LOG_FILE"}:
            env.pop(key)
    env.update(PYTHON_DOTENV_DISABLED="1", SECRET_KEY="isolated-agent-tests-secret-key-32-characters", OTP_SENDER_EMAIL="tests@example.invalid", OTP_SENDER_PASSWORD="test-only", BREVO_API_KEY="", DATABASE_URL="", DIRECT_DATABASE_URL="", FLASK_ENV="development", SESSION_COOKIE_SECURE="0", WEB_CONCURRENCY="1")
    artifacts = ROOT / ".agent-artifacts"
    artifacts.mkdir(exist_ok=True)
    results = []
    with tempfile.TemporaryDirectory(prefix="cbds-agent-") as tmp:
        env["CBDS_DB_PATH"] = str(Path(tmp) / "startup.db")
        commands = []
        if mode in {"unit", "all"}:
            commands.append(("unit", [sys.executable, "-m", "pytest", "-q", "-ra", "--junitxml=" + str(artifacts / "unit.xml")]))
        if mode in {"browser", "all"}:
            commands.append(("browser", [sys.executable, "-m", "pytest", "-m", "e2e", "tests/e2e", "-q", "-ra", "--junitxml=" + str(artifacts / "browser.xml")]))
        for name, command in commands:
            command.extend(sys.argv[2:])
            start = time.monotonic()
            result = subprocess.run(command, cwd=ROOT, env=env, check=False)
            results.append({"suite": name, "exit_code": result.returncode, "seconds": round(time.monotonic() - start, 2)})
    (artifacts / (mode + "-run.json")).write_text(json.dumps(results, indent=2))
    return int(any(r["exit_code"] != 0 for r in results))


if __name__ == "__main__":
    raise SystemExit(main())
