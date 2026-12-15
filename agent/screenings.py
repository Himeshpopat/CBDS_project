"""Owned, bounded reads. Personal findings never leave this server for the LLM."""
import json
from datetime import datetime

from db import get_db, is_postgres
from scoring import _classify_modality_finding, build_unified_profile

LABELS = {"ishihara": "Ishihara", "d15": "D-15", "mosaic": "Mosaic"}
AXES = {
    "Normal": "No clear difficulty was flagged by this screening. This does not rule out a condition.",
    "Protan": "The screening flagged a protan-related color discrimination pattern.",
    "Deutan": "The screening flagged a deutan-related color discrimination pattern.",
    "Tritan": "The screening flagged a tritan-related color discrimination pattern.",
    "Red-Green": "The screening flagged red-green discrimination difficulty without establishing a specific type.",
    "Inconclusive": "This result is inconclusive and cannot establish a color vision pattern.",
    "General": "The screening flagged general color discrimination difficulty.",
    "Unclear": "The recorded finding does not establish a clear color vision pattern.",
}


def _payload(row):
    raw = row.get("report_data")
    if not isinstance(raw, str) or len(raw) > 200000:
        return {}
    try:
        data = json.loads(raw)
        return data if isinstance(data, dict) else {}
    except (ValueError, TypeError):
        return {}


def _date(row):
    stamp = str(row.get("timestamp", ""))[:10]
    try:
        datetime.strptime(stamp, "%Y-%m-%d")
        return stamp
    except ValueError:
        return "date unavailable"


def _readiness(data):
    value = data.get("display_readiness", {})
    value = value if isinstance(value, dict) else {}
    status = value.get("status")
    if status not in {"Unverified", "Optimal (User-Verified)", "Suboptimal (Conditions Flagged)"}:
        status = "Unverified"
    return "Display readiness: " + status + ". This is a self-check, not measured calibration."


def _line(row):
    data = _payload(row)
    # The existing deterministic classifier remains the sole interpretation authority.
    result = _classify_modality_finding(row["test_type"], str(row.get("diagnosis", "")), data)
    explanation = AXES.get(result["axis"], AXES["Unclear"])
    if result["axis"] == "Normal" and result["tier"] == "borderline":
        explanation = "The screening described a near-normal or borderline pattern. This is not a definitive normal finding."
    return f"{LABELS[row['test_type']]} ({_date(row)}): {explanation} " + _readiness(data)


def read_screenings(user_id, scope):
    if user_id is None:
        return {"title": "Sign in for personal summaries", "text": "Guests can ask general questions. Sign in to read your saved screening history.", "sources": [{"title": "Sign in", "url": "/login"}], "kind": "personal"}
    with get_db() as conn:
        if is_postgres():
            conn.execute("SET TRANSACTION READ ONLY")
            conn.execute("SET LOCAL statement_timeout = '3000ms'")
            conn.execute("SET LOCAL lock_timeout = '1000ms'")
        if scope == "history":
            rows = conn.execute(
                "SELECT test_type, diagnosis, timestamp, report_data FROM test_results "
                "WHERE user_id = %s ORDER BY id DESC LIMIT 10", (user_id,)
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT test_type, diagnosis, timestamp, report_data FROM test_results "
                "WHERE user_id = %s AND id IN (SELECT MAX(id) FROM test_results "
                "WHERE user_id = %s GROUP BY test_type) ORDER BY id DESC LIMIT 3", (user_id, user_id)
            ).fetchall()
    rows = [dict(r) for r in rows if r["test_type"] in LABELS]
    if not rows:
        text = "No saved screening results are available for your account."
    elif scope == "readiness":
        text = "\n".join(f"{LABELS[r['test_type']]} ({_date(r)}): {_readiness(_payload(r))}" for r in rows)
    else:
        text = "\n\n".join(_line(r) for r in rows)
        if scope == "unified":
            safe_rows = [{**r, "report_data": json.dumps(_payload(r))} for r in rows]
            profile = build_unified_profile(safe_rows)
            agreement = str(profile.get("agreement_level", ""))
            # Explain existing classifications without propagating clinical severity claims.
            explanations = {
                "Consistent": "The existing combined report groups the available signals as consistent.",
                "Single-Test Screening Only": "Only one interpretable screening is available; comparison is limited.",
                "Expected Clinical Split (Mild Signal)": "Ishihara and D-15 differ. This difference cannot establish a diagnosis or severity.",
                "Conflicting Axes": "The tests flagged conflicting red-green and blue-yellow patterns.",
                "Partial Agreement": "The available tests only partly agree.",
                "Inconclusive": "The available results do not support a clear interpretation.",
            }
            text += "\n\n" + explanations.get(agreement, "The combined findings are limited; review the full report.")
            missing = [LABELS[k] for k in LABELS if k not in {r["test_type"] for r in rows}]
            if missing:
                text += " Missing screenings: " + ", ".join(missing) + "."
        text += "\n\nThese are dated screening observations, not a diagnosis, severity measurement or proof of change. Older records may not reflect your current experience. Mosaic is experimental; online test agreement is not clinical confirmation. Discuss concerns or conflicting results with an eye care professional."
    return {"title": "Your " + {"latest": "latest screenings", "history": "last 10 screenings", "unified": "combined screening summary", "readiness": "display self-checks"}[scope], "text": text, "sources": [{"title": "Your reports", "url": "/reports"}, {"title": "Unified Report", "url": "/unified-report"}], "kind": "personal"}
