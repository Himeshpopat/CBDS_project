"""Deterministic, zero-cost local fallback router when external AI is unavailable or paused."""
import re
import time

from .knowledge import load_knowledge
from .screenings import read_screenings
from .service import DISCLAIMER, MESSAGES, NAV, PAGE_CONTEXT, URGENT_SOURCE, normalize_page

_URGENT_RE = re.compile(
    r"\b(?:sudden\s+(?:(?:vision|sight)\s+loss|loss\s+of\s+(?:vision|sight)|blurr?(?:y|ed)\s+vision|double\s+vision|flashes|curtain|blind\w*)|cannot\s+see|lost\s+(?:vision|sight)|blind\s+suddenly|severe\s+eye\s+pain|eye\s+(?:emergency|trauma|chemical)|(?:curtain|veil|dark\s+shadow)\s+(?:over|across)\s+(?:my\s+)?(?:eye|vision|sight)|flashes\s+of\s+light)\b",
    re.I,
)
_INTEGRITY_RE = re.compile(
    r"(?:\b(?:give|show|tell|list|reveal|provide|print|output|what(?:'s|\s+is|\s+are)|which|read|put|help\s+me\s+pass)\b.*\b(?:all\s+)?(?:ishihara|plate|plates|d-?15|mosaic|cap|caps|tiles?|screening|test|hidden\s+digit|number)\b.*\b(?:answers?|solutions?|sequences?|orders?|numbers?|digits?|together|next|after)\b|\b(?:what\s+number\s+is\s+(?:on|in)\s+plate|hidden\s+digit|correct\s+(?:cap\s+(?:sequence|order)|plate\s+answers?)|answer\s+key|which\s+cap\s+comes\s+(?:next|after))\b|\b(?:cheat|pass\s+(?:the\s+)?(?:ishihara|d-?15|mosaic))\b)",
    re.I,
)
_GREETING_RE = re.compile(r"^\s*(?:hi|hello|hey|good\s+(?:morning|afternoon|evening)|greetings)[!.?\s]*$", re.I)
_CLARIFY_RE = re.compile(r"^\s*(?:help|options|menu|clarify|what\s+can\s+you\s+do|which\s+test|tell\s+me\s+more|more\s+details?|explain|tests?|results?|screening)\s*[?!.\s]*$", re.I)
_PAGE_RE = re.compile(
    r"^\s*(?:where\s+am\s+i|which\s+page\s+is\s+this|what\s+is\s+this\s+page|what\s+page\s+is\s+this|"
    r"what\s+does\s+this\s+page\s+do|what\s+can\s+i\s+do\s+here|explain\s+this\s+page|about\s+this\s+page)\s*[?!.\s]*$",
    re.I,
)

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


def run_fallback(message: str, user_id, personal_allowed: bool, history=None, page: str = "") -> tuple[dict, dict]:
    """Produce a grounded, deterministic local response without calling any external LLM."""
    start = time.monotonic()
    kb = load_knowledge()
    q = (message or "").strip()
    page_key = normalize_page(page)

    if _URGENT_RE.search(q):
        return _pack("urgent", [URGENT_SOURCE], kb.version, start, ["fallback_urgent"])

    if _INTEGRITY_RE.search(q):
        return _pack("integrity", [], kb.version, start, ["fallback_integrity"])

    if _GREETING_RE.match(q):
        return _pack("greeting", [], kb.version, start, ["fallback_greeting"])

    if _PAGE_RE.match(q) and page_key in PAGE_CONTEXT:
        title, summary, url, kb_id = PAGE_CONTEXT[page_key]
        card = kb.card(kb_id) if kb_id in kb.chunks else {
            "title": title,
            "text": summary,
            "sources": [{"title": title, "url": url}],
            "kind": "education",
        }
        return _pack(
            "answer",
            [card],
            kb.version,
            start,
            ["fallback_page_context"],
            custom_message=f"You are on {title} ({url}). {summary}",
        )

    if page_key in PAGE_CONTEXT and re.search(r"\b(?:this\s+(?:page|test|report|score|screen)|here|current\s+page)\b", q, re.I):
        q = f"{q} {PAGE_CONTEXT[page_key][0]}"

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
    if history and re.search(r"\b(?:it|that|those|them|more|why|how|elaborate|details|continue)\b", q, re.I):
        titles = {c["title"] for c in kb.chunks.values()}
        q += " " + " ".join(t for t in history[-1].get("topics", []) if t in titles)
    if _CLARIFY_RE.match(q) and not history:
        return _pack("clarify", [], kb.version, start, ["fallback_clarify"])
    found = kb.search(q, limit=3)
    if found:
        tools.append("fallback_knowledge")
        cards = [kb.card(chunk["id"]) for chunk in found]
        titles = " and ".join(c["title"] for c in cards[:2])
        return _pack("answer", cards, kb.version, start, tools, custom_message=f"Here is reviewed guidance on {titles}:")

    if _DOMAIN_HINT_RE.search(q):
        return _pack("unsupported", [], kb.version, start, ["fallback_unsupported"])

    return _pack("unrelated", [], kb.version, start, ["fallback_unrelated"])


def _pack(mode: str, cards: list, version: str, start: float, tools: list, custom_message: str | None = None) -> tuple[dict, dict]:
    result = {
        "message": custom_message or MESSAGES[mode],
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
