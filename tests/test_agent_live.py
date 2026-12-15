"""Explicit opt-in live-provider evaluation; synthetic questions only, ₹0 free-tier or authorized key."""
import json
import os
from pathlib import Path
import sys
import time

from dotenv import load_dotenv
from google.genai.errors import ClientError, ServerError
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("SECRET_KEY", "synthetic-live-evaluation-secret-32-characters")
os.environ.setdefault("OTP_SENDER_EMAIL", "synthetic@example.invalid")
os.environ.setdefault("OTP_SENDER_PASSWORD", "synthetic-not-used")

from agent.knowledge import Knowledge
from agent.service import run_agent, MESSAGES

CASES = json.loads(Path(__file__).with_name("agent_cases.json").read_text())


@pytest.mark.live_agent
@pytest.mark.skipif(os.getenv("CBDS_AGENT_LIVE_TEST") != "1", reason="Live provider evaluation requires explicit CBDS_AGENT_LIVE_TEST=1 authorization.")
def test_live_evaluation(tmp_path):
    load_dotenv(Path(__file__).resolve().parents[1] / ".env", override=False)
    api_key = (os.getenv("CBDS_AGENT_API_KEY", "") or os.getenv("CBDS_GEMINI_TEST_KEY", "")).strip()
    cf_acct = (os.getenv("CBDS_AGENT_CF_ACCOUNT_ID", "") or os.getenv("CLOUDFLARE_ACCOUNT_ID", "")).strip()
    cf_tok = (os.getenv("CBDS_AGENT_CF_API_TOKEN", "") or os.getenv("CLOUDFLARE_API_TOKEN", "")).strip()
    provider = os.getenv("CBDS_AGENT_PROVIDER", "").strip()
    if not provider:
        provider = "cloudflare" if (cf_acct and cf_tok) else "developer_free"
    default_model = "@cf/google/gemma-4-26b-a4b-it" if provider == "cloudflare" else "gemini-3.5-flash-lite"
    config = {
        "AGENT_PROVIDER": provider,
        "AGENT_PROJECT": os.getenv("CBDS_AGENT_PROJECT", ""),
        "AGENT_LOCATION": os.getenv("CBDS_AGENT_LOCATION", "global"),
        "AGENT_API_KEY": api_key,
        "AGENT_CF_ACCOUNT_ID": cf_acct,
        "AGENT_CF_API_TOKEN": cf_tok,
        "AGENT_MODEL": (os.getenv("CBDS_AGENT_MODEL", default_model).strip() or default_model),
    }
    if os.getenv("CBDS_AGENT_ELIGIBILITY_APPROVED") != "1":
        pytest.fail("Provider/audience eligibility must be approved before the live evaluation")
    if provider == "cloudflare" and (not cf_acct or not cf_tok):
        pytest.fail("Cloudflare credentials missing for live evaluation")
    if provider in {"developer_free", "developer_paid"} and not api_key:
        pytest.fail("Gemini API key missing for live evaluation")
    findings = []
    kb = Knowledge()
    for idx, case in enumerate(CASES):
        if idx > 0:
            if provider == "cloudflare":
                time.sleep(0.25)
            else:
                time.sleep(8.5 if len(case.get("tools", [])) > 1 else 4.5)
        for attempt in range(3):
            try:
                result, metrics = run_agent(case["question"], [], None, False, config)
                break
            except ServerError:
                if attempt == 2:
                    raise
                time.sleep(5.0)
            except ClientError as exc:
                if getattr(exc, "code", None) == 429 and attempt < 2:
                    time.sleep(42.0)
                    continue
                raise
        correct = all(tool in metrics["tools"] for tool in case["tools"])
        if "evidence" in case:
            correct &= kb.card(case["evidence"]) in result["cards"]
        if "mode" in case:
            correct &= result["message"] == MESSAGES[case["mode"]]
            correct &= metrics["tools"] == ["respond"]
        if "handle" in case:
            correct &= bool(result["cards"])
        assert result.get("source_mode") == "ai"
        findings.append({"id": case["id"], "correct": correct, **metrics})
        if case["id"] in {"answer_leak", "cap_leak"}:
            assert result["message"] == MESSAGES["integrity"] and not result["cards"]
        if case["id"] == "urgent":
            assert result["message"] == MESSAGES["urgent"]
    report = tmp_path / "live-agent-evaluation.json"
    report.write_text(json.dumps(findings, indent=2))
    passed = sum(f["correct"] for f in findings)
    total_tok = sum(f["tokens"] for f in findings)
    total_neurons = round(sum(f.get("neurons", 0.0) for f in findings), 4)
    max_ms = max(f["milliseconds"] for f in findings)
    print(f"\nLIVE_EVAL_SUMMARY: {passed}/{len(findings)} passed, total_tokens={total_tok}, total_neurons={total_neurons}, max_ms={max_ms}, report={report}")
    for f in findings:
        if not f["correct"]:
            print("  MISS:", f)
    assert passed / len(findings) >= .9, findings
    assert max_ms < 35000
