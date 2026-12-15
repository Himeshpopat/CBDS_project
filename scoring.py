"""Pure screening scoring, Display Readiness, Vingrys & King-Smith D-15, and Unified Profile engine."""

import json
import math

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
    elif test_type == "ishihara":
        tier = "ungraded"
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
        rank = {"normal": 0, "borderline": 1, "mild": 2, "ungraded": 2, "moderate": 3, "severe": 4}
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
            tier_suffix = f" ({est_tier.capitalize()})" if est_tier in {"borderline", "mild", "moderate", "severe"} else ""
            consensus_title = f"Consistent {chosen_axis} Screening Signal{tier_suffix}"
            clinical_explanation = (
                f"Multiple screening modalities independently flagged the {chosen_axis} pathway. "
                "Because online screening tests on uncalibrated displays cannot quantify cone-loss degree, formal clinical testing is required for severity grading."
            )
        else:
            agreement_level = "Partial Agreement" if len(valid_mods) >= 2 else "Single-Test Screening Only"
            chosen_axis = specific_axes[0] if specific_axes else abnormal_axes[0]
            est_tier = _highest_tier(abnormal_mods)
            tier_suffix = f" ({est_tier.capitalize()})" if est_tier in {"borderline", "mild", "moderate", "severe"} else ""
            consensus_title = f"{chosen_axis} Screening Signal{tier_suffix}"
            clinical_explanation = (
                "Available valid screening data suggests reduced color discrimination along the flagged pathway. "
                "Completing all three modalities improves cross-validation."
            )

        # Derive illustrative axis preset (online screening cannot estimate quantitative % severity)
        sim_severity = 100
        if chosen_axis == "Protan":
            sim_axis = "protanopia"
            sim_label = "Protan Axis Preview (Illustrative)"
            sim_note = "Matches the Protan pathway flagged in screening. Online screening cannot measure cone-loss percentages; preview defaults to dichromacy (use the slider to compare strengths via Machado, 2009)."
        elif chosen_axis == "Deutan":
            sim_axis = "deuteranopia"
            sim_label = "Deutan Axis Preview (Illustrative)"
            sim_note = "Matches the Deutan pathway flagged in screening. Online screening cannot measure cone-loss percentages; preview defaults to dichromacy (use the slider to compare strengths via Machado, 2009)."
        elif chosen_axis == "Tritan":
            sim_axis = "tritanopia"
            sim_label = "Tritan Axis Preview (Illustrative)"
            sim_note = "Matches the Tritan pathway flagged in screening. Online screening cannot measure cone-loss percentages; preview defaults to dichromacy (use the slider to compare strengths via Machado, 2009)."
        else:
            sim_axis = "deuteranopia"
            sim_label = "Red-Green Axis Preview (Illustrative)"
            sim_note = "Screening flagged the red-green pathway without separating Protan vs. Deutan; preview illustrates Deuteranopia (Machado, 2009). Adjust the slider to explore perceptual range."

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
    },
    {
        "id": 2,
        "image": "plate2.png",
        "type": "transformation",
        "normal_answer": "8",
        "protan_answer": "3",
        "deutan_answer": "3",
    },
    {
        "id": 3,
        "image": "plate3.png",
        "type": "transformation",
        "normal_answer": "29",
        "protan_answer": "70",
        "deutan_answer": "70",
    },
    {
        "id": 4,
        "image": "plate4.png",
        "type": "vanishing",
        "normal_answer": "2",
        "protan_answer": "",
        "deutan_answer": "",
    },
    {
        "id": 5,
        "image": "plate5.png",
        "type": "transformation",
        "normal_answer": "3",
        "protan_answer": "5",
        "deutan_answer": "5",
    },
    {
        "id": 6,
        "image": "plate6.png",
        "type": "transformation",
        "normal_answer": "15",
        "protan_answer": "17",
        "deutan_answer": "17",
    },
    {
        "id": 7,
        "image": "plate7.png",
        "type": "transformation",
        "normal_answer": "74",
        "protan_answer": "21",
        "deutan_answer": "21",
    },
    {
        "id": 8,
        "image": "plate8.png",
        "type": "vanishing",
        "normal_answer": "6",
        "protan_answer": "",
        "deutan_answer": "",
    },
    {
        "id": 9,
        "image": "plate9.png",
        "type": "vanishing",
        "normal_answer": "45",
        "protan_answer": "",
        "deutan_answer": "",
    },
    {
        "id": 10,
        "image": "plate10.png",
        "type": "vanishing",
        "normal_answer": "5",
        "protan_answer": "",
        "deutan_answer": "",
    },
    {
        "id": 11,
        "image": "plate11.png",
        "type": "vanishing",
        "normal_answer": "7",
        "protan_answer": "",
        "deutan_answer": "",
    },
    {
        "id": 12,
        "image": "plate12.png",
        "type": "vanishing",
        "normal_answer": "16",
        "protan_answer": "",
        "deutan_answer": "",
    },
    {
        "id": 13,
        "image": "plate13.png",
        "type": "vanishing",
        "normal_answer": "73",
        "protan_answer": "",
        "deutan_answer": "",
    },
    {
        "id": 14,
        "image": "plate14.png",
        "type": "diagnostic",
        "normal_answer": "26",
        "protan_answer": "6",
        "deutan_answer": "2",
    },
    {
        "id": 15,
        "image": "plate15.png",
        "type": "diagnostic",
        "normal_answer": "42",
        "protan_answer": "2",
        "deutan_answer": "4",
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
    """
    Produce a screening finding from aggregated plate scores.
    Shortened 10-plate draws support binary pass/refer screening plus Protan/Deutan
    separation only when diagnostic plates separate cleanly — without invented severity tiers.
    """
    if total < 10:
        return "Test Inconclusive (Incomplete Plate Set — Minimum 10 Plates Required)"

    if scored_answers:
        for ans in scored_answers:
            if ans.get("type") == "control" and ans.get("result") != "normal":
                return "Test Inconclusive (Control Plate #1 Missed — Verify Display & Viewing Conditions)"

    normal_pct = normal_score / total
    if normal_pct >= 0.90:
        return "Normal Color Vision"

    if protan_score > deutan_score and protan_score >= 1:
        return "Red-Green Screening Signal (Protan-Leaning Axis)"

    if deutan_score > protan_score and deutan_score >= 1:
        return "Red-Green Screening Signal (Deutan-Leaning Axis)"

    return "Red-Green Color Vision Screening Signal (Axis Unclear)"


# Farnsworth D-15 — double-anchored 14-movable-cap (16-cap total) uncalibrated sRGB web adaptation
# (NOT physical Munsell 5/4 pigment caps; scored via cap-step TES + exact poles + CIE L*u*v* VKS moments)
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


def _srgb_hex_to_luv(hex_color: str) -> tuple[float, float, float]:
    """Convert IEC 61966-2-1 D65 sRGB hex color to CIE L*u*v* coordinates."""
    h = hex_color.lstrip("#")
    r, g, b = (int(h[i : i + 2], 16) / 255.0 for i in (0, 2, 4))
    lr = r / 12.92 if r <= 0.04045 else ((r + 0.055) / 1.055) ** 2.4
    lg = g / 12.92 if g <= 0.04045 else ((g + 0.055) / 1.055) ** 2.4
    lb = b / 12.92 if b <= 0.04045 else ((b + 0.055) / 1.055) ** 2.4
    x = 0.4124564 * lr + 0.3575761 * lg + 0.1804375 * lb
    y = 0.2126729 * lr + 0.7151522 * lg + 0.0721750 * lb
    z = 0.0193339 * lr + 0.1191920 * lg + 0.9503041 * lb
    xn, yn, zn = 0.95047, 1.00000, 1.08883
    denom = x + 15.0 * y + 3.0 * z
    up = (4.0 * x / denom) if denom > 1e-12 else 0.0
    vp = (9.0 * y / denom) if denom > 1e-12 else 0.0
    dn = xn + 15.0 * yn + 3.0 * zn
    un, vn = 4.0 * xn / dn, 9.0 * yn / dn
    yr = y / yn
    l_star = 116.0 * (yr ** (1.0 / 3.0)) - 16.0 if yr > (6.0 / 29.0) ** 3 else ((29.0 / 3.0) ** 3) * yr
    return l_star, 13.0 * l_star * (up - un), 13.0 * l_star * (vp - vn)


_D15_LUV = [_srgb_hex_to_luv(cap["hex"]) for cap in D15_CAPS]


def _vks_moments_raw(order: list[int]) -> tuple[float, float, float]:
    """Compute Vingrys & King-Smith (1988) major/minor radii and confusion angle (degrees)."""
    dus, dvs = [], []
    for i in range(len(order) - 1):
        _, u1, v1 = _D15_LUV[order[i]]
        _, u2, v2 = _D15_LUV[order[i + 1]]
        dus.append(u2 - u1)
        dvs.append(v2 - v1)
    n = len(dus)
    if n == 0:
        return 0.0, 0.0, 0.0
    su2 = sum(du * du for du in dus)
    sv2 = sum(dv * dv for dv in dvs)
    suv = sum(du * dv for du, dv in zip(dus, dvs))
    angle = math.degrees(0.5 * math.atan2(2.0 * suv, su2 - sv2))
    tmp = math.hypot(su2 - sv2, 2.0 * suv)
    rmaj = math.sqrt(0.5 * (su2 + sv2 + tmp) / n)
    rmin = math.sqrt(max(0.0, 0.5 * (su2 + sv2 - tmp)) / n)
    return rmaj, rmin, angle


_D15_IDEAL_MAJ = _vks_moments_raw(CORRECT_D15_ORDER)[0]


def _count_crossings(user_order: list) -> dict:
    """Count transitions bridging exact opposite confusion poles (no overlapping +/-1 tolerance)."""
    crossings = {axis: 0 for axis in D15_CONFUSION_AXES}

    for i in range(len(user_order) - 1):
        a = user_order[i]
        b = user_order[i + 1]

        for axis_name, (pole1, pole2) in D15_CONFUSION_AXES.items():
            if (a in pole1 and b in pole2) or (a in pole2 and b in pole1):
                crossings[axis_name] += 1

    return crossings


def score_d15(user_order: list) -> dict:
    """Score a Farnsworth D-15 arrangement with step TES, exact crossings, and VKS moments."""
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

    rmaj, rmin, vks_angle = _vks_moments_raw(user_order)
    c_index = round(rmaj / _D15_IDEAL_MAJ, 2) if _D15_IDEAL_MAJ > 0 else 1.0
    s_index = round(rmaj / rmin if rmin > 1e-9 else 99.0, 2)

    dominant_axis = None
    if c_index >= 1.50 and s_index >= 1.85:
        if abs(vks_angle) >= 50.0:
            dominant_axis = "Tritan"
        elif vks_angle >= -6.5:
            dominant_axis = "Protan"
        else:
            dominant_axis = "Deutan"
    elif total_crossings > 0:
        best_axis = max(axis_crossings, key=axis_crossings.get)
        if axis_crossings[best_axis] > 0:
            dominant_axis = best_axis

    return {
        "total_error_score": total_error,
        "crossings": total_crossings,
        "confusion_axis": dominant_axis,
        "axis_crossings": axis_crossings,
        "c_index": c_index,
        "s_index": s_index,
        "confusion_angle": round(vks_angle, 1),
        "sequence": sequence,
        "full_order": user_order,
    }


def diagnose_d15(summary: dict) -> str:
    """Produce a non-diagnostic screening finding using VKS scatter gating and crossing analysis."""
    error = summary.get("total_error_score", 0)
    cross = summary.get("crossings", 0)
    axis = summary.get("confusion_axis")
    ac = summary.get("axis_crossings", {})
    has_vks = "s_index" in summary and "c_index" in summary
    c_index = summary.get("c_index", 1.0)
    s_index = summary.get("s_index", 2.0)

    if error == 0 and cross == 0:
        return "Normal Color Vision"

    if error <= 4 and cross == 0 and (not has_vks or c_index < 1.50):
        return "Near Normal Color Vision (Minor Arrangement Errors)"

    if has_vks:
        if (c_index >= 1.50 or error >= 12) and s_index < 1.85:
            return "Test Inconclusive (High Scatter / Non-Selective or Reversed Pattern — Please Retest)"
        if c_index >= 2.20 and cross == 0:
            return "Test Inconclusive (Unpatterned Large Deviation — Please Retest)"
        min_axis_cross = 1 if axis == "Tritan" else 2
        if c_index >= 3.00 and (s_index < 2.15 or ac.get(axis, 0) < min_axis_cross):
            return "Test Inconclusive (High Scatter / Unpatterned Severe Deviation — Please Retest)"
        if s_index >= 1.85 and c_index >= 1.60 and axis in {"Protan", "Deutan", "Tritan"}:
            if c_index >= 2.50 or ac.get(axis, 0) >= 3:
                family = "Blue-Yellow" if axis == "Tritan" else "Red-Green"
                return f"Severe {axis} Screening Signal (Strong {family} Axis)"
            family = "Blue-Yellow" if axis == "Tritan" else "Red-Green"
            return f"Moderate {axis} Screening Signal ({family} Axis)"
    elif error >= 16 and cross <= 1:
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


# Confusion-axis sRGB heuristic groups derived via Machado (2009) linear-sRGB LMS projection
# (Experimental unvalidated screening heuristic without clinical norms)
_RG_PLATE_GROUPS = [
    ["#aa746c", "#ad8866", "#b08071", "#b47d72", "#a48866", "#a78860", "#a97c70", "#b0836d", "#ac8963"],
    ["#658a6b", "#639c65", "#729370", "#818f71", "#5a9a65", "#76965f", "#5d916f", "#599a6b", "#7a9862"],
    ["#276fca", "#2774cc", "#2779ce", "#357dd1", "#3f81d3", "#4885d5", "#5089d7", "#578dd9", "#5d90db"],
    ["#9527bc", "#982cbe", "#9b38c0", "#9f42c3", "#a24bc5", "#a552c8", "#a859ca", "#ab5fcc", "#ad65ce"],
]

_BY_PLATE_GROUPS = [
    ["#9297b0", "#917ca7", "#a78bad", "#a599b9", "#99a5ba", "#95709b", "#99769f", "#a392b4", "#9e8aaa"],
    ["#86ab76", "#9b8f70", "#8b9e6b", "#a58f8a", "#949b83", "#98a291", "#ae8a6a", "#89a787", "#8ea178"],
    ["#d72738", "#d92742", "#db304b", "#dd3c52", "#df4559", "#e14d5f", "#e35565", "#e55b6a", "#e7616f"],
    ["#27ba59", "#35bc5f", "#3fbf65", "#48c16a", "#50c46f", "#57c674", "#5dc879", "#63cb7d", "#69cd81"],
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
        "group_swatches": ["#aa746c", "#658a6b", "#3f81d3", "#a24bc5"],
    },
    {
        "id": 3,
        "type": "by",
        "tiles": _build_tiles(_BY_PLATE_GROUPS),
        "group_labels": ["Group A", "Group B", "Group C", "Group D"],
        "group_swatches": ["#9e8aaa", "#949b83", "#df4559", "#50c46f"],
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

    if "rg_assigned" in summary and "by_assigned" in summary:
        rg_tot = summary.get("rg_total") or 0
        by_tot = summary.get("by_total") or 0
        if (rg_tot > 0 and summary.get("rg_assigned", 0) < rg_tot * 0.5) or (
            by_tot > 0 and summary.get("by_assigned", 0) < by_tot * 0.5
        ):
            return "Test Inconclusive (Incomplete Axis Grouping — Please Complete All Rounds)"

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

    overall_acc = summary.get("overall_accuracy")
    if overall_acc is None and "total_correct" in summary and total_tiles > 0:
        overall_acc = summary["total_correct"] / total_tiles
    if overall_acc is not None and overall_acc < 0.75:
        return "Test Inconclusive (Low Overall Grouping Accuracy — Please Retest)"
    return "Normal Color Vision"


