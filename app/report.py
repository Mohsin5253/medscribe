"""Render the medical report format as PDF or Markdown."""

from __future__ import annotations

import json
import re
import unicodedata
from datetime import datetime
from io import BytesIO
from pathlib import Path
from xml.sax.saxutils import escape
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from reportlab.lib import colors
from reportlab.lib.enums import TA_RIGHT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (
    BaseDocTemplate,
    Frame,
    PageTemplate,
    Paragraph,
    Spacer,
    Table,
    TableStyle,
)

from .schemas import NOT_MENTIONED, ClinicalSummary, ClinicProfile, SessionOut

FORMAT = json.loads((Path(__file__).resolve().parent.parent / "static" / "report-format.json").read_text())

FONT_DIR = Path(__file__).resolve().parent / "fonts"
pdfmetrics.registerFont(TTFont("NotoSans", str(FONT_DIR / "NotoSans-Regular.ttf")))
pdfmetrics.registerFont(TTFont("NotoSans-Bold", str(FONT_DIR / "NotoSans-Bold.ttf")))
pdfmetrics.registerFontFamily("NotoSans", normal="NotoSans", bold="NotoSans-Bold", italic="NotoSans",
                              boldItalic="NotoSans-Bold")

BRAND = colors.HexColor("#0f766e")
INK = colors.HexColor("#17212b")
MUTED = colors.HexColor("#5f6b76")
LINE = colors.HexColor("#d8dee3")
SOFT = colors.HexColor("#f3f7f7")
DANGER = colors.HexColor("#b42318")
DANGER_BG = colors.HexColor("#fdecea")
WARN = colors.HexColor("#8a5a00")
WARN_BG = colors.HexColor("#fff4dc")
OK_BG = colors.HexColor("#e6f4f1")

PAGE_W, PAGE_H = A4
MARGIN = 14 * mm

S = {
    "clinic": ParagraphStyle("clinic", fontName="NotoSans-Bold", fontSize=15, leading=18, textColor=BRAND),
    "letterhead": ParagraphStyle("letterhead", fontName="NotoSans", fontSize=8.5, leading=11.5, textColor=MUTED),
    "doctor": ParagraphStyle("doctor", fontName="NotoSans-Bold", fontSize=10.5, leading=13, textColor=INK,
                             alignment=TA_RIGHT),
    "doctor_sub": ParagraphStyle("doctor_sub", fontName="NotoSans", fontSize=8.5, leading=11.5, textColor=MUTED,
                                 alignment=TA_RIGHT),
    "title": ParagraphStyle("title", fontName="NotoSans-Bold", fontSize=13, leading=16, textColor=INK),
    "label": ParagraphStyle("label", fontName="NotoSans", fontSize=7.5, leading=9.5, textColor=MUTED),
    "value": ParagraphStyle("value", fontName="NotoSans-Bold", fontSize=10, leading=13, textColor=INK),
    "h": ParagraphStyle("h", fontName="NotoSans-Bold", fontSize=8.5, leading=11, textColor=BRAND, spaceBefore=6,
                        spaceAfter=3, keepWithNext=True),
    "body": ParagraphStyle("body", fontName="NotoSans", fontSize=10, leading=13.5, textColor=INK),
    "muted": ParagraphStyle("muted", fontName="NotoSans", fontSize=10, leading=13.5, textColor=MUTED),
    "cell": ParagraphStyle("cell", fontName="NotoSans", fontSize=9.5, leading=12, textColor=INK),
    "cell_b": ParagraphStyle("cell_b", fontName="NotoSans-Bold", fontSize=9.5, leading=12, textColor=INK),
    "th": ParagraphStyle("th", fontName="NotoSans-Bold", fontSize=8, leading=10, textColor=MUTED),
    "pill": ParagraphStyle("pill", fontName="NotoSans-Bold", fontSize=8, leading=10, alignment=TA_RIGHT),
    "small": ParagraphStyle("small", fontName="NotoSans", fontSize=8, leading=10.5, textColor=MUTED),
    "alert": ParagraphStyle("alert", fontName="NotoSans", fontSize=10, leading=13.5, textColor=DANGER),
    "alert_h": ParagraphStyle("alert_h", fontName="NotoSans-Bold", fontSize=9, leading=12, textColor=DANGER),
    "info_h": ParagraphStyle("info_h", fontName="NotoSans-Bold", fontSize=8.5, leading=11, spaceAfter=3,
                             textColor=colors.HexColor("#1d4ed8")),
    "info": ParagraphStyle("info", fontName="NotoSans", fontSize=8.5, leading=11.5,
                           textColor=colors.HexColor("#1e3a8a")),
}


def _p(text: str, style: str = "body") -> Paragraph:
    return Paragraph(escape(text or "").replace("\n", "<br/>"), S[style])


def _missing(value: str) -> bool:
    return not value.strip() or value.strip().lower() == NOT_MENTIONED.lower()



def _patient_name(session: SessionOut) -> str:
    captured = session.summary.patient_name if session.summary else ""
    return session.patient.name or ("" if _missing(captured) else captured)

def report_filename(session: SessionOut) -> str:
    """"Mohsin_Ismail_Sidhpurwala_2026-11-23.pdf": the patient's name, then the visit date."""
    day = session.created_at[:10]
    name = unicodedata.normalize("NFKD", _patient_name(session)).encode("ascii", "ignore").decode()
    name = re.sub(r"[^A-Za-z0-9]+", "_", name).strip("_")[:80]
    return f"{name}_{day}.pdf" if name else f"MedScribe_report_{day}_{session.id[:8]}.pdf"


def _visit_time(created_at: str, tz: str = "UTC") -> str:
    try:
        when = datetime.fromisoformat(created_at)
    except ValueError:
        return created_at
    local = when.astimezone(_clinic_zone(tz))
    return local.strftime("%d %b %Y, %H:%M ") + (local.tzname() or tz)


def _clinic_zone(tz: str) -> ZoneInfo:
    try:
        return ZoneInfo(tz)
    except (ZoneInfoNotFoundError, ValueError):
        return ZoneInfo("UTC")


def report_date(tz: str) -> str:
    return datetime.now(_clinic_zone(tz)).strftime("%d/%m/%Y")


class _Doc(BaseDocTemplate):
    def __init__(self, buf: BytesIO, footer: str, **kw) -> None:
        super().__init__(buf, pagesize=A4, leftMargin=MARGIN, rightMargin=MARGIN, topMargin=MARGIN,
                         bottomMargin=MARGIN + 8 * mm, **kw)
        self.footer = footer
        frame = Frame(MARGIN, MARGIN + 8 * mm, PAGE_W - 2 * MARGIN, PAGE_H - 2 * MARGIN - 8 * mm, id="body")
        self.addPageTemplates([PageTemplate(id="page", frames=[frame], onPage=self._decorate)])

    def _decorate(self, canvas, doc) -> None:
        canvas.saveState()
        canvas.setStrokeColor(LINE)
        canvas.setLineWidth(0.6)
        canvas.line(MARGIN, MARGIN + 5 * mm, PAGE_W - MARGIN, MARGIN + 5 * mm)
        canvas.setFont("NotoSans", 7.5)
        canvas.setFillColor(MUTED)
        page = f"Page {doc.page}"
        room = PAGE_W - 2 * MARGIN - pdfmetrics.stringWidth(page, "NotoSans", 7.5) - 6 * mm
        footer = self.footer
        while footer and pdfmetrics.stringWidth(footer, "NotoSans", 7.5) > room:
            footer = footer[:-2].rstrip() + "…"
        canvas.drawString(MARGIN, MARGIN + 1.5 * mm, footer)
        canvas.drawRightString(PAGE_W - MARGIN, MARGIN + 1.5 * mm, page)
        canvas.restoreState()


def _letterhead(profile: ClinicProfile, clinician: str) -> Table:
    left = [_p(profile.clinic_name or "Clinic", "clinic")]
    contact = " · ".join(x for x in [profile.clinic_phone, profile.clinic_email] if x)
    if profile.clinic_address:
        left.append(_p(profile.clinic_address, "letterhead"))
    if contact:
        left.append(_p(contact, "letterhead"))
    doctor = profile.doctor_name or clinician
    right = [_p(doctor, "doctor")]
    if profile.qualifications:
        right.append(_p(profile.qualifications, "doctor_sub"))
    right.append(_p(f"Reg. No. {profile.registration_number}" if profile.registration_number
                    else "Reg. No. ____________", "doctor_sub"))
    t = Table([[left, right]], colWidths=[(PAGE_W - 2 * MARGIN) * 0.6, (PAGE_W - 2 * MARGIN) * 0.4])
    t.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 0),
        ("LINEBELOW", (0, 0), (-1, 0), 1.6, BRAND), ("BOTTOMPADDING", (0, 0), (-1, 0), 8),
    ]))
    return t


def _title_row(session: SessionOut) -> Table:
    title = "Medical Report"
    if session.summary_reviewed:
        pill_text, fg, bg = "REVIEWED BY CLINICIAN", BRAND, OK_BG
    else:
        pill_text, fg, bg = "AI DRAFT · PENDING CLINICIAN REVIEW", WARN, WARN_BG
    pill = Paragraph(f'<font color="{fg.hexval().replace("0x", "#")}">{pill_text}</font>', S["pill"])
    pill_t = Table([[pill]], style=TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), bg), ("ROUNDEDCORNERS", [6, 6, 6, 6]),
        ("TOPPADDING", (0, 0), (-1, -1), 3), ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
        ("LEFTPADDING", (0, 0), (-1, -1), 7), ("RIGHTPADDING", (0, 0), (-1, -1), 7),
    ]))
    t = Table([[_p(title, "title"), pill_t]], colWidths=[(PAGE_W - 2 * MARGIN) * 0.55, (PAGE_W - 2 * MARGIN) * 0.45])
    t.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "MIDDLE"), ("ALIGN", (1, 0), (1, 0), "RIGHT"),
                           ("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 0),
                           ("TOPPADDING", (0, 0), (-1, -1), 8), ("BOTTOMPADDING", (0, 0), (-1, -1), 5)]))
    return t


def _known(value: str) -> str:
    return NOT_MENTIONED if _missing(value) else value.strip()


def _contact(*parts: str) -> str:
    return " · ".join(part for part in parts if part) or NOT_MENTIONED


def _report_values(session: SessionOut, profile: ClinicProfile, clinician: str) -> dict:
    summary = session.summary or ClinicalSummary()
    credentials = _contact(profile.designation, profile.qualifications,
                           f"Reg. No. {profile.registration_number}" if profile.registration_number else "")
    name = profile.doctor_name or clinician
    patient = session.patient
    return {
        **summary.model_dump(),
        "patient_name": _patient_name(session),
        "date_of_birth": patient.date_of_birth if _missing(summary.date_of_birth) else summary.date_of_birth,
        "requested_by": patient.requested_by if _missing(summary.requested_by) else summary.requested_by,
        "reason_for_report": ("Pre-consultation patient intake for clinician review."
                              if session.kind == "interview" and _missing(summary.reason_for_report)
                              else summary.reason_for_report),
        "is_intake": session.kind == "interview" and not any(s.speaker == "clinician" for s in session.segments),
        "patient_case_number": (session.id.upper() if _missing(summary.patient_case_number)
                                else summary.patient_case_number),
        "demographics": " / ".join(filter(None, (
            f"Age {patient.age}" if patient.age else "",
            patient.sex,
            patient.occupation if _missing(summary.occupation) else summary.occupation,
        ))),
        "treating_clinician": _contact(name, credentials if credentials != NOT_MENTIONED else ""),
        "facility_contact": _contact(profile.clinic_address, profile.clinic_phone, profile.clinic_email),
        "clinician_name": name,
        "clinician_credentials": credentials,
        "clinical_queries": _contact(profile.clinic_phone, profile.clinic_email),
        "signature": "________________________________",
    }


def _table_rows(kind: str, value, is_intake: bool = False) -> list[list[str]]:
    if kind == "vitals":
        return [
            [label, value[key]["reading"] if key in value and not _missing(value[key]["reading"])
             else ("Not measured during intake" if is_intake else NOT_MENTIONED), reference,
             value.get(key, {}).get("flagged", "Not assessed")]
            for key, label, reference in FORMAT["vitals"]
        ]
    if kind == "prescriptions":
        return [[_known(row[key]) for key in ("name", "dose", "frequency", "duration")] for row in value]
    rows = []
    for row in value:
        pending = row["result"].strip().casefold() == "pending"
        expected, owner = _known(row["expected_date"]), _known(row["follow_up_owner"])
        follow_up = _contact(
            f"Expected {expected}" if pending or expected != NOT_MENTIONED else "",
            f"Follow-up: {owner}" if pending or owner != NOT_MENTIONED else "",
        )
        fields = ("name", "date", "result", "reference_range", "flagged")
        rows.append([*(_known(row[key]) for key in fields), follow_up])
    return rows


def _lines(kind: str, value) -> list[str]:
    if kind == "meds":
        return [f"{m['name']} — {_known(m['dose'])}, {_known(m['frequency'])}" for m in value]
    if kind == "suggest":
        return [
            f"{m['name']}{' for ' + m['use'] if m['use'] else ''}: {m['dose']}"
            + (f". Avoid if: {m['avoid']}" if m["avoid"] else "")
            for m in value
        ]
    if isinstance(value, list):
        return [_known(item) for item in value]
    return [_known(value)]



def _field_entries(key: str, kind: str, values: dict) -> list[str]:
    entries = _lines(kind, values[key])
    if kind == "suggest" or any(not _missing(entry) for entry in entries):
        return entries
    status = values["history_status"].get(key)
    if status:
        return [FORMAT["history_labels"][key][status]]
    if values["is_intake"] and key in FORMAT["intake_defaults"]:
        return [FORMAT["intake_defaults"][key]]
    return ["Not recorded"]

def _omit(key: str, kind: str, values: dict) -> bool:
    if kind == "suggest":
        return not values[key] and not values["suggestion_note"]
    return not values[key] and (kind == "legacy" or key == "plan")


def _markdown_cell(value: str) -> str:
    return value.replace("|", r"\|").replace("\n", " ")


def report_markdown(session: SessionOut, profile: ClinicProfile, clinician: str) -> str:
    values = _report_values(session, profile, clinician)
    status = "reviewed by clinician" if session.summary_reviewed else "AI draft — review before use"
    lines = [f"# {profile.clinic_name or 'Practice / Facility'}", "", f"## Medical Report ({status})", ""]
    lines.extend(f"**{label}:** {_field_entries(key, kind, values)[0]}  " for key, label, kind in FORMAT["header"])
    for heading, fields in FORMAT["sections"]:
        lines += ["", f"### {heading}", ""]
        for key, label, kind in fields:
            if _omit(key, kind, values):
                continue
            if kind in FORMAT["tables"]:
                columns = FORMAT["tables"][kind]
                rows = _table_rows(kind, values[key], values["is_intake"])
                if rows:
                    lines += [f"**{label}**", "", "| " + " | ".join(columns) + " |",
                              "| " + " | ".join(["---"] * len(columns)) + " |"]
                    lines.extend("| " + " | ".join(map(_markdown_cell, row)) + " |" for row in rows)
                    lines.append("")
                    continue
            entries = _field_entries(key, kind, values)
            lines.append(f"**{label}:**" + (f" {entries[0]}  " if len(entries) == 1 else ""))
            if len(entries) != 1:
                if entries:
                    lines += ["", *(f"- {item}" for item in entries), ""]
                elif kind != "suggest":
                    lines[-1] += f" {NOT_MENTIONED}  "
            if kind == "suggest" and values["suggestion_note"]:
                lines += ["", f"> {values['suggestion_note']}", ""]
    return "\n".join(lines)


def _field(label: str, value: str) -> Paragraph:
    escaped = escape(value).replace("\n", "<br/>")
    return Paragraph(f"<b>{escape(label)}:</b> {escaped}", S["body"])


def _data_table(kind: str, rows: list[list[str]]) -> Table:
    weights = {"vitals": [0.28, 0.23, 0.29, 0.20], "investigations": [0.20, 0.13, 0.21, 0.15, 0.12, 0.19],
               "prescriptions": [0.31, 0.20, 0.26, 0.23]}
    cells = [[_p(name, "th") for name in FORMAT["tables"][kind]]]
    cells.extend([_p(cell, "cell") for cell in row] for row in rows)
    width = PAGE_W - 2 * MARGIN - 12  # Default frame padding on both sides.
    return Table(cells, colWidths=[width * part for part in weights[kind]], repeatRows=1, splitInRow=1,
                 style=TableStyle([
                     ("BACKGROUND", (0, 0), (-1, 0), SOFT),
                     ("LINEBELOW", (0, 0), (-1, -1), 0.4, LINE),
                     ("VALIGN", (0, 0), (-1, -1), "TOP"),
                     ("TOPPADDING", (0, 0), (-1, -1), 3),
                     ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
                 ]))


def _pdf_field(key: str, label: str, kind: str, values: dict) -> list:
    if _omit(key, kind, values):
        return []
    if kind in FORMAT["tables"]:
        rows = _table_rows(kind, values[key], values["is_intake"])
        if rows:
            return [_data_table(kind, rows), Spacer(1, 3)]
    entries = _field_entries(key, kind, values)
    if kind == "suggest":
        return [_p(label, "info_h"), *[_p(entry, "info") for entry in entries],
                *([_p(values["suggestion_note"], "info")] if values["suggestion_note"] else [])]
    if not entries:
        return [_field(label, NOT_MENTIONED)]
    if len(entries) == 1:
        return [_field(label, entries[0])]
    return [_field(label, entries[0]), *[_p(f"• {entry}") for entry in entries[1:]]]


def build_report(session: SessionOut, profile: ClinicProfile, clinician: str, tz: str = "UTC") -> bytes:
    """Render the session's medical report as a paginated A4 PDF."""
    values = _report_values(session, profile, clinician)
    footer = (
        f"Confidential · {_patient_name(session) or 'Patient'} · Case {values['patient_case_number']} · "
        + ("AI-assisted, reviewed by clinician" if session.summary_reviewed else "AI draft · pending clinician review")
    )
    buf = BytesIO()
    doc = _Doc(buf, footer, title=f"Medical Report — {_patient_name(session) or session.id}", author=clinician,
               subject="Medical report", creator="MedScribe")
    story: list = [_letterhead(profile, clinician), _title_row(session)]
    for key, label, kind in FORMAT["header"]:
        story.extend(_pdf_field(key, label, kind, values))
    if session.kind == "interview":
        source = ("Patient intake interview and clinician dictation." if not values["is_intake"]
                  else "Patient-reported information from an automated intake interview.")
        story += [Spacer(1, 4), _p(source, "small")]
    for heading, fields in FORMAT["sections"]:
        story.append(_p(heading, "h"))
        for key, label, kind in fields:
            story.extend(_pdf_field(key, label, kind, values))
    doc.build(story)
    return buf.getvalue()
