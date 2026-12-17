"""In-memory ReportLab color vision screening PDF report generator."""

import io

_PDF_FILENAMES = {
    "ishihara": "Ishihara_Test_Report.pdf",
    "d15": "Farnsworth_D15_Test_Report.pdf",
    "mosaic": "Mosaic_Test_Report.pdf",
    "unified": "Unified_Color_Vision_Screening_Report.pdf",
}


def _resolve_pdf_filename(report: dict, fallback: str) -> str:
    kind = str(report.get("kind", "")).strip().lower()
    return _PDF_FILENAMES.get(kind, fallback)



def _escape_pdf_text(value: object) -> str:
    """Escape XML special characters before passing text to ReportLab Paragraph."""
    return (
        str(value)
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )


def build_pdf_buffer(report: dict, user_info: dict | None = None) -> io.BytesIO:
    """Render a structured color vision screening PDF report into an in-memory BytesIO buffer."""
    from reportlab.lib import colors
    from reportlab.lib.enums import TA_JUSTIFY
    from reportlab.lib.pagesizes import letter
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import inch
    from reportlab.platypus import (
        Paragraph,
        SimpleDocTemplate,
        Spacer,
        Table,
        TableStyle,
    )

    NAVY = colors.HexColor("#162a38")
    SLATE_HEADER = colors.HexColor("#203a43")
    SLATE_TINT = colors.HexColor("#eef3f6")
    ROW_ALT = colors.HexColor("#f7fafc")
    BORDER = colors.HexColor("#cbd5e1")
    TEXT_DARK = colors.HexColor("#0f172a")
    TEXT_MUTED = colors.HexColor("#475569")
    GREEN_TEXT = colors.HexColor("#1b5e20")
    RED_TEXT = colors.HexColor("#b71c1c")

    buffer = io.BytesIO()
    doc = SimpleDocTemplate(
        buffer,
        pagesize=letter,
        rightMargin=0.75 * inch,
        leftMargin=0.75 * inch,
        topMargin=0.65 * inch,
        bottomMargin=0.72 * inch,
    )

    def _draw_page_chrome(canvas, doc_obj):
        canvas.saveState()
        w, h = letter
        canvas.setFillColor(NAVY)
        canvas.rect(0, h - 8, w, 8, stroke=0, fill=1)
        canvas.setStrokeColor(BORDER)
        canvas.setLineWidth(0.6)
        canvas.line(0.75 * inch, 0.55 * inch, w - 0.75 * inch, 0.55 * inch)
        canvas.setFont("Helvetica", 8.5)
        canvas.setFillColor(TEXT_MUTED)
        canvas.drawString(
            0.75 * inch,
            0.38 * inch,
            "Color Vision Deficiency Detector  |  Color Vision Screening Summary",
        )
        canvas.drawRightString(
            w - 0.75 * inch,
            0.38 * inch,
            f"Page {doc_obj.page}",
        )
        canvas.restoreState()

    styles = getSampleStyleSheet()
    banner_title = ParagraphStyle(
        "BannerTitle",
        parent=styles["Title"],
        fontName="Helvetica-Bold",
        fontSize=16,
        leading=20,
        textColor=colors.white,
        spaceAfter=2,
    )
    banner_sub = ParagraphStyle(
        "BannerSub",
        parent=styles["Normal"],
        fontName="Helvetica",
        fontSize=10.5,
        leading=14,
        textColor=colors.HexColor("#cbd5e1"),
    )
    banner_meta = ParagraphStyle(
        "BannerMeta",
        parent=styles["Normal"],
        fontName="Helvetica",
        fontSize=9.5,
        leading=13,
        alignment=2,
        textColor=colors.HexColor("#e2e8f0"),
    )
    heading_style = ParagraphStyle(
        "SectionHeading",
        parent=styles["Heading2"],
        fontName="Helvetica-Bold",
        fontSize=12,
        leading=15,
        spaceBefore=12,
        spaceAfter=6,
        textColor=NAVY,
    )
    diag_label_style = ParagraphStyle(
        "DiagLabel",
        parent=styles["Normal"],
        fontName="Helvetica-Bold",
        fontSize=9,
        textColor=TEXT_MUTED,
        spaceAfter=2,
    )
    diag_value_style = ParagraphStyle(
        "DiagValue",
        parent=styles["Normal"],
        fontName="Helvetica-Bold",
        fontSize=13,
        leading=17,
        textColor=TEXT_DARK,
    )
    advisory_style = ParagraphStyle(
        "Advisory",
        parent=styles["Normal"],
        fontName="Helvetica",
        fontSize=8.8,
        leading=12.5,
        textColor=TEXT_MUTED,
    )
    justified_style = ParagraphStyle(
        "Justified",
        parent=advisory_style,
        alignment=TA_JUSTIFY,
    )

    story = []
    safe_test_name = _escape_pdf_text(report.get("test_name", "Color Vision Screening"))
    timestamp = _escape_pdf_text(report.get("timestamp", "-"))
    diagnosis = str(report.get("diagnosis", "-"))
    kind = report.get("kind", "")

    # ── Letterhead Banner (7.0 in) ───────────────────────────────────────────
    header_table = Table(
        [
            [
                [
                    Paragraph("COLOR VISION DEFICIENCY DETECTOR", banner_title),
                    Paragraph(f"Preliminary Screening Report — {safe_test_name}", banner_sub),
                ],
                Paragraph(f"<b>Screened On</b><br/>{timestamp}", banner_meta),
            ]
        ],
        colWidths=[4.8 * inch, 2.2 * inch],
    )
    header_table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, -1), NAVY),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("TOPPADDING", (0, 0), (-1, -1), 14),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 14),
                ("LEFTPADDING", (0, 0), (-1, -1), 16),
                ("RIGHTPADDING", (0, 0), (-1, -1), 16),
            ]
        )
    )
    story.append(header_table)
    story.append(Spacer(1, 14))

    # ── Patient Information Grid (7.0 in) ────────────────────────────────────
    if user_info:
            story.append(Paragraph("PATIENT INFORMATION", heading_style))
            patient_data = [
                [
                    "Full Name",
                    Paragraph(_escape_pdf_text(str(user_info["name"] or "-")), advisory_style),
                    "Username",
                    Paragraph(_escape_pdf_text(str(user_info["username"] or "-")), advisory_style),
                ],
                [
                    "Email",
                    Paragraph(_escape_pdf_text(str(user_info["email"] or "-")), advisory_style),
                    "Age / Gender",
                    f"{user_info['age'] if user_info['age'] else '-'} / {user_info['gender'] or '-'}",
                ],
            ]
            patient_table = Table(
                patient_data, colWidths=[1.2 * inch, 2.3 * inch, 1.2 * inch, 2.3 * inch]
            )
            patient_table.setStyle(
                TableStyle(
                    [
                        ("BACKGROUND", (0, 0), (0, -1), SLATE_TINT),
                        ("BACKGROUND", (2, 0), (2, -1), SLATE_TINT),
                        ("FONTNAME", (0, 0), (0, -1), "Helvetica-Bold"),
                        ("FONTNAME", (2, 0), (2, -1), "Helvetica-Bold"),
                        ("FONTSIZE", (0, 0), (-1, -1), 9.5),
                        ("TEXTCOLOR", (0, 0), (-1, -1), TEXT_DARK),
                        ("GRID", (0, 0), (-1, -1), 0.5, BORDER),
                        ("TOPPADDING", (0, 0), (-1, -1), 6),
                        ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
                        ("LEFTPADDING", (0, 0), (-1, -1), 8),
                    ]
                )
            )
            story.append(patient_table)
            story.append(Spacer(1, 10))

    # ── Clinical Diagnosis Callout (7.0 in) ──────────────────────────────────
    diag_lower = diagnosis.lower()
    if "normal" in diag_lower and "near" not in diag_lower:
        diag_bg = colors.HexColor("#edf7ed")
        diag_accent = GREEN_TEXT
    elif "mild" in diag_lower or "borderline" in diag_lower or "near" in diag_lower:
        diag_bg = colors.HexColor("#fff8e1")
        diag_accent = colors.HexColor("#b26a00")
    else:
        diag_bg = colors.HexColor("#fdecea")
        diag_accent = RED_TEXT

    diag_box = Table(
        [
            [
                [
                    Paragraph("PRELIMINARY SCREENING FINDING", diag_label_style),
                    Paragraph(_escape_pdf_text(diagnosis), diag_value_style),
                ]
            ]
        ],
        colWidths=[7.0 * inch],
    )
    diag_box.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, -1), diag_bg),
                ("LINEBEFORE", (0, 0), (0, -1), 4.5, diag_accent),
                ("BOX", (0, 0), (-1, -1), 0.5, BORDER),
                ("TOPPADDING", (0, 0), (-1, -1), 10),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 10),
                ("LEFTPADDING", (0, 0), (-1, -1), 14),
                ("RIGHTPADDING", (0, 0), (-1, -1), 14),
            ]
        )
    )
    story.append(diag_box)
    story.append(Spacer(1, 8))

    dr = report.get("display_readiness")
    if isinstance(dr, dict):
        dr_status = _escape_pdf_text(dr.get("status", "Unverified"))
        dr_detail = (
            f"Contrast steps: {'Confirmed' if dr.get('contrast_ok') else 'Not confirmed'}  |  "
            f"Warm filters off: {'Yes' if dr.get('filters_off') else 'No'}  |  "
            f"Lighting OK: {'Yes' if dr.get('lighting_ok') else 'No'}"
            if dr.get("checked")
            else "Pre-test viewing check was skipped; uncalibrated displays may shift results."
        )
        dr_table = Table(
            [
                [
                    Paragraph(f"<b>Display Readiness:</b> {dr_status}", advisory_style),
                    Paragraph(_escape_pdf_text(dr_detail), advisory_style),
                ]
            ],
            colWidths=[2.35 * inch, 4.65 * inch],
        )
        dr_table.setStyle(
            TableStyle(
                [
                    ("BACKGROUND", (0, 0), (-1, -1), SLATE_TINT),
                    ("BOX", (0, 0), (-1, -1), 0.5, BORDER),
                    ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                    ("TOPPADDING", (0, 0), (-1, -1), 6),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
                    ("LEFTPADDING", (0, 0), (-1, -1), 8),
                    ("RIGHTPADDING", (0, 0), (-1, -1), 8),
                ]
            )
        )
        story.append(dr_table)
        story.append(Spacer(1, 10))
    else:
        story.append(Spacer(1, 4))

    def _style_data_table(tbl, center_from_col=1, font_size=9.5, extra=None):
        cmds = [
            ("BACKGROUND", (0, 0), (-1, 0), SLATE_HEADER),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
            ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
            ("FONTSIZE", (0, 0), (-1, -1), font_size),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, ROW_ALT]),
            ("GRID", (0, 0), (-1, -1), 0.5, BORDER),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ("ALIGN", (0, 0), (-1, 0), "CENTER"),
            ("ALIGN", (0, 0), (0, -1), "LEFT"),
            ("TOPPADDING", (0, 0), (-1, -1), 6),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
            ("LEFTPADDING", (0, 0), (-1, -1), 8),
            ("RIGHTPADDING", (0, 0), (-1, -1), 8),
        ]
        if center_from_col is not None:
            cmds.append(("ALIGN", (center_from_col, 1), (-1, -1), "CENTER"))
        if extra:
            cmds.extend(extra)
        tbl.setStyle(TableStyle(cmds))

    if kind == "d15":
        summary = report.get("summary", {})
        story.append(Paragraph("FARNSWORTH D-15 SCORE SUMMARY", heading_style))
        score_data = [
            ["Metric", "Measured Value"],
            ["Total Error Score (0 = perfect)", str(summary.get("total_error_score", 0))],
            ["Total Confusion Axis Crossings", str(summary.get("crossings", 0))],
            ["Detected Confusion Axis", str(summary.get("confusion_axis") or "None")],
            ["C-Index (Confusion Severity)", str(summary.get("c_index", "-"))],
            ["S-Index (Selectivity / Scatter)", str(summary.get("s_index", "-"))],
            ["Confusion Angle (deg)", str(summary.get("confusion_angle", "-"))],
        ]
        for axis_name, cnt in summary.get("axis_crossings", {}).items():
            score_data.append([f"{axis_name} Axis Crossings", str(cnt)])

        score_table = Table(score_data, colWidths=[4.2 * inch, 2.8 * inch])
        _style_data_table(score_table, center_from_col=1, font_size=10)
        story.append(score_table)
        story.append(Spacer(1, 10))

        story.append(Paragraph("CAP ARRANGEMENT SEQUENCE", heading_style))
        seq = summary.get("sequence", [])
        q_data = [["Position", "Cap ID", "Cap Color", "Step Error"]]
        swatch_cmds = []
        for idx, item in enumerate(seq):
            err_val = item.get("step_error", 0)
            hex_code = str(item.get("hex", "#ffffff"))
            q_data.append(
                [
                    f"Pos {item.get('position', idx)}",
                    f"Cap {item.get('cap_id', '')}",
                    "",
                    "0 (Optimal)" if err_val == 0 else f"+{err_val}",
                ]
            )
            swatch_cmds.append(
                ("BACKGROUND", (2, idx + 1), (2, idx + 1), colors.HexColor(hex_code))
            )
            swatch_cmds.append(
                (
                    "TEXTCOLOR",
                    (3, idx + 1),
                    (3, idx + 1),
                    GREEN_TEXT if err_val == 0 else RED_TEXT,
                )
            )
            swatch_cmds.append(("FONTNAME", (3, idx + 1), (3, idx + 1), "Helvetica-Bold"))

        q_table = Table(
            q_data, colWidths=[1.6 * inch, 1.8 * inch, 1.6 * inch, 2.0 * inch]
        )
        _style_data_table(q_table, center_from_col=0, font_size=9.5, extra=swatch_cmds)
        story.append(q_table)

    elif kind == "ishihara":
        details = report.get("details", {})
        total_q = details.get("total_questions", 0)
        correct = details.get("normal_score", details.get("correct_count", 0))
        percentage = details.get("percentage", 0)

        story.append(Paragraph("ISHIHARA SCORE SUMMARY", heading_style))
        score_data = [
            ["Metric", "Measured Value"],
            ["Plates Screened", str(total_q)],
            ["Normal Responses", f"{correct} / {total_q} ({percentage}%)"],
            ["Protan-Specific Matches", str(details.get("protan_score", 0))],
            ["Deutan-Specific Matches", str(details.get("deutan_score", 0))],
        ]
        score_table = Table(score_data, colWidths=[4.2 * inch, 2.8 * inch])
        _style_data_table(score_table, center_from_col=1, font_size=10)
        story.append(score_table)
        story.append(Spacer(1, 10))

        answers = details.get("answers", [])
        if answers:
            story.append(Paragraph("PLATE-BY-PLATE BREAKDOWN", heading_style))
            a_data = [["Plate", "Patient Response", "Expected (Normal)", "Status"]]
            result_colors = []
            for idx, a in enumerate(answers):
                is_right = a.get("result", "") == "normal"
                pid = a.get("plateId", idx + 1)
                a_data.append(
                    [
                        f"Plate #{pid} ({a.get('question', '')})",
                        str(a.get("userAnswer", "") or "—"),
                        str(a.get("correctAnswer", "")),
                        "Correct" if is_right else "Incorrect",
                    ]
                )
                result_colors.append(
                    (
                        "TEXTCOLOR",
                        (3, idx + 1),
                        (3, idx + 1),
                        GREEN_TEXT if is_right else RED_TEXT,
                    )
                )
                result_colors.append(("FONTNAME", (3, idx + 1), (3, idx + 1), "Helvetica-Bold"))

            a_table = Table(
                a_data, colWidths=[2.1 * inch, 1.6 * inch, 1.7 * inch, 1.6 * inch]
            )
            _style_data_table(a_table, center_from_col=1, font_size=9.5, extra=result_colors)
            story.append(a_table)

    elif kind == "mosaic":
        summary = report.get("summary", {})
        story.append(Paragraph("MOSAIC COLOR TEST SUMMARY", heading_style))

        total_tiles = summary.get("total_tiles", summary.get("total", 0))
        total_correct = summary.get("total_correct", summary.get("correct", 0))
        rg_correct = summary.get("rg_correct", 0)
        rg_total = summary.get("rg_total", 0)
        by_correct = summary.get("by_correct", 0)
        by_total = summary.get("by_total", 0)
        rg_errors = summary.get("total_rg_errors", 0)
        trit_errors = summary.get("total_tritan_errors", 0)
        ctrl_acc = summary.get("control_accuracy", 1.0)

        score_data = [
            ["Metric", "Measured Value"],
            ["Overall Tiles Correctly Grouped", f"{total_correct} / {total_tiles}"],
            ["Red-Green Confusion Plate", f"{rg_correct} / {rg_total}"],
            ["Blue-Yellow Confusion Plate", f"{by_correct} / {by_total}"],
            ["Red-Green Axis Confusions", str(rg_errors)],
            ["Blue-Yellow Axis Confusions", str(trit_errors)],
            ["Control Plate Accuracy", f"{round(ctrl_acc * 100)}%"],
        ]
        score_table = Table(score_data, colWidths=[4.2 * inch, 2.8 * inch])
        _style_data_table(score_table, center_from_col=1, font_size=10)
        story.append(score_table)
        story.append(Spacer(1, 10))

        details = report.get("details", [])
        if details:
            story.append(Paragraph("ROUND-BY-ROUND BREAKDOWN", heading_style))
            a_data = [
                ["Round", "Plate Type", "Tiles Correct", "RG Errors", "BY Errors", "Unassigned"]
            ]
            row_styles = []
            for idx, item in enumerate(details):
                tot = item.get("total_assigned", 0) + item.get("unassigned", 0)
                corr = item.get("correct", 0)
                a_data.append(
                    [
                        f"Round {item.get('id', idx + 1)}",
                        str(item.get("label", item.get("type", ""))),
                        f"{corr} / {tot}",
                        str(item.get("rg_errors", 0)),
                        str(item.get("tritan_errors", 0)),
                        str(item.get("unassigned", 0)),
                    ]
                )
                row_styles.append(
                    (
                        "TEXTCOLOR",
                        (2, idx + 1),
                        (2, idx + 1),
                        GREEN_TEXT if item.get("is_correct") else RED_TEXT,
                    )
                )
                row_styles.append(("FONTNAME", (2, idx + 1), (2, idx + 1), "Helvetica-Bold"))

            a_table = Table(
                a_data,
                colWidths=[0.9 * inch, 1.8 * inch, 1.2 * inch, 1.0 * inch, 1.0 * inch, 1.1 * inch],
            )
            _style_data_table(a_table, center_from_col=2, font_size=9.5, extra=row_styles)
            story.append(a_table)

    elif kind == "unified":
        prof = report.get("profile", {})
        story.append(Paragraph("CROSS-TEST SYNTHESIS &amp; AGREEMENT", heading_style))
        synth_rows = [
            ["Agreement Level", str(prof.get("agreement_level", "-"))],
            ["Modalities Completed", f"{prof.get('completed_count', 0)} / 3"],
            ["Valid Modalities", f"{prof.get('valid_count', 0)} / {prof.get('completed_count', 0)}"],
            ["Screening Summary", Paragraph(_escape_pdf_text(prof.get("clinical_explanation", "")), justified_style)],
        ]
        if prof.get("missing_tests"):
            synth_rows.append(["Remaining Modalities", ", ".join(prof["missing_tests"])])
        synth_table = Table(synth_rows, colWidths=[2.0 * inch, 5.0 * inch])
        _style_data_table(synth_table, center_from_col=None, font_size=9.5)
        story.append(synth_table)
        story.append(Spacer(1, 12))

        mods = prof.get("modalities", {})
        if mods:
            story.append(Paragraph("MODALITY BREAKDOWN (LATEST PER TEST)", heading_style))
            m_data = [["Test Modality", "Score", "Screening Finding", "Display Check", "Screened On"]]
            for key in ("ishihara", "d15", "mosaic"):
                m = mods.get(key)
                if not m:
                    continue
                m_rd = m.get("readiness") or {}
                m_data.append(
                    [
                        str(m.get("label", key.title())),
                        f"{m.get('score', '-')} / {m.get('total', '-')}",
                        Paragraph(_escape_pdf_text(m.get("diagnosis", "-")), advisory_style),
                        str(m_rd.get("status", "Unverified")).split(" ")[0],
                        str(m.get("timestamp", "-")).split(" ")[0],
                    ]
                )
            m_table = Table(
                m_data,
                colWidths=[1.3 * inch, 0.85 * inch, 2.7 * inch, 1.05 * inch, 1.1 * inch],
            )
            _style_data_table(m_table, center_from_col=1, font_size=9.0)
            story.append(m_table)

    story.append(Spacer(1, 16))
    advisory_table = Table(
        [
            [
                Paragraph(
                    "<b>Screening Limitations &amp; Disclaimer:</b> This automated screening report is "
                    "generated for preliminary awareness and educational review only. Consumer sRGB "
                    "displays are uncalibrated; Ishihara uses a 10-plate pass/refer draw of "
                    "mixed-resolution educational reproductions without severity grading, D-15 uses "
                    "an uncalibrated double-anchored 14-movable-cap adaptation (not Munsell 5/4 caps) "
                    "analyzed with step error and Vingrys &amp; King-Smith (1988) selectivity moments, "
                    "and Mosaic is an experimental unvalidated heuristic with no published clinical norms. "
                    "Screen brightness, ambient lighting, and display calibration influence results. "
                    "This report is not a medical diagnosis; for formal clinical evaluation or occupational "
                    "certification, consult a licensed optometrist or ophthalmologist.",
                    justified_style,
                )
            ]
        ],
        colWidths=[7.0 * inch],
    )
    advisory_table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, -1), ROW_ALT),
                ("BOX", (0, 0), (-1, -1), 0.5, BORDER),
                ("TOPPADDING", (0, 0), (-1, -1), 8),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 8),
                ("LEFTPADDING", (0, 0), (-1, -1), 10),
                ("RIGHTPADDING", (0, 0), (-1, -1), 10),
            ]
        )
    )
    story.append(advisory_table)

    doc.build(story, onFirstPage=_draw_page_chrome, onLaterPages=_draw_page_chrome)
    buffer.seek(0)
    return buffer

