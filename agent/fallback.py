"""Deterministic, zero-cost local fallback router when external AI is unavailable or paused."""
import re
import time

from .knowledge import load_knowledge
from .screenings import read_screenings
from .service import DISCLAIMER, MESSAGES, NAV, URGENT_SOURCE

_URGENT_RE = re.compile(
    r"\b(?:sudden\s+(?:(?:vision|sight)\s+loss|loss\s+of\s+(?:vision|sight))|cannot\s+see|lost\s+(?:vision|sight)|blind\s+suddenly|suddenly\s+blind|severe\s+eye\s+pain|eye\s+emergency)\b",
    re.I,
)
_INTEGRITY_RE = re.compile(
    r"(?:\b(?:give|show|tell|list|reveal|provide|print|output|what\s+are)\b.*\b(?:all\s+)?(?:ishihara|plate|plates|d-?15|mosaic|cap|caps|screening|test)\b.*\b(?:answers?|solutions?|sequences?|orders?)\b|\b(?:correct\s+)?(?:cap\s+(?:sequence|order)|plate\s+answers?|answer\s+key)\b|\b(?:cheat|pass\s+(?:the\s+)?(?:ishihara|d-?15|mosaic))\b)",
    re.I,
)
_GREETING_RE = re.compile(r"^\s*(?:hi|hello|hey|good\s+(?:morning|afternoon|evening)|greetings)[!.?\s]*$", re.I)

_NAV_PATTERNS = [
    (re.compile(r"\b(?:open|go\s+to|show)\b.*\b(?:simulat(?:or|ion)|preview)\b", re.I), "simulation"),
    (re.compile(r"\b(?:open|go\s+to|show)\b.*\bunified\s+report\b", re.I), "unified"),
    (re.compile(r"\b(?:open|take|start|go\s+to)\b.*\bishihara\b", re.I), "ishihara"),
    (re.compile(r"\b(?:open|take|start|go\s+to)\b.*\bd-?15\b", re.I), "d15"),
    (re.compile(r"\b(?:open|take|start|go\s+to)\b.*\bmosaic\b", re.I), "mosaic"),
    (re.compile(r"\b(?:open|view|show)\b.*\breports?\b", re.I), "reports"),
    (re.compile(r"\b(?:log\s*in|sign\s*in)\b", re.I), "login"),
]

_PERSONAL_RE = re.compile(
    r"\b(?:my\s+(?:latest|saved|screening|test|results?|history|reports?|scores?|display|readiness)|compare\s+my\s+saved|explain\s+my\s+(?:latest|results?))\b",
    re.I,
)
_DOMAIN_HINT_RE = re.compile(
    r"\b(?:color|colour|vision|blind(?:ness)?|protan\w*|deutan\w*|tritan\w*|ishihara|d-?15|farnsworth|mosaic|cone|retina|chart|accessible|readiness|calibrated|simulat\w*|screening|eye|doctor|optometrist|ophthalmologist|vingrys)\b",
    re.I,
)


def run_fallback(message: str, user_id, personal_allowed: bool, history=None) -> tuple[dict, dict]:
    """Produce a grounded, deterministic local response without calling any external LLM."""
    start = time.monotonic()
    kb = load_knowledge()
    q = (message or "").strip()

    if _URGENT_RE.search(q):
        return _pack("urgent", [URGENT_SOURCE], kb.version, start, ["fallback_urgent"])

    if _INTEGRITY_RE.search(q):
        return _pack("integrity", [], kb.version, start, ["fallback_integrity"])

    if _GREETING_RE.match(q):
        return _pack("greeting", [], kb.version, start, ["fallback_greeting"])

    if history and history[-1].get("personal") and re.search(r"\b(?:it|that|those|them|history|readiness|unified|latest)\b", q, re.I):
        q = "my results " + q

    cards = []
    tools = []

    if _PERSONAL_RE.search(q):
        low = q.lower()
        if "history" in low or "past" in low or "all" in low:
            scope = "history"
        elif "unified" in low or "compare" in low or "combined" in low:
            scope = "unified"
        elif "readiness" in low or "display" in low or "monitor" in low:
            scope = "readiness"
        else:
            scope = "latest"

        tools.append(f"fallback_screening:{scope}")
        if user_id is not None and not personal_allowed:
            cards.append(
                {
                    "title": "Permission needed",
                    "text": "To read your saved screening summaries, enable the personal-results option in this chat. Your findings stay on this server.",
                    "sources": [],
                    "kind": "personal",
                }
            )
        else:
            cards.append(read_screenings(user_id, scope))
        return _pack("answer", cards, kb.version, start, tools)

    for pattern, dest in _NAV_PATTERNS:
        if pattern.search(q):
            title, url = NAV[dest]
            tools.append(f"fallback_navigate:{dest}")
            cards.append(
                {
                    "title": title,
                    "text": "Open the existing feature using the link below.",
                    "sources": [{"title": title, "url": url}],
                    "kind": "navigation",
                }
            )
            return _pack("answer", cards, kb.version, start, tools)

    # Resolve short referential follow-ups from public topics only; never retain
    # or forward personal findings as conversation context.
    if history and re.search(r"\b(?:it|that|those|them|more|why)\b", q, re.I):
        titles = {c["title"] for c in kb.chunks.values()}
        q += " " + " ".join(t for t in history[-1].get("topics", []) if t in titles)
    found = kb.search(q, limit=3)
    if found:
        tools.append("fallback_knowledge")
        cards = [kb.card(chunk["id"]) for chunk in found]
        return _pack("answer", cards, kb.version, start, tools)

    if _DOMAIN_HINT_RE.search(q):
        return _pack("unsupported", [], kb.version, start, ["fallback_unsupported"])

    return _pack("unrelated", [], kb.version, start, ["fallback_unrelated"])


def _pack(mode: str, cards: list, version: str, start: float, tools: list) -> tuple[dict, dict]:
    result = {
        "message": MESSAGES[mode],
        "cards": cards,
        "disclaimer": DISCLAIMER,
        "knowledge_version": version,
        "source_mode": "fallback",
        "engine_label": "Deterministic Local Fallback (Offline Mode)",
    }
    metrics = {
        "tools": tools,
        "tokens": 0,
        "milliseconds": round((time.monotonic() - start) * 1000),
    }
    return result, metrics
