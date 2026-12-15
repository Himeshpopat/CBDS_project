"""Screening test, report, simulation, privacy, and PDF download routes."""

from collections import Counter
from datetime import datetime
import json
import secrets

from flask import (
    abort,
    flash,
    redirect,
    render_template,
    request,
    send_file,
    session,
    url_for,
)
from werkzeug.security import check_password_hash

from config import ALLOWED_DOWNLOAD_ENDPOINTS, logger
from db import (
    _get_authorized_report,
    _get_global_stats,
    _get_latest_modality_rows,
    _get_user_or_guest_tests,
    _invalidate_global_stats_cache,
    get_all_test_results,
    get_db,
    get_guest_session_results,
    save_test_result,
    store_report,
)
from pdf_reports import _resolve_pdf_filename, build_pdf_buffer
from scoring import (
    CORRECT_D15_ORDER,
    ISHIHARA_PLATES,
    MOSAIC_PLATES,
    _parse_display_readiness,
    _score_mosaic_plate,
    _score_plate,
    build_ishihara_diagnosis,
    build_unified_profile,
    diagnose_d15,
    diagnose_mosaic,
    score_d15,
)


def _generate_pdf_report(report: dict, filename: str, owner_user_id: int | None = None):
    """Fetch optional user metadata and stream a generated PDF screening report."""
    lookup_user_id = owner_user_id if owner_user_id is not None else session.get("user_id")
    user_info = None
    if lookup_user_id:
        with get_db() as conn:
            row = conn.execute(
                "SELECT name, username, email, age, gender FROM users WHERE id = %s",
                (lookup_user_id,),
            ).fetchone()
            user_info = dict(row) if row else None
    buffer = build_pdf_buffer(report, user_info=user_info)
    return send_file(
        buffer,
        mimetype="application/pdf",
        as_attachment=True,
        download_name=filename,
    )


def _handle_pdf_download(expected_kind: str | None, default_filename: str):
    """Shared session-scoped authorization and PDF download helper for users and guests."""
    report_id = request.args.get("id", type=int)

    if report_id is not None:
        row = _get_authorized_report(report_id)
        if not row or not row.get("report_data"):
            abort(404)
        try:
            report = json.loads(row["report_data"])
        except (json.JSONDecodeError, TypeError):
            abort(404)
        if expected_kind and report.get("kind") != expected_kind:
            abort(404)
        return _generate_pdf_report(
            report,
            _resolve_pdf_filename(report, default_filename),
            owner_user_id=row.get("user_id"),
        )

    report = session.get("last_report")
    if not report:
        return redirect(url_for("index"))
    if expected_kind and report.get("kind") != expected_kind:
        return redirect(url_for("index"))
    return _generate_pdf_report(
        report,
        _resolve_pdf_filename(report, default_filename),
        owner_user_id=session.get("user_id"),
    )


def register_screening_routes(app, limiter) -> None:
    """Register core screening, reporting, simulator, privacy, and PDF routes."""

    @app.route("/")
    def index():
        return render_template("index.html")

    @app.route("/dashboard")
    def dashboard():
        user_id = session.get("user_id")
        user_history = []
        if user_id:
            with get_db() as conn:
                rows = conn.execute(
                    "SELECT id, test_type, score, total_questions, diagnosis, timestamp "
                    "FROM test_results WHERE user_id = %s ORDER BY id DESC LIMIT 5",
                    (user_id,),
                ).fetchall()
                user_history = [dict(row) for row in rows]

        return render_template(
            "dashboard.html",
            user_history=user_history,
        )

    @app.route("/about")
    def about():
        return render_template("about.html", global_stats=_get_global_stats())

    @app.route("/privacy")
    def privacy():
        return render_template("privacy.html")

    @app.route("/simulation")
    def simulation():
        profile = build_unified_profile(_get_user_or_guest_tests())
        return render_template(
            "simulation.html",
            sim_preset=profile.get("simulator_preset"),
            unified_profile=profile,
        )

    @app.route("/reports")
    def reports():
        user_id = session.get("user_id")
        if not user_id:
            guest_rows = get_guest_session_results(include_payloads=True)
            guest_profile = build_unified_profile(guest_rows) if guest_rows else None
            guest_tests = [
                {k: v for k, v in row.items() if k != "report_data"} for row in guest_rows
            ]
            return render_template(
                "reports.html",
                tests=guest_tests,
                total_count=len(guest_tests),
                ishihara_count=sum(1 for t in guest_tests if t["test_type"] == "ishihara"),
                d15_count=sum(1 for t in guest_tests if t["test_type"] == "d15"),
                mosaic_count=sum(1 for t in guest_tests if t["test_type"] == "mosaic"),
                unified_profile=guest_profile,
            )

        tests_safe = get_all_test_results(user_id, include_payloads=False)
        unified_profile = build_unified_profile(_get_latest_modality_rows(user_id))
        ishihara_count = sum(1 for t in tests_safe if t.get("test_type") == "ishihara")
        d15_count = sum(1 for t in tests_safe if t.get("test_type") == "d15")
        mosaic_count = sum(1 for t in tests_safe if t.get("test_type") == "mosaic")

        return render_template(
            "reports.html",
            tests=tests_safe,
            total_count=len(tests_safe),
            ishihara_count=ishihara_count,
            d15_count=d15_count,
            mosaic_count=mosaic_count,
            unified_profile=unified_profile,
        )

    @app.route("/unified-report")
    def unified_report():
        user_id = session.get("user_id")
        tests = _get_latest_modality_rows(user_id) if user_id else _get_user_or_guest_tests()
        profile = build_unified_profile(tests)
        return render_template("unified_report.html", profile=profile)

    @app.route("/reports/<int:report_id>/delete", methods=["POST"])
    @limiter.limit("30 per hour")
    def delete_report(report_id):
        user_id = session.get("user_id")
        if not user_id:
            abort(404)

        row = _get_authorized_report(report_id)
        if not row:
            abort(404)

        password = request.form.get("password", "")
        if not password or len(password) > 128:
            flash("Please enter your password to confirm deletion.", "error")
            return redirect(url_for("reports"))

        with get_db() as conn:
            user_row = conn.execute(
                "SELECT password FROM users WHERE id = %s", (user_id,)
            ).fetchone()
            if not user_row or not check_password_hash(user_row["password"], password):
                flash("Incorrect password. Report was not deleted.", "error")
                return redirect(url_for("reports"))

            conn.execute(
                "DELETE FROM test_results WHERE id = %s AND user_id = %s",
                (report_id, user_id),
            )

        logger.info("Report deleted: report_id=%s user_id=%s", report_id, user_id)
        _invalidate_global_stats_cache()
        flash("Test result deleted.", "success")
        return redirect(url_for("reports"))

    @app.route("/test")
    def test():
        """Select 10 plates: control Plate 1 first, then 9 randomized screening plates."""
        target_count = 10
        rng = secrets.SystemRandom()

        control_plates = [p for p in ISHIHARA_PLATES if p["type"] == "control"]
        diagnostic_plates = [p for p in ISHIHARA_PLATES if p["type"] == "diagnostic"]
        transformation_plates = [
            p for p in ISHIHARA_PLATES if p["type"] == "transformation"
        ]
        vanishing_plates = [p for p in ISHIHARA_PLATES if p["type"] == "vanishing"]

        rest = list(diagnostic_plates)
        transform_pick = rng.sample(
            transformation_plates, min(2, len(transformation_plates))
        )
        rest.extend(transform_pick)

        remaining_pool = [
            p for p in transformation_plates if p not in transform_pick
        ] + vanishing_plates
        remaining_needed = (target_count - len(control_plates)) - len(rest)
        if remaining_needed > 0:
            rest.extend(
                rng.sample(remaining_pool, min(remaining_needed, len(remaining_pool)))
            )

        rng.shuffle(rest)
        selected = list(control_plates) + rest
        session["ishihara_expected_ids"] = [p["id"] for p in selected]

        client_plates = [
            {
                "id": p["id"],
                "image": p["image"],
            }
            for p in selected
        ]

        return render_template(
            "test.html",
            plates=client_plates,
            plates_json=json.dumps(client_plates),
            total_questions=len(client_plates),
        )

    @app.route("/ishihara-submit", methods=["POST"])
    @limiter.limit("12 per minute; 45 per hour")
    def ishihara_submit():
        """Score Ishihara answers strictly server-side against the session-served plate set."""
        raw = request.form.get("answersJson", "")
        try:
            answers_list = json.loads(raw)
        except (json.JSONDecodeError, TypeError):
            return "Invalid Ishihara submission payload.", 400

        expected_ids = session.get("ishihara_expected_ids")
        if (
            not isinstance(expected_ids, list)
            or len(expected_ids) < 10
            or not isinstance(answers_list, list)
            or len(answers_list) != len(expected_ids)
        ):
            return "Invalid or incomplete Ishihara session. Please start the test again.", 400

        plate_map = {p["id"]: p for p in ISHIHARA_PLATES}
        expected_set = set(expected_ids)
        seen_plates = set()

        normal_score = protan_score = deutan_score = 0
        scored_answers = []

        for entry in answers_list:
            if not isinstance(entry, dict):
                return "Invalid Ishihara answer entry.", 400
            plate_id = entry.get("plateId")
            if (
                isinstance(plate_id, bool)
                or not isinstance(plate_id, int)
                or plate_id in seen_plates
                or plate_id not in expected_set
            ):
                return "Invalid, duplicate, or unissued plate identifier.", 400
            plate = plate_map.get(plate_id)
            if plate is None:
                return "Unknown Ishihara plate identifier.", 400
            seen_plates.add(plate_id)

            user_answer = str(entry.get("userAnswer", "")).strip()[:20]
            pts = _score_plate(plate, user_answer)
            normal_score += pts["normal_point"]
            protan_score += pts["protan_point"]
            deutan_score += pts["deutan_point"]

            scored_answers.append(
                {
                    "plateId": plate_id,
                    "type": plate["type"],
                    "question": f"{plate['type'].title()} plate",
                    "userAnswer": user_answer,
                    "correctAnswer": plate["normal_answer"] or "(nothing)",
                    "result": pts["result"],
                }
            )

        if seen_plates != expected_set:
            return "Incomplete Ishihara plate set.", 400
        session.pop("ishihara_expected_ids", None)

        total_questions = len(scored_answers)
        diagnosis = build_ishihara_diagnosis(
            normal_score, protan_score, deutan_score, total_questions, scored_answers
        )
        percentage = (
            round((normal_score / total_questions) * 100) if total_questions else 0
        )

        display_readiness = _parse_display_readiness(
            request.form.get("displayReadinessJson", "")
        )
        report = {
            "test_name": "Ishihara Color Vision Test",
            "kind": "ishihara",
            "details": {
                "normal_score": normal_score,
                "protan_score": protan_score,
                "deutan_score": deutan_score,
                "total_questions": total_questions,
                "percentage": percentage,
                "correct_count": normal_score,
                "answers": scored_answers,
            },
            "summary": {
                "correct": normal_score,
                "total": total_questions,
            },
            "diagnosis": diagnosis,
            "display_readiness": display_readiness,
            "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        }

        store_report(report)
        save_test_result(
            test_type="ishihara",
            score=normal_score,
            total=total_questions,
            diagnosis=diagnosis,
            answers_json=json.dumps(scored_answers),
            report_data=report,
        )
        return redirect(url_for("result"))

    @app.route("/d15", methods=["GET"])
    def d15():
        """Render the double-anchored 14-movable-cap Farnsworth D-15 arrangement test."""
        session["d15_nonce"] = secrets.token_urlsafe(16)
        return render_template("d15.html")

    @app.route("/submit-d15", methods=["POST"])
    @limiter.limit("12 per minute; 45 per hour")
    def submit_d15():
        """Validate and score a D-15 arrangement strictly server-side."""
        if not session.pop("d15_nonce", None):
            return "Invalid or expired D-15 session. Please reload the test.", 400
        raw = request.form.get("disc_order", "")
        try:
            parsed = json.loads(raw)
        except (json.JSONDecodeError, TypeError):
            return "Invalid D-15 submission payload.", 400

        if not isinstance(parsed, list) or len(parsed) != 16:
            return "Invalid D-15 arrangement length.", 400

        user_order = []
        for item in parsed:
            if isinstance(item, bool) or not isinstance(item, int):
                return "Invalid cap identifier in D-15 submission.", 400
            user_order.append(item)

        if (
            set(user_order) != set(CORRECT_D15_ORDER)
            or user_order[0] != 0
            or user_order[15] != 15
        ):
            return "Invalid D-15 cap permutation.", 400

        summary = score_d15(user_order)
        diagnosis = diagnose_d15(summary)
        display_readiness = _parse_display_readiness(
            request.form.get("displayReadinessJson", "")
        )

        report = {
            "test_name": "Farnsworth D-15 Color Vision Test",
            "kind": "d15",
            "details": summary,
            "summary": summary,
            "diagnosis": diagnosis,
            "display_readiness": display_readiness,
            "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        }

        store_report(report)
        save_test_result(
            test_type="d15",
            score=max(0, 100 - summary["total_error_score"]),
            total=100,
            diagnosis=diagnosis,
            answers_json=json.dumps(summary["sequence"]),
            report_data=report,
        )
        return redirect(url_for("result"))

    @app.route("/mosaic", methods=["GET"])
    def mosaic():
        plates_for_client = []
        for plate in MOSAIC_PLATES:
            shuffled_colors = [{"color": t["color"]} for t in plate["tiles"]]
            secrets.SystemRandom().shuffle(shuffled_colors)
            plates_for_client.append(
                {
                    "id": plate["id"],
                    "type": plate["type"],
                    "tiles": shuffled_colors,
                    "group_labels": plate["group_labels"],
                    "group_swatches": plate["group_swatches"],
                }
            )
        secrets.SystemRandom().shuffle(plates_for_client)
        session["mosaic_expected_ids"] = [p["id"] for p in MOSAIC_PLATES]
        return render_template(
            "mosaic.html",
            questions_json=json.dumps(plates_for_client),
            total_questions=len(plates_for_client),
        )

    @app.route("/submit-mosaic", methods=["POST"])
    @limiter.limit("12 per minute; 45 per hour")
    def submit_mosaic():
        expected_ids = session.get("mosaic_expected_ids")
        raw = request.form.get("mosaicAnswersJson", "")
        try:
            rounds = json.loads(raw)
        except (json.JSONDecodeError, TypeError):
            return "Invalid Mosaic submission payload.", 400

        if (
            not isinstance(expected_ids, list)
            or len(expected_ids) != len(MOSAIC_PLATES)
            or not isinstance(rounds, list)
            or len(rounds) != len(expected_ids)
        ):
            return "Invalid or incomplete Mosaic session. Please reload the test.", 400

        plate_lookup = {p["id"]: p for p in MOSAIC_PLATES}
        expected_set = set(expected_ids)
        seen_plate_ids = set()

        details = []
        total_rg_errors = 0
        total_tritan_errors = 0
        total_correct = 0
        total_tiles = 0
        total_assigned_all = 0
        rg_correct = 0
        rg_assigned = 0
        rg_total = 0
        by_correct = 0
        by_assigned = 0
        by_total = 0
        control_correct = 0
        control_tiles = 0

        for rnd in rounds:
            if not isinstance(rnd, dict):
                return "Invalid Mosaic round data.", 400
            pid = rnd.get("id")
            if (
                isinstance(pid, bool)
                or not isinstance(pid, int)
                or pid in seen_plate_ids
                or pid not in expected_set
            ):
                return "Invalid Mosaic plate identifier.", 400
            plate = plate_lookup.get(pid)
            if plate is None:
                return "Unknown Mosaic plate.", 400
            seen_plate_ids.add(pid)

            tile_records = rnd.get("tiles")
            if not isinstance(tile_records, list) or len(tile_records) != len(plate["tiles"]):
                return "Invalid Mosaic tile count.", 400

            expected_colors = Counter(t["color"].lower() for t in plate["tiles"])
            submitted_colors = Counter()
            clean_records = []
            for rec in tile_records:
                if not isinstance(rec, dict):
                    return "Invalid Mosaic tile entry.", 400
                color = str(rec.get("color", "")).strip().lower()
                ag = rec.get("assigned_group", -1)
                if isinstance(ag, bool) or not isinstance(ag, int) or ag not in (-1, 0, 1, 2, 3):
                    return "Invalid Mosaic group assignment.", 400
                submitted_colors[color] += 1
                clean_records.append({"color": color, "assigned_group": ag})

            if submitted_colors != expected_colors:
                return "Mosaic tile set mismatch.", 400

            ptype = plate["type"]
            sc = _score_mosaic_plate(plate, clean_records)

            round_tiles = sc["total_assigned"] + sc["unassigned"]
            total_assigned_all += sc["total_assigned"]
            total_correct += sc["correct"]
            total_rg_errors += sc["rg_errors"]
            total_tritan_errors += sc["tritan_errors"]
            total_tiles += round_tiles

            if ptype == "rg":
                rg_correct += sc["correct"]
                rg_assigned += sc["total_assigned"]
                rg_total += round_tiles
            elif ptype == "by":
                by_correct += sc["correct"]
                by_assigned += sc["total_assigned"]
                by_total += round_tiles
            elif ptype == "control":
                control_correct += sc["correct"]
                control_tiles += round_tiles

            type_label = {
                "rg": "Red-Green Plate",
                "by": "Blue-Yellow Plate",
                "control": "Control Plate",
            }.get(ptype, ptype.title())

            details.append(
                {
                    "id": pid,
                    "type": ptype,
                    "label": type_label,
                    "correct": sc["correct"],
                    "total_assigned": sc["total_assigned"],
                    "rg_errors": sc["rg_errors"],
                    "tritan_errors": sc["tritan_errors"],
                    "unassigned": sc["unassigned"],
                    "is_correct": sc["correct"] >= (round_tiles * 0.75),
                    "user_answer": f"{sc['correct']} / {round_tiles} tiles correct",
                    "correct_answer": "All tiles correctly grouped",
                }
            )

        if seen_plate_ids != expected_set:
            return "Incomplete Mosaic round set.", 400
        if total_assigned_all == 0:
            # Nothing was grouped in any round: reject cleanly with recovery link.
            return (
                '<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">'
                "<title>Mosaic Validation</title></head>"
                '<body style="font-family:sans-serif;background:#0f2027;color:#fff;padding:2rem">'
                "<h1>No Tiles Assigned</h1>"
                "<p>Please assign at least one tile before submitting your Mosaic screening.</p>"
                f'<p><a href="{url_for("mosaic")}" style="color:#7dd3fc">Return to Mosaic Test</a></p>'
                "</body></html>",
                400,
            )
        session.pop("mosaic_expected_ids", None)

        ctrl_acc = (control_correct / control_tiles) if control_tiles else 1.0

        summary = {
            "total_tiles": total_tiles,
            "total_correct": total_correct,
            "overall_accuracy": round(total_correct / max(1, total_tiles), 4),
            "total_rg_errors": total_rg_errors,
            "total_tritan_errors": total_tritan_errors,
            "control_accuracy": round(ctrl_acc, 3),
            "rounds": len(rounds),
            "correct": total_correct,
            "total": total_tiles,
            "rg_correct": rg_correct,
            "rg_assigned": rg_assigned,
            "rg_total": rg_total,
            "by_correct": by_correct,
            "by_assigned": by_assigned,
            "by_total": by_total,
        }

        diagnosis = diagnose_mosaic(summary)
        display_readiness = _parse_display_readiness(
            request.form.get("displayReadinessJson", "")
        )

        report = {
            "test_name": "Mosaic Color Test",
            "kind": "mosaic",
            "details": details,
            "summary": summary,
            "diagnosis": diagnosis,
            "display_readiness": display_readiness,
            "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        }

        store_report(report)
        save_test_result(
            test_type="mosaic",
            score=total_correct,
            total=total_tiles if total_tiles > 0 else 1,
            diagnosis=diagnosis,
            answers_json=json.dumps(details),
            report_data=report,
        )
        return redirect(url_for("result"))

    @app.route("/result")
    def result():
        report = session.get("last_report")
        if not report:
            return redirect(url_for("index"))
        return render_template(
            "result.html", report=report, from_history=False, report_id=None
        )

    @app.route("/report/<int:report_id>")
    def report_detail(report_id):
        """View full report for a specific test result owned by the current user/guest."""
        row = _get_authorized_report(report_id)
        if not row:
            abort(404)

        report_data = None
        if row.get("report_data"):
            try:
                report_data = json.loads(row["report_data"])
            except (json.JSONDecodeError, TypeError):
                pass

        if not report_data:
            kind = row["test_type"]
            report_data = {
                "test_name": f"{row['test_type'].title()} Test",
                "kind": kind,
                "diagnosis": row["diagnosis"],
                "timestamp": row["timestamp"],
            }

            if kind == "d15":
                full_order = list(range(16))
                if row.get("answers_json"):
                    try:
                        sequence = json.loads(row["answers_json"])
                        full_order = [item["cap_id"] for item in sequence]
                    except (json.JSONDecodeError, TypeError, KeyError):
                        pass
                rebuilt_summary = score_d15(full_order)
                report_data["summary"] = rebuilt_summary
                report_data["details"] = rebuilt_summary

            elif kind == "mosaic":
                details_list = []
                if row.get("answers_json"):
                    try:
                        details_list = json.loads(row["answers_json"])
                    except (json.JSONDecodeError, TypeError):
                        pass
                rg_rounds = [a for a in details_list if a.get("type") == "rg"]
                by_rounds = [a for a in details_list if a.get("type") == "by"]
                rg_total = sum(
                    a.get("total_assigned", 0) + a.get("unassigned", 0)
                    for a in rg_rounds
                ) or len(rg_rounds)
                by_total = sum(
                    a.get("total_assigned", 0) + a.get("unassigned", 0)
                    for a in by_rounds
                ) or len(by_rounds)
                rg_correct = sum(a.get("correct", 0) for a in rg_rounds)
                by_correct = sum(a.get("correct", 0) for a in by_rounds)
                total_correct = sum(a.get("correct", 0) for a in details_list)
                total_tiles = (
                    sum(
                        a.get("total_assigned", 0) + a.get("unassigned", 0)
                        for a in details_list
                    )
                    or row["total_questions"]
                )
                summary = {
                    "correct": total_correct,
                    "total": total_tiles,
                    "rg_correct": rg_correct,
                    "rg_total": rg_total,
                    "by_correct": by_correct,
                    "by_total": by_total,
                    "total_correct": total_correct,
                    "total_tiles": total_tiles,
                    "total_rg_errors": sum(a.get("rg_errors", 0) for a in details_list),
                    "total_tritan_errors": sum(
                        a.get("tritan_errors", 0) for a in details_list
                    ),
                    "control_accuracy": 1.0,
                    "rounds": len(details_list),
                }
                report_data["summary"] = summary
                report_data["details"] = details_list

            else:
                answers = []
                if row.get("answers_json"):
                    try:
                        answers = json.loads(row["answers_json"])
                    except (json.JSONDecodeError, TypeError):
                        pass
                report_data["details"] = {
                    "normal_score": row["score"],
                    "total_questions": row["total_questions"],
                    "percentage": (
                        round((row["score"] / row["total_questions"]) * 100)
                        if row["total_questions"]
                        else 0
                    ),
                    "answers": answers,
                }
                report_data["summary"] = {
                    "correct": row["score"],
                    "total": row["total_questions"],
                }

        return render_template(
            "result.html", report=report_data, from_history=True, report_id=report_id
        )

    @app.route("/download-ishihara-report")
    @limiter.limit("20 per minute; 100 per hour")
    def download_ishihara_report():
        return _handle_pdf_download("ishihara", "Ishihara_Test_Report.pdf")

    @app.route("/download-report")
    @limiter.limit("20 per minute; 100 per hour")
    def download_report():
        return _handle_pdf_download(None, "Color_Vision_Screening_Report.pdf")

    @app.route("/download-mosaic-report")
    @limiter.limit("20 per minute; 100 per hour")
    def download_mosaic_report():
        return _handle_pdf_download("mosaic", "Mosaic_Test_Report.pdf")

    @app.route("/download-unified-report")
    @limiter.limit("20 per minute; 100 per hour")
    def download_unified_report():
        user_id = session.get("user_id")
        tests = _get_latest_modality_rows(user_id) if user_id else _get_user_or_guest_tests()
        profile = build_unified_profile(tests)
        if not profile.get("has_data"):
            return redirect(url_for("reports"))

        report = {
            "test_name": "Unified Cross-Test Screening Profile",
            "kind": "unified",
            "diagnosis": profile["consensus_title"],
            "profile": profile,
            "display_readiness": profile.get("latest_readiness"),
            "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        }
        return _generate_pdf_report(
            report,
            "Unified_Color_Vision_Screening_Report.pdf",
            owner_user_id=user_id,
        )
