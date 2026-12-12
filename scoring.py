"""Pure clinical screening, Display Readiness, and Unified Profile scoring engine."""

import json

def _parse_display_readiness(raw_json: str) -> dict:
    """Validate and summarize browser-side display readiness self-check metadata."""
    default = {
        "checked": False,
        "status": "Unverified",
        "tone": "muted",
        "contrast_ok": False,
        "filters_off": False,
        "lighting_ok": False,
        "bw_mode": False,
        "gamut": "unknown",
    }
    if not raw_json or not isinstance(raw_json, str) or len(raw_json) > 1024:
        return default
    try:
        parsed = json.loads(raw_json)
    except (json.JSONDecodeError, TypeError):
        return default
    if not isinstance(parsed, dict):
        return default

    checked = bool(parsed.get("checked", False))
    contrast_ok = bool(parsed.get("contrast_ok", False))
    filters_off = bool(parsed.get("filters_off", False))
    lighting_ok = bool(parsed.get("lighting_ok", False))
    bw_mode = bool(parsed.get("bw_mode", False))
    gamut = str(parsed.get("gamut", "unknown")).strip().lower()
    if gamut not in {"p3", "srgb", "unknown"}:
        gamut = "unknown"

    if not checked:
        status = "Unverified"
        tone = "muted"
    elif contrast_ok and filters_off and lighting_ok and not bw_mode:
        status = "Optimal (User-Verified)"
        tone = "good"
    else:
        status = "Suboptimal (Conditions Flagged)"
        tone = "warn"

    return {
        "checked": checked,
        "status": status,
        "tone": tone,
        "contrast_ok": contrast_ok,
        "filters_off": filters_off,
        "lighting_ok": lighting_ok,
        "bw_mode": bw_mode,
        "gamut": gamut,
    }



def _classify_modality_finding(test_type: str, diagnosis: str, rdata: dict) -> dict:
    """Map an individual test diagnosis string into structured clinical axis & tier."""
    dlow = (diagnosis or "").lower()
    summary = rdata.get("summary") if isinstance(rdata, dict) else {}
    summary = summary if isinstance(summary, dict) else {}

    if "inconclusive" in dlow or "insufficient" in dlow:
        return {"axis": "Inconclusive", "tier": "inconclusive", "valid": False}

    if "near normal" in dlow:
        return {"axis": "Normal", "tier": "borderline", "valid": True}
    if "normal" in dlow:
        return {"axis": "Normal", "tier": "normal", "valid": True}

    axis = "Unclear"
    if "protan" in dlow:
        axis = "Protan"
    elif "deutan" in dlow:
        axis = "Deutan"
    elif "tritan" in dlow or "blue-yellow" in dlow:
        axis = "Tritan"
    elif "red-green" in dlow:
        axis = "Red-Green"
    elif "multiple" in dlow or "general" in dlow:
        axis = "General"

    if test_type == "d15" and axis == "Unclear":
        ca = summary.get("confusion_axis")
        if ca in {"Protan", "Deutan", "Tritan"}:
            axis = ca

    if "severe" in dlow or "strong" in dlow or "protanopia" in dlow or "deuteranopia" in dlow or "tritanopia" in dlow:
        tier = "severe"
    elif "significant" in dlow or "moderate" in dlow or "anomaly" in dlow:
        tier = "moderate"
    elif "mild" in dlow:
        tier = "mild"
    elif "borderline" in dlow or "possible" in dlow:
        tier = "borderline"
    else:
        tier = "moderate"

    return {"axis": axis, "tier": tier, "valid": True}


def build_unified_profile(tests: list[dict]) -> dict:
    """Synthesize Ishihara, D-15, and Mosaic results into one clinician-ready profile."""
    modality_labels = {
        "ishihara": "Ishihara Plate Test",
        "d15": "Farnsworth D-15",
        "mosaic": "Mosaic Color Test",
    }
    latest_by_type = {}
    for row in tests:
        tt = row.get("test_type")
        if tt in modality_labels and tt not in latest_by_type:
            rdata = {}
            raw_rd = row.get("report_data")
            if isinstance(raw_rd, str) and raw_rd:
                try:
                    rdata = json.loads(raw_rd)
                except (json.JSONDecodeError, TypeError):
                    rdata = {}
            cls = _classify_modality_finding(tt, row.get("diagnosis", ""), rdata)
            readiness = rdata.get("display_readiness") if isinstance(rdata, dict) else None
            if not isinstance(readiness, dict):
                readiness = _parse_display_readiness("")
            latest_by_type[tt] = {
                "id": row.get("id"),
                "test_type": tt,
                "label": modality_labels[tt],
                "score": row.get("score"),
                "total": row.get("total_questions"),
                "diagnosis": row.get("diagnosis", ""),
                "timestamp": row.get("timestamp", ""),
                "axis": cls["axis"],
                "tier": cls["tier"],
                "valid": cls["valid"],
                "readiness": readiness,
                "summary": rdata.get("summary", {}) if isinstance(rdata, dict) else {},
            }

    completed_types = list(latest_by_type.keys())
    missing_tests = [
        modality_labels[k] for k in ("ishihara", "d15", "mosaic") if k not in latest_by_type
    ]
    valid_mods = [m for m in latest_by_type.values() if m["valid"]]
    inconclusive_mods = [m for m in latest_by_type.values() if not m["valid"]]
    inconclusive_notes = [
        f"{m['label']}: {m['diagnosis']}" for m in inconclusive_mods
    ]

    # Latest display readiness across available tests
    latest_readiness = _parse_display_readiness("")
    if tests:
        for row in tests:
            raw_rd = row.get("report_data")
            if isinstance(raw_rd, str) and raw_rd:
                try:
                    rd = json.loads(raw_rd)
                    if isinstance(rd.get("display_readiness"), dict):
                        latest_readiness = rd["display_readiness"]
                        break
                except (json.JSONDecodeError, TypeError):
                    pass

    if not completed_types:
        return {
            "has_data": False,
            "completed_count": 0,
            "valid_count": 0,
            "missing_tests": missing_tests,
            "modalities": latest_by_type,
            "consensus_title": "No Screening Results Yet",
            "agreement_level": "Incomplete",
            "clinical_explanation": "Complete at least one screening test (Ishihara, Farnsworth D-15, or Mosaic) to generate a unified color vision profile.",
            "inconclusive_notes": [],
            "latest_readiness": latest_readiness,
            "simulator_preset": {
                "axis": "normal",
                "severity": 0,
                "label": "Normal Vision (No Screening Data)",
                "note": "Take a screening test first to unlock your personalized preset.",
                "is_estimated": False,
            },
        }

    if not valid_mods:
        return {
            "has_data": True,
            "completed_count": len(completed_types),
            "valid_count": 0,
            "missing_tests": missing_tests,
            "modalities": latest_by_type,
            "consensus_title": "Screening Inconclusive — Retest Recommended",
            "agreement_level": "Inconclusive",
            "clinical_explanation": "Available test submissions were flagged as inconclusive (e.g., control plate accuracy below threshold). Repeat testing under verified display conditions is recommended.",
            "inconclusive_notes": inconclusive_notes,
            "latest_readiness": latest_readiness,
            "simulator_preset": {
                "axis": "normal",
                "severity": 0,
                "label": "Inconclusive Screening",
                "note": "Inconclusive results cannot estimate a color vision profile.",
                "is_estimated": False,
            },
        }

    # Analyze valid modalities
    abnormal_mods = [m for m in valid_mods if m["axis"] != "Normal"]
    normal_mods = [m for m in valid_mods if m["axis"] == "Normal"]

    ish = latest_by_type.get("ishihara")
    d15_m = latest_by_type.get("d15")
    mos = latest_by_type.get("mosaic")

    rg_axes = {"Protan", "Deutan", "Red-Green"}
    abnormal_axes = [m["axis"] for m in abnormal_mods]

    def _highest_tier(mods):
        rank = {"normal": 0, "borderline": 1, "mild": 2, "moderate": 3, "severe": 4}
        return max((m["tier"] for m in mods), key=lambda t: rank.get(t, 0))

    # Determine consensus title, agreement level, and explanation
    if not abnormal_mods:
        agreement_level = "Consistent" if len(valid_mods) >= 2 else "Single-Test Screening Only"
        consensus_title = (
            "Normal Color Vision (Cross-Validated)"
            if len(valid_mods) >= 2
            else "Normal Color Vision (Preliminary)"
        )
        tritan_checked = (d15_m and d15_m["valid"]) or (mos and mos["valid"])
        if tritan_checked:
            clinical_explanation = (
                "All completed valid screening modalities indicate normal color discrimination across tested pathways. "
                "Consumer screens cannot replace calibrated clinical testing for occupational certification."
            )
        else:
            clinical_explanation = (
                "Ishihara screening passed within normal limits. Note that Ishihara plates screen primarily for red-green "
                "deficiencies; completing Farnsworth D-15 or Mosaic is recommended to screen blue-yellow (tritan) pathways."
            )
        sim_axis = "normal"
        sim_severity = 0
        sim_label = "Normal Color Vision (0%)"
        sim_note = "Your screening tests align with normal trichromatic vision."
    else:
        # Resolve dominant axis cleanly
        specific_axes = [a for a in abnormal_axes if a in {"Protan", "Deutan", "Tritan"}]
        has_rg = any(a in rg_axes for a in abnormal_axes)
        has_tritan = "Tritan" in abnormal_axes

        # Check clinical split: Ishihara RG abnormal + D-15 Normal (classic mild anomalous trichromacy pattern)
        if (
            ish and ish["valid"] and ish["axis"] in rg_axes
            and d15_m and d15_m["valid"] and d15_m["axis"] == "Normal"
            and not has_tritan
        ):
            agreement_level = "Expected Clinical Split (Mild Signal)"
            chosen_axis = ish["axis"] if ish["axis"] in {"Protan", "Deutan"} else "Red-Green"
            consensus_title = f"Mild {chosen_axis} Screening Signal (Ishihara Positive, D-15 Passed)"
            clinical_explanation = (
                "Ishihara detected red-green plate errors while Farnsworth D-15 arrangement remained normal/near-normal. "
                "Clinically, this pattern is consistent with mild anomalous trichromacy (where D-15 often passes) or "
                "screen/lighting variance. Repeat under optimal display conditions or consult an eye-care specialist."
            )
            est_tier = "mild"
        elif has_rg and has_tritan and "General" not in abnormal_axes:
            agreement_level = "Conflicting Axes"
            chosen_axis = specific_axes[0] if specific_axes else "General"
            consensus_title = "Mixed / Conflicting Screening Signals (RG & Blue-Yellow)"
            clinical_explanation = (
                "Different tests flagged both red-green and blue-yellow axes. Mixed findings can result from uncalibrated "
                "display filters (e.g., Night Shift), fatigue, or broader color discrimination loss. Clinical evaluation is advised."
            )
            est_tier = _highest_tier(abnormal_mods)
        elif len(set(a if a not in {"Protan", "Deutan"} else "RG" for a in abnormal_axes)) == 1 and not normal_mods and len(valid_mods) >= 2:
            agreement_level = "Consistent"
            chosen_axis = specific_axes[0] if specific_axes else abnormal_axes[0]
            est_tier = _highest_tier(abnormal_mods)
            tier_title = est_tier.capitalize()
            consensus_title = f"Consistent {chosen_axis} Screening Signal ({tier_title})"
            clinical_explanation = (
                f"Multiple screening modalities independently flagged the {chosen_axis} pathway. "
                "Because online displays are uncalibrated, severity tiers are screening estimates rather than formal diagnoses."
            )
        else:
            agreement_level = "Partial Agreement" if len(valid_mods) >= 2 else "Single-Test Screening Only"
            chosen_axis = specific_axes[0] if specific_axes else abnormal_axes[0]
            est_tier = _highest_tier(abnormal_mods)
            consensus_title = f"{chosen_axis} Screening Signal ({est_tier.capitalize()})"
            clinical_explanation = (
                "Available valid screening data suggests reduced color discrimination along the flagged pathway. "
                "Completing all three modalities improves cross-validation."
            )

        # Derive personalized simulator preset
        severity_map = {"borderline": 35, "mild": 45, "moderate": 70, "severe": 100}
        sim_severity = severity_map.get(est_tier, 65)
        if chosen_axis == "Protan":
            sim_axis = "protanopia"
            sim_label = f"Estimated Protan ({est_tier.capitalize()}, {sim_severity}%)"
            sim_note = "Estimated from your screening profile using Machado (2009) linear-sRGB interpolation."
        elif chosen_axis == "Deutan":
            sim_axis = "deuteranopia"
            sim_label = f"Estimated Deutan ({est_tier.capitalize()}, {sim_severity}%)"
            sim_note = "Estimated from your screening profile using Machado (2009) linear-sRGB interpolation."
        elif chosen_axis == "Tritan":
            sim_axis = "tritanopia"
            sim_label = f"Estimated Tritan ({est_tier.capitalize()}, {sim_severity}%)"
            sim_note = "Estimated from your screening profile using Machado (2009) linear-sRGB interpolation."
        else:
            sim_axis = "deuteranopia"
            sim_label = f"Estimated Red-Green ({est_tier.capitalize()}, {sim_severity}%)"
            sim_note = "Axis was not separated between Protan/Deutan; preview defaults to Deutan (most common red-green type)."

    return {
        "has_data": True,
        "completed_count": len(completed_types),
        "valid_count": len(valid_mods),
        "missing_tests": missing_tests,
        "modalities": latest_by_type,
        "consensus_title": consensus_title,
        "agreement_level": agreement_level,
        "clinical_explanation": clinical_explanation,
        "inconclusive_notes": inconclusive_notes,
        "latest_readiness": latest_readiness,
        "simulator_preset": {
            "axis": sim_axis,
            "severity": sim_severity,
            "label": sim_label,
            "note": sim_note,
            "is_estimated": True,
        },
    }



ISHIHARA_PLATES = [
    {
        "id": 1,
        "image": "plate1.png",
        "type": "control",
        "normal_answer": "12",
        "protan_answer": "12",
        "deutan_answer": "12",
        "description": "12",
    },
    {
        "id": 2,
        "image": "plate2.png",
        "type": "transformation",
        "normal_answer": "8",
        "protan_answer": "3",
        "deutan_answer": "3",
        "description": "8",
    },
    {
        "id": 3,
        "image": "plate3.png",
        "type": "transformation",
        "normal_answer": "29",
        "protan_answer": "70",
        "deutan_answer": "70",
        "description": "29",
    },
    {
        "id": 4,
        "image": "plate4.png",
        "type": "vanishing",
        "normal_answer": "2",
        "protan_answer": "",
        "deutan_answer": "",
        "description": "2",
    },
    {
        "id": 5,
        "image": "plate5.png",
        "type": "transformation",
        "normal_answer": "3",
        "protan_answer": "5",
        "deutan_answer": "5",
        "description": "3",
    },
    {
        "id": 6,
        "image": "plate6.png",
        "type": "transformation",
        "normal_answer": "15",
        "protan_answer": "17",
        "deutan_answer": "17",
        "description": "15",
    },
    {
        "id": 7,
        "image": "plate7.png",
        "type": "transformation",
        "normal_answer": "74",
        "protan_answer": "21",
        "deutan_answer": "21",
        "description": "74",
    },
    {
        "id": 8,
        "image": "plate8.png",
        "type": "vanishing",
        "normal_answer": "6",
        "protan_answer": "",
        "deutan_answer": "",
        "description": "6",
    },
    {
        "id": 9,
        "image": "plate9.png",
        "type": "vanishing",
        "normal_answer": "45",
        "protan_answer": "",
        "deutan_answer": "",
        "description": "45",
    },
    {
        "id": 10,
        "image": "plate10.png",
        "type": "vanishing",
        "normal_answer": "5",
        "protan_answer": "",
        "deutan_answer": "",
        "description": "5",
    },
    {
        "id": 11,
        "image": "plate11.png",
        "type": "vanishing",
        "normal_answer": "7",
        "protan_answer": "",
        "deutan_answer": "",
        "description": "7",
    },
    {
        "id": 12,
        "image": "plate12.png",
        "type": "vanishing",
        "normal_answer": "16",
        "protan_answer": "",
        "deutan_answer": "",
        "description": "16",
    },
    {
        "id": 13,
        "image": "plate13.png",
        "type": "vanishing",
        "normal_answer": "73",
        "protan_answer": "",
        "deutan_answer": "",
        "description": "73",
    },
    {
        "id": 14,
        "image": "plate14.png",
        "type": "diagnostic",
        "normal_answer": "26",
        "protan_answer": "6",
        "deutan_answer": "2",
        "description": "26",
    },
    {
        "id": 15,
        "image": "plate15.png",
        "type": "diagnostic",
        "normal_answer": "42",
        "protan_answer": "2",
        "deutan_answer": "4",
        "description": "42",
    },
]


def _score_plate(plate: dict, user_answer: str) -> dict:
    """
    Evaluate a single plate response and return per-type scoring points.
    """
    ua = user_answer.strip().lower()
    normal = plate["normal_answer"].strip().lower()
    protan = (plate.get("protan_answer") or "").strip().lower()
    deutan = (plate.get("deutan_answer") or "").strip().lower()
    ptype = plate["type"]
    result = "incorrect"
    normal_point = protan_point = deutan_point = 0
    sees_nothing = ua in ("", "nothing", "none", "0", "x", "-")

    if ptype == "vanishing":
        if ua == normal:
            result = "normal"
            normal_point = 1
        elif protan and deutan and protan == deutan and ua == protan:
            result = "colorblind"
        elif protan and ua == protan:
            result = "protan"
            protan_point = 1
        elif deutan and ua == deutan:
            result = "deutan"
            deutan_point = 1
        elif sees_nothing:
            result = "colorblind"

    elif ptype == "transformation":
        if ua == normal:
            result = "normal"
            normal_point = 1
        elif protan and deutan and protan == deutan and ua == protan:
            result = "colorblind"
        elif protan and ua == protan:
            result = "protan"
            protan_point = 1
        elif deutan and ua == deutan:
            result = "deutan"
            deutan_point = 1

    elif ptype == "hidden":
        if sees_nothing:
            result = "normal"
            normal_point = 1
        elif protan and ua == protan:
            result = "protan"
            protan_point = 1
        elif deutan and ua == deutan:
            result = "deutan"
            deutan_point = 1

    elif ptype == "diagnostic":
        if ua == normal:
            result = "normal"
            normal_point = 1
        elif protan and ua == protan:
            result = "protan"
            protan_point = 1
        elif deutan and ua == deutan:
            result = "deutan"
            deutan_point = 1

    elif ptype == "control":
        if ua == normal:
            result = "normal"
            normal_point = 1

    cb_point = 1 if result in ("protan", "deutan", "colorblind") else 0

    return {
        "normal_point": normal_point,
        "protan_point": protan_point,
        "deutan_point": deutan_point,
        "cb_point": cb_point,
        "result": result,
    }


def build_ishihara_diagnosis(
    normal_score: int,
    protan_score: int,
    deutan_score: int,
    total: int,
    scored_answers: list = None,
) -> str:
    """Produce a clinically responsible screening finding from aggregated plate scores."""
    if total <= 0:
        return "Insufficient data to determine result."

    if scored_answers:
        for ans in scored_answers:
            if ans.get("type") == "control" and ans.get("result") != "normal":
                return "Test Inconclusive (Control Plate #1 Missed — Verify Display & Viewing Conditions)"

    normal_pct = normal_score / total
    cb_score = (
        scored_answers
        and sum(1 for a in scored_answers if a.get("result") == "colorblind")
    ) or 0

    if normal_pct >= 0.90:
        return "Normal Color Vision"

    if normal_pct >= 0.70:
        if protan_score > 0 and protan_score > deutan_score:
            return "Mild Protan Screening Signal (Weak Red Sensitivity)"
        if deutan_score > 0 and deutan_score > protan_score:
            return "Mild Deutan Screening Signal (Weak Green Sensitivity)"
        return "Mild Color Vision Screening Signal (Axis Unclear)"

    protan_dominant = protan_score > deutan_score
    deutan_dominant = deutan_score > protan_score
    protan_pct = protan_score / total
    deutan_pct = deutan_score / total

    if protan_dominant:
        if protan_pct >= 0.20:
            return "Protan Screening Signal (Strong Red-Green Pattern)"
        return "Protan Screening Signal (Moderate Red-Green Pattern)"

    if deutan_dominant:
        if deutan_pct >= 0.20:
            return "Deutan Screening Signal (Strong Red-Green Pattern)"
        return "Deutan Screening Signal (Moderate Red-Green Pattern)"

    if cb_score > 0 or (normal_pct < 0.50):
        return "Red-Green Color Vision Screening Signal (Axis Unclear)"

    return "Possible Color Vision Deficiency (Borderline Result)"


# Farnsworth D-15 — Munsell-calibrated clinical sRGB caps & confusion axes
D15_CAPS = [
    {"id": 0, "label": "Cap 0", "hex": "#3776a1"},
    {"id": 1, "label": "Cap 1", "hex": "#38829b"},
    {"id": 2, "label": "Cap 2", "hex": "#398a90"},
    {"id": 3, "label": "Cap 3", "hex": "#3a9080"},
    {"id": 4, "label": "Cap 4", "hex": "#47926f"},
    {"id": 5, "label": "Cap 5", "hex": "#5e915c"},
    {"id": 6, "label": "Cap 6", "hex": "#7a8d4b"},
    {"id": 7, "label": "Cap 7", "hex": "#948647"},
    {"id": 8, "label": "Cap 8", "hex": "#aa7c4e"},
    {"id": 9, "label": "Cap 9", "hex": "#b8725b"},
    {"id": 10, "label": "Cap 10", "hex": "#be6c6c"},
    {"id": 11, "label": "Cap 11", "hex": "#bb6a7f"},
    {"id": 12, "label": "Cap 12", "hex": "#b16b92"},
    {"id": 13, "label": "Cap 13", "hex": "#9e6fa3"},
    {"id": 14, "label": "Cap 14", "hex": "#8774ad"},
    {"id": 15, "label": "Cap 15", "hex": "#6e78b0"},
]
CORRECT_D15_ORDER = list(range(16))

D15_CONFUSION_AXES = {
    "Protan": (frozenset({1, 2}), frozenset({12, 13})),
    "Deutan": (frozenset({4, 5}), frozenset({10, 11})),
    "Tritan": (frozenset({6, 7}), frozenset({14, 15})),
}


def _step_error(a: int, b: int) -> int:
    return max(0, abs(b - a) - 1)


def _count_crossings(user_order: list) -> dict:
    crossings = {axis: 0 for axis in D15_CONFUSION_AXES}

    for i in range(len(user_order) - 1):
        a = user_order[i]
        b = user_order[i + 1]

        for axis_name, (pole1, pole2) in D15_CONFUSION_AXES.items():
            def near(cap_id, pole):
                return any(abs(cap_id - p) <= 1 for p in pole)

            if (near(a, pole1) and near(b, pole2)) or (
                near(a, pole2) and near(b, pole1)
            ):
                crossings[axis_name] += 1

    return crossings


def score_d15(user_order: list) -> dict:
    """Score a Farnsworth D-15 arrangement."""
    cap_map = {c["id"]: c for c in D15_CAPS}
    total_error = 0
    sequence = []

    for pos, cap_id in enumerate(user_order):
        step_error = 0
        if pos > 0:
            step_error = _step_error(user_order[pos - 1], cap_id)
            total_error += step_error

        sequence.append(
            {
                "position": pos,
                "cap_id": cap_id,
                "hex": cap_map[cap_id]["hex"],
                "step_error": step_error,
            }
        )

    axis_crossings = _count_crossings(user_order)
    total_crossings = sum(axis_crossings.values())

    dominant_axis = None
    if total_crossings > 0:
        dominant_axis = max(axis_crossings, key=axis_crossings.get)
        if axis_crossings[dominant_axis] == 0:
            dominant_axis = None

    return {
        "total_error_score": total_error,
        "crossings": total_crossings,
        "confusion_axis": dominant_axis,
        "axis_crossings": axis_crossings,
        "sequence": sequence,
        "full_order": user_order,
    }


def diagnose_d15(summary: dict) -> str:
    """Produce a non-diagnostic screening finding from the D-15 scoring summary."""
    error = summary.get("total_error_score", 0)
    cross = summary.get("crossings", 0)
    axis = summary.get("confusion_axis")
    ac = summary.get("axis_crossings", {})

    if error == 0 and cross == 0:
        return "Normal Color Vision"

    if error <= 4 and cross == 0:
        return "Near Normal Color Vision (Minor Arrangement Errors)"

    if error >= 16 and cross <= 1:
        return "Test Inconclusive (High Arrangement Error / Possible Reversed Sequence — Please Retest)"

    if cross == 1:
        if axis == "Protan":
            return "Borderline — Possible Mild Protanomaly (Weak Red Sensitivity)"
        if axis == "Deutan":
            return "Borderline — Possible Mild Deuteranomaly (Weak Green Sensitivity)"
        if axis == "Tritan":
            return "Borderline — Possible Mild Tritanomaly (Weak Blue-Yellow Sensitivity)"
        return "Borderline Color Vision — Single Confusion-Axis Crossing Detected"

    if cross == 0 and error > 4:
        return "Significant Arrangement Deviation (Axis Unclear — Retesting Recommended)"

    protan_cross = ac.get("Protan", 0)
    deutan_cross = ac.get("Deutan", 0)
    tritan_cross = ac.get("Tritan", 0)
    severe_thresh = 3

    if axis == "Protan":
        if protan_cross >= severe_thresh:
            return "Severe Protan Screening Signal (Strong Red-Green Axis)"
        return "Moderate Protan Screening Signal (Red-Green Axis)"

    if axis == "Deutan":
        if deutan_cross >= severe_thresh:
            return "Severe Deutan Screening Signal (Strong Red-Green Axis)"
        return "Moderate Deutan Screening Signal (Red-Green Axis)"

    if axis == "Tritan":
        if tritan_cross >= severe_thresh:
            return "Severe Tritan Screening Signal (Strong Blue-Yellow Axis)"
        return "Moderate Tritan Screening Signal (Blue-Yellow Axis)"

    if cross >= 4:
        return "General Color Vision Screening Signal (Multiple Axes)"

    return "Mild Color Vision Screening Signal — Axis Unclear; Retesting Recommended"


# ---- Mosaic Color Test configuration ----
def _build_tiles(group_colors):
    tiles = []
    for gi, colors in enumerate(group_colors):
        for hex_color in colors:
            tiles.append({"color": hex_color, "true_group": gi})
    return tiles


_RG_PLATE_GROUPS = [
    ["#c0392b", "#e74c3c", "#e55039", "#d32f2f", "#f44336", "#b71c1c", "#ef9a9a", "#ef5350", "#c62828"],
    ["#27ae60", "#2ecc71", "#43a047", "#388e3c", "#66bb6a", "#1b5e20", "#a5d6a7", "#4caf50", "#2e7d32"],
    ["#1565c0", "#1976d2", "#1e88e5", "#2196f3", "#42a5f5", "#0d47a1", "#90caf9", "#64b5f6", "#2979ff"],
    ["#6a1b9a", "#7b1fa2", "#8e24aa", "#9c27b0", "#ab47bc", "#4a148c", "#ce93d8", "#ba68c8", "#8e44ad"],
]

_BY_PLATE_GROUPS = [
    ["#1565c0", "#1976d2", "#1e88e5", "#2196f3", "#42a5f5", "#0d47a1", "#90caf9", "#64b5f6", "#2979ff"],
    ["#f9a825", "#f57f17", "#ffb300", "#ffa000", "#ff8f00", "#e65100", "#ffe082", "#ffca28", "#fb8c00"],
    ["#c0392b", "#e74c3c", "#e55039", "#d32f2f", "#f44336", "#b71c1c", "#ef9a9a", "#ef5350", "#c62828"],
    ["#27ae60", "#2ecc71", "#43a047", "#388e3c", "#66bb6a", "#1b5e20", "#a5d6a7", "#4caf50", "#2e7d32"],
]

_CONTROL_PLATE_GROUPS = [
    ["#c0392b", "#e74c3c", "#e55039", "#d32f2f", "#f44336", "#b71c1c", "#ef9a9a", "#ef5350", "#c62828"],
    ["#1565c0", "#1976d2", "#1e88e5", "#2196f3", "#42a5f5", "#0d47a1", "#90caf9", "#64b5f6", "#2979ff"],
    ["#27ae60", "#2ecc71", "#43a047", "#388e3c", "#66bb6a", "#1b5e20", "#a5d6a7", "#4caf50", "#2e7d32"],
    ["#f9a825", "#f57f17", "#ffb300", "#ffa000", "#ff8f00", "#e65100", "#ffe082", "#ffca28", "#fb8c00"],
]

MOSAIC_PLATES = [
    {
        "id": 1,
        "type": "control",
        "tiles": _build_tiles(_CONTROL_PLATE_GROUPS),
        "group_labels": ["Group A", "Group B", "Group C", "Group D"],
        "group_swatches": ["#e74c3c", "#2196f3", "#2ecc71", "#ffb300"],
    },
    {
        "id": 2,
        "type": "rg",
        "tiles": _build_tiles(_RG_PLATE_GROUPS),
        "group_labels": ["Group A", "Group B", "Group C", "Group D"],
        "group_swatches": ["#e74c3c", "#2ecc71", "#2196f3", "#9c27b0"],
    },
    {
        "id": 3,
        "type": "by",
        "tiles": _build_tiles(_BY_PLATE_GROUPS),
        "group_labels": ["Group A", "Group B", "Group C", "Group D"],
        "group_swatches": ["#2196f3", "#ffb300", "#e74c3c", "#2ecc71"],
    },
]


def _score_mosaic_plate(plate: dict, tile_records: list) -> dict:
    """
    Score one mosaic plate strictly from server-side tile ground truth,
    ignoring any client-supplied true_group values.
    """
    color_to_group = {
        t["color"].lower(): t["true_group"] for t in plate["tiles"]
    }
    ptype = plate["type"]

    correct = 0
    rg_errors = 0
    tritan_errors = 0
    unassigned = 0
    total_assigned = 0

    for rec in tile_records:
        color = str(rec.get("color", "")).strip().lower()
        tg = color_to_group[color]
        ag = rec.get("assigned_group", -1)

        if ag == -1:
            unassigned += 1
            continue

        total_assigned += 1
        if ag == tg:
            correct += 1
        else:
            if ptype == "rg" and {tg, ag} == {0, 1}:
                rg_errors += 1
            elif ptype == "by" and {tg, ag} == {0, 1}:
                tritan_errors += 1

    return {
        "correct": correct,
        "total_assigned": total_assigned,
        "rg_errors": rg_errors,
        "tritan_errors": tritan_errors,
        "unassigned": unassigned,
    }


def diagnose_mosaic(summary: dict) -> str:
    """Produce a screening finding from aggregated mosaic scores."""
    ctrl_acc = summary.get("control_accuracy", 1.0)
    if ctrl_acc < 0.5:
        return "Test Inconclusive (Control Plate Accuracy Below Threshold)"

    rg_err = summary.get("total_rg_errors", 0)
    trit_err = summary.get("total_tritan_errors", 0)
    total_tiles = summary.get("total_tiles", 1)

    # Confusion errors only occur between the 2 target confusion groups (half of plate tiles)
    rg_confusion_tiles = max(1, (summary.get("rg_total") or total_tiles) / 2)
    by_confusion_tiles = max(1, (summary.get("by_total") or total_tiles) / 2)

    rg_rate = rg_err / rg_confusion_tiles
    trit_rate = trit_err / by_confusion_tiles

    if rg_rate >= 0.25 and trit_rate >= 0.25:
        return "General Color Vision Screening Signal (Multiple Axes Affected)"
    if rg_rate >= 0.30:
        return "Significant Red-Green Screening Signal (Protan or Deutan)"
    if rg_rate >= 0.15:
        return "Mild Red-Green Screening Signal"
    if trit_rate >= 0.30:
        return "Significant Blue-Yellow Screening Signal (Tritan Axis)"
    if trit_rate >= 0.15:
        return "Mild Blue-Yellow Screening Signal"
    return "Normal Color Vision"


