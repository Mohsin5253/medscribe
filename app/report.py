"""Clinic report PDF.

Layout follows the standards researched for the product:
- NMC (India): letterhead with the doctor's name, recognised qualifications and registration number;
  medicines by generic name in CAPITAL letters.
- PRSB/NHS outpatient letter: patient demographics, attendance details, allergies and adverse
  reactions (mandatory), clinical summary, history, diagnoses, plan, information given, safety alerts
  and the person completing the record.
- Academy of Medical Royal Colleges, "Please write to me" (2026): reason for visit, history, plan,
  medicines, actions, clinic contact details, and a clear statement that AI helped write it and that
  a clinician checked it.
"""

from __future__ import annotations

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
    KeepTogether,
    PageTemplate,
    Paragraph,
    Spacer,
    Table,
    TableStyle,
)

from .schemas import NOT_MENTIONED, ClinicalSummary, ClinicProfile, SessionOut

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
                        spaceAfter=2),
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


def report_filename(session: SessionOut) -> str:
    """"Mohsin_Ismail_Sidhpurwala_2026-11-23.pdf": the patient's name, then the visit date."""
    day = session.created_at[:10]
    name = unicodedata.normalize("NFKD", session.patient.name).encode("ascii", "ignore").decode()
    name = re.sub(r"[^A-Za-z0-9]+", "_", name).strip("_")[:80]
    return f"{name}_{day}.pdf" if name else f"MedScribe_report_{day}_{session.id[:8]}.pdf"


def _visit_time(created_at: str, tz: str = "UTC") -> str:
    try:
        when = datetime.fromisoformat(created_at)
    except ValueError:
        return created_at
    try:
        zone = ZoneInfo(tz)
    except (ZoneInfoNotFoundError, ValueError):
        zone = ZoneInfo("UTC")
    local = when.astimezone(zone)
    return local.strftime("%d %b %Y, %H:%M ") + (local.tzname() or tz)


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
    title = "PRE-CONSULTATION REPORT" if session.kind == "interview" else "CONSULTATION REPORT"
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


def _patient_box(session: SessionOut, tz: str) -> Table:
    p = session.patient
    age_sex = " / ".join(x for x in [p.age and (p.age if not p.age.isdigit() else f"{p.age} y"), p.sex] if x) or "—"

    def cell(label: str, value: str) -> list:
        return [_p(label.upper(), "label"), _p(value or "—", "value")]

    rows = [
        [cell("Patient name", p.name), cell("Age / Sex", age_sex), cell("Phone", p.phone)],
        [cell("Date of visit", _visit_time(session.created_at, tz)),
         cell("Visit type", "Patient interview (AI intake)" if session.kind == "interview" else "Consultation"),
         cell("Report ID", session.id[:8].upper())],
    ]
    w = (PAGE_W - 2 * MARGIN) / 3
    t = Table(rows, colWidths=[w * 1.25, w * 0.95, w * 0.8])
    t.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), SOFT), ("BOX", (0, 0), (-1, -1), 0.6, LINE),
        ("ROUNDEDCORNERS", [6, 6, 6, 6]), ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("TOPPADDING", (0, 0), (-1, -1), 4), ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
        ("LEFTPADDING", (0, 0), (-1, -1), 8), ("RIGHTPADDING", (0, 0), (-1, -1), 8),
    ]))
    return t


def _section(title: str, body) -> list:
    return [KeepTogether([_p(title.upper(), "h"), *(body if isinstance(body, list) else [body])])]


def _text(value: str, empty: str = NOT_MENTIONED) -> Paragraph:
    return _p(empty, "muted") if _missing(value) else _p(value)


def _bullets(items: list[str], empty: str = NOT_MENTIONED) -> list:
    if not items:
        return [_p(empty, "muted")]
    return [Paragraph(f"• &nbsp;{escape(i)}", ParagraphStyle("b", parent=S["body"], leftIndent=10,
                                                              firstLineIndent=-8)) for i in items]


def _medications(summary: ClinicalSummary) -> list:
    if not summary.medications:
        return [_p(NOT_MENTIONED, "muted")]
    rows = [[_p("MEDICINE (GENERIC NAME)", "th"), _p("DOSE", "th"), _p("FREQUENCY / DURATION", "th")]]
    for m in summary.medications:
        rows.append([_p(m.name.upper(), "cell_b"), _p("—" if _missing(m.dose) else m.dose, "cell"),
                     _p("—" if _missing(m.frequency) else m.frequency, "cell")])
    w = PAGE_W - 2 * MARGIN
    t = Table(rows, colWidths=[w * 0.42, w * 0.2, w * 0.38], repeatRows=1)
    t.setStyle(TableStyle([
        ("LINEBELOW", (0, 0), (-1, 0), 0.8, LINE), ("LINEBELOW", (0, 1), (-1, -1), 0.4, LINE),
        ("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 4),
        ("TOPPADDING", (0, 0), (-1, -1), 3), ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
    ]))
    return [t]


def _boxed(flowables: list, fg, bg) -> Table:
    t = Table([[flowables]], colWidths=[PAGE_W - 2 * MARGIN])
    t.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), bg), ("LINEBEFORE", (0, 0), (0, -1), 3, fg),
        ("TOPPADDING", (0, 0), (-1, -1), 5), ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
        ("LEFTPADDING", (0, 0), (-1, -1), 10), ("RIGHTPADDING", (0, 0), (-1, -1), 10),
    ]))
    return t


def _allergies(summary: ClinicalSummary) -> list:
    if not summary.allergies:
        return [_p("No allergies mentioned. Confirm with the patient before prescribing.", "muted")]
    return [_boxed([_p(f"• {a}", "alert") for a in summary.allergies], DANGER, DANGER_BG)]


INFO = colors.HexColor("#1d4ed8")
INFO_BG = colors.HexColor("#eef4ff")


def _suggestions(summary: ClinicalSummary) -> list:
    """AI-suggested OTC medicines: a table plus the disclaimer, in a blue "information" box."""
    inner: list = [_p("SUGGESTED MEDICINES · AI SUGGESTION, NOT A PRESCRIPTION", "info_h")]
    if summary.suggested_medicines:
        rows = [[_p("MEDICINE", "th"), _p("FOR", "th"), _p("TYPICAL ADULT DOSE", "th"), _p("AVOID IF", "th")]]
        for m in summary.suggested_medicines:
            rows.append([_p(m.name.upper(), "cell_b"), _p(m.use or "—", "cell"), _p(m.dose or "—", "cell"),
                         _p(m.avoid or "—", "cell")])
        w = PAGE_W - 2 * MARGIN - 20
        t = Table(rows, colWidths=[w * 0.22, w * 0.2, w * 0.33, w * 0.25], repeatRows=1)
        t.setStyle(TableStyle([
            ("LINEBELOW", (0, 0), (-1, 0), 0.8, LINE), ("LINEBELOW", (0, 1), (-1, -2), 0.4, LINE),
            ("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 3),
            ("TOPPADDING", (0, 0), (-1, -1), 3), ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
        ]))
        inner.append(t)
    if summary.suggestion_note:
        inner += [Spacer(1, 3), _p(summary.suggestion_note, "info")]
    return [KeepTogether(_boxed(inner, INFO, INFO_BG))]


def _signature(profile: ClinicProfile, clinician: str, session: SessionOut) -> Table:
    doctor = profile.doctor_name or clinician
    reg = profile.registration_number or "____________"
    left = [_p("Clinician", "label"), _p(doctor, "value"),
            _p(" · ".join(x for x in [profile.qualifications, f"Reg. No. {reg}"] if x), "small")]
    right = [_p("Signature & stamp", "label"), Spacer(1, 16), _p("Date: ____________________", "small")]
    t = Table([[left, right]], colWidths=[(PAGE_W - 2 * MARGIN) * 0.55, (PAGE_W - 2 * MARGIN) * 0.45])
    t.setStyle(TableStyle([
        ("LINEABOVE", (0, 0), (-1, 0), 0.6, LINE), ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("TOPPADDING", (0, 0), (-1, -1), 8), ("LEFTPADDING", (0, 0), (-1, -1), 0),
        ("LINEBELOW", (1, 0), (1, 0), 0, colors.white),
    ]))
    return t


def build_report(session: SessionOut, profile: ClinicProfile, clinician: str, tz: str = "UTC") -> bytes:
    """Render the session's clinical note as an A4 PDF and return its bytes."""
    summary = session.summary or ClinicalSummary()
    reviewed = session.summary_reviewed
    footer = (
        f"Confidential · {session.patient.name or 'Patient'} · Report {session.id[:8].upper()} · "
        + ("AI-assisted, reviewed by the clinician" if reviewed else "AI draft: not valid until signed by a clinician")
    )
    buf = BytesIO()
    doc = _Doc(buf, footer, title=f"Report — {session.patient.name or session.id}", author=clinician,
               subject="Clinical report", creator="MedScribe")
    story: list = [_letterhead(profile, clinician), _title_row(session), _patient_box(session, tz), Spacer(1, 4)]

    if session.kind == "interview":
        story.append(Spacer(1, 4))
        story.append(_boxed([_p(
            "Information in this report was told by the patient to an automated intake assistant before the "
            "consultation. It is not a diagnosis or a prescription. The clinician completes the assessment and plan.",
            "small")], WARN, WARN_BG))

    assessment_empty = "Pending clinician assessment" if session.kind == "interview" else NOT_MENTIONED
    story += _section("Reason for visit", _text(summary.chief_complaint))
    story += _section("History of presenting illness", _text(summary.history_of_present_illness))
    story += _section("Allergies & adverse reactions", _allergies(summary))
    story += _section("Current medicines", _medications(summary))
    story += _section("Past medical history", _bullets(summary.past_medical_history))
    story += _section("Vitals & examination findings", _bullets(
        summary.vitals_and_findings, "Not examined yet" if session.kind == "interview" else NOT_MENTIONED))
    story += _section("Assessment / provisional diagnosis", _text(summary.assessment, assessment_empty))
    story += _section("Plan & advice", _bullets(summary.plan, assessment_empty if session.kind == "interview"
                                                 else NOT_MENTIONED))
    story += _section("Follow-up", _text(summary.follow_up))
    if summary.suggested_medicines or summary.suggestion_note:
        story.append(Spacer(1, 6))
        story += _suggestions(summary)
    if summary.red_flags:
        story.append(Spacer(1, 6))
        story.append(KeepTogether(_boxed([_p("SAFETY ALERTS / RED FLAGS", "alert_h"),
                                          *[_p(f"• {r}", "alert") for r in summary.red_flags]], DANGER, DANGER_BG)))
    story.append(Spacer(1, 5))
    story.append(_p(
        "If symptoms get worse, or you develop chest pain, difficulty breathing, fainting, confusion or heavy "
        "bleeding, seek emergency care immediately (call 112).", "small"))
    story.append(Spacer(1, 8))
    story.append(KeepTogether([_signature(profile, clinician, session), Spacer(1, 6), _p(
        "This report was prepared with the help of AI from a recorded conversation"
        + (" and has been reviewed by the clinician named above." if reviewed
           else ". It must be checked by a clinician before it is used for any clinical decision."), "small")]))
    doc.build(story)
    return buf.getvalue()
