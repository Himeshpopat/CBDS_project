"""Flask integration: existing session validation, CSRF, CSP and rate limiter."""
import os
import math
import secrets
import time

from flask import jsonify, request, session

from config import detect_worker_count
from .state import State

SCREENING_KEYS = ("ishihara_expected_ids", "d15_nonce", "mosaic_expected_ids")


def _limit(name, default, ceiling, integer=True):
    try:
        value = float(os.getenv(name, str(default)))
        if not math.isfinite(value):
            raise ValueError("nonfinite quota")
        value = max(0, min(value, ceiling))
        return int(value) if integer else value
    except ValueError:
        return default


def register_agent(app, limiter):
    api_key = os.getenv("CBDS_AGENT_API_KEY", "").strip()
    cf_account_id = os.getenv("CBDS_AGENT_CF_ACCOUNT_ID", "").strip() or os.getenv("CLOUDFLARE_ACCOUNT_ID", "").strip()
    cf_api_token = os.getenv("CBDS_AGENT_CF_API_TOKEN", "").strip() or os.getenv("CLOUDFLARE_API_TOKEN", "").strip()
    explicit_provider = os.getenv("CBDS_AGENT_PROVIDER", "").strip()
    if explicit_provider:
        provider = explicit_provider
    elif cf_account_id and cf_api_token:
        provider = "cloudflare"
    else:
        provider = "fallback"
    default_model = "@cf/google/gemma-4-26b-a4b-it" if provider == "cloudflare" else "gemini-3.5-flash-lite"
    defaults = {
        "AGENT_ENABLED": os.getenv("CBDS_AGENT_ENABLED") == "1",
        "AGENT_ELIGIBILITY_APPROVED": os.getenv("CBDS_AGENT_ELIGIBILITY_APPROVED") == "1",
        "AGENT_FREE_TIER_CONFIRMED": os.getenv("CBDS_AGENT_FREE_TIER_CONFIRMED") == "1",
        "AGENT_PROVIDER": provider,
        "AGENT_API_KEY": api_key,
        "AGENT_CF_ACCOUNT_ID": cf_account_id,
        "AGENT_CF_API_TOKEN": cf_api_token,
        "AGENT_PROJECT": os.getenv("CBDS_AGENT_PROJECT", ""),
        "AGENT_LOCATION": os.getenv("CBDS_AGENT_LOCATION", "global"),
        "AGENT_MODEL": os.getenv("CBDS_AGENT_MODEL", default_model).strip() or default_model,
        "AGENT_DAILY_CAP": _limit("CBDS_AGENT_DAILY_CAP", 150, 150),
        "AGENT_RPM_CAP": _limit("CBDS_AGENT_RPM_CAP", 6, 6),
        "AGENT_DAILY_TOKEN_CAP": _limit("CBDS_AGENT_DAILY_TOKEN_CAP", 250000, 250000),
        "AGENT_DAILY_NEURON_CAP": _limit("CBDS_AGENT_DAILY_NEURON_CAP", 9000, 9000, False),
        "AGENT_FALLBACK_ON_ERROR": os.getenv("CBDS_AGENT_FALLBACK_ON_ERROR", "1") == "1",
    }
    app.config.update(defaults)
    state = State()
    app.extensions["color_agent"] = state
    if app.config["AGENT_ENABLED"]:
        state.start_cleanup()

    def ai_ready():
        prov = app.config["AGENT_PROVIDER"]
        return bool(app.config["AGENT_ELIGIBILITY_APPROVED"] and app.config["AGENT_FREE_TIER_CONFIRMED"] and detect_worker_count() == 1 and (
            (prov == "cloudflare" and app.config["AGENT_CF_ACCOUNT_ID"] and app.config["AGENT_CF_API_TOKEN"])
        ))

    def fallback_ready():
        return detect_worker_count() == 1 and app.config["AGENT_PROVIDER"] == "fallback"

    def ready():
        return ai_ready() or fallback_ready()

    def owner():
        if not session.get("agent_session"):
            session["agent_session"] = secrets.token_urlsafe(24)
        return (session["agent_session"], session.get("user_id"), session.get("session_version"))

    def paused():
        return any(session.get(key) for key in SCREENING_KEYS)

    def error(message, status):
        return jsonify(ok=False, error=message), status

    @app.context_processor
    def agent_template():
        enabled = app.config["AGENT_ENABLED"]
        if enabled:
            owner()
        return {"agent_enabled": enabled, "agent_screening_page": request.endpoint in {"test", "d15", "mosaic"}}

    @app.before_request
    def agent_lifecycle():
        # Delete state on logout/account deletion before the original handler clears session.
        if request.method == "POST" and request.endpoint in {"logout", "delete_account"} and session.get("agent_session"):
            state.clear(owner())
        if request.path.startswith("/api/agent/"):
            if not app.config["AGENT_ENABLED"]:
                return error("Assistant is disabled.", 404)
            if request.content_length and request.content_length > 4096:
                return error("Please shorten your message.", 413)

    @app.after_request
    def agent_headers(response):
        if request.path.startswith("/api/agent/"):
            response.headers["Cache-Control"] = "no-store, private"
            response.headers["Pragma"] = "no-cache"
        return response

    @app.get("/api/agent/status")
    def agent_status():
        owner()
        return jsonify(
            ok=True,
            available=ready(),
            ai_available=ai_ready(),
            mode="ai" if ai_ready() else ("fallback" if fallback_ready() else "unavailable"),
            paused=paused(),
            authenticated=session.get("user_id") is not None,
            binding=session["agent_session"],
        )

    @app.post("/api/agent/clear")
    @limiter.limit("20 per minute")
    def agent_clear():
        state.clear(owner())
        return jsonify(ok=True)

    @app.post("/api/agent/end-screening")
    @limiter.limit("10 per minute")
    def agent_end_screening():
        data = request.get_json(silent=True)
        if data != {"end_screening": True}:
            return error("Explicit screening cancellation is required.", 400)
        for key in SCREENING_KEYS:
            session.pop(key, None)
        return jsonify(ok=True)

    @app.post("/api/agent/chat")
    @limiter.limit("6 per minute; 30 per hour")
    def agent_chat():
        if paused():
            return error("Assistant paused during screening. Finish the screening, or end it from the assistant controls on another page.", 409)
        data = request.get_json(silent=True)
        expected = {"message", "conversation", "consent", "adult", "personal"}
        if not isinstance(data, dict) or not expected.issubset(data) or not set(data) <= (expected | {"page"}):
            return error("Invalid chat request.", 400)
        if "page" in data and (not isinstance(data["page"], str) or len(data["page"]) > 80):
            return error("Invalid page context.", 400)
        if any(type(data[k]) is not bool for k in ("consent", "adult", "personal")):
            return error("Invalid consent settings.", 400)
        if not data["consent"] or not data["adult"]:
            return error("Adult eligibility and provider processing consent are required.", 403)
        if not isinstance(data["message"], str) or not 1 <= len(data["message"].strip()) <= 1000:
            return error("Enter a message of 1 to 1,000 characters.", 400)
        if not isinstance(data["conversation"], str) or len(data["conversation"]) > 64:
            return error("Invalid conversation.", 400)
        if not ready():
            return error("The assistant is not configured for this deployment. Your screenings and reports remain available.", 503)
        identity = owner()
        token, conversation = state.get(data["conversation"], identity)
        if conversation is None:
            return error("Conversation expired or unavailable. Clear the chat and try again.", 409)
        if not conversation.lock.acquire(blocking=False):
            return error("A reply is already being prepared. Please wait.", 409)
        if not state.slots.acquire(blocking=False):
            conversation.lock.release()
            return error("The assistant is busy. Please try again shortly.", 503)
        try:
            from .service import AgentFailure, normalize_page, run_agent
            from .fallback import run_fallback

            page_key = normalize_page(data.get("page", ""))
            local_result, local_metrics = run_fallback(data["message"], identity[1], data["personal"], conversation.history, page=page_key)
            deterministic_tools = {"fallback_urgent", "fallback_integrity", "fallback_greeting", "fallback_page_context"}
            local_only = any(t in deterministic_tools or t.startswith(("fallback_screening:", "fallback_navigate:")) for t in local_metrics["tools"])
            if fallback_ready() or local_only:
                result, metrics = local_result, local_metrics
                state.record(fallback=True)
            else:
                rpm_cap = app.config.get("AGENT_RPM_CAP", 10)
                token_cap = app.config.get("AGENT_DAILY_TOKEN_CAP", 250000)
                neuron_cap = app.config.get("AGENT_DAILY_NEURON_CAP", 9000) if app.config.get("AGENT_PROVIDER") == "cloudflare" else None
                if not state.reserve(app.config["AGENT_DAILY_CAP"], rpm_cap=rpm_cap, token_cap=token_cap, neuron_cap=neuron_cap, check_only=True):
                    if app.config.get("AGENT_FALLBACK_ON_ERROR"):
                        result, metrics = local_result, local_metrics
                        state.record(fallback=True)
                    else:
                        return error("The assistant has reached its daily usage limit.", 429)
                else:
                    try:
                        config = dict(app.config)
                        config["AGENT_PRE_RETRIEVED"] = True
                        config["_AGENT_RESERVE"] = lambda tokens, neurons: state.reserve(
                            min(app.config["AGENT_DAILY_CAP"], 150), rpm_cap=min(rpm_cap, 6),
                            token_cap=min(token_cap, 250000),
                            neuron_cap=min(neuron_cap, 9000) if neuron_cap is not None else None,
                            tokens=tokens, neurons=neurons)
                        kwargs = {"page": page_key} if page_key else {}
                        result, metrics = run_agent(data["message"], list(conversation.history), identity[1], data["personal"], config, **kwargs)
                        state.record(tokens=metrics["tokens"], neurons=metrics.get("neurons", 0.0), reserved=True)
                    except Exception as exc:
                        is_provider_err = isinstance(exc, (AgentFailure, TimeoutError, ConnectionError, OSError)) or (
                            exc.__class__.__module__.startswith("google.genai.")
                        )
                        if not is_provider_err:
                            raise
                        state.record(failed=True)
                        state.cooldown()
                        app.logger.warning("agent_provider_fallback")
                        if not app.config.get("AGENT_FALLBACK_ON_ERROR"):
                            return error("I could not prepare a verified answer. Please try again later, or use your existing reports.", 503)
                        result, metrics = local_result, local_metrics
                        state.record(fallback=True)

            with state.lock:
                if conversation.cancelled:
                    return error("Conversation was cleared. Please start again.", 409)
                conversation.history.append({"topics": [c["title"] for c in result["cards"] if c["kind"] == "education"],
                                             "personal": any(c["kind"] == "personal" for c in result["cards"])})
                conversation.history[:] = conversation.history[-4:]
                conversation.touched = time.monotonic()
            # Counts only: never log prompts, responses, tokens/IDs, findings or exception text.
            app.logger.info(
                "agent_completed mode=%s calls=%d tokens=%d duration_ms=%d",
                result.get("source_mode", "unknown"),
                len(metrics["tools"]),
                metrics["tokens"],
                metrics["milliseconds"],
            )
            return jsonify(ok=True, conversation=token, **result)
        except Exception:
            state.record(failed=True)
            app.logger.warning("agent_request_failed")
            return error("I could not prepare a verified answer. Please try again later, or use your existing reports.", 503)
        finally:
            state.slots.release()
            conversation.lock.release()
