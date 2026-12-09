from __future__ import annotations

from typing import Annotated

from pydantic import BaseModel, Field, field_validator

NOT_MENTIONED = "Not mentioned"

# Bounded strings keep a single request from writing megabytes into the database.
Text = Annotated[str, Field(max_length=4000)]
Item = Annotated[str, Field(max_length=1000)]
Items = Annotated[list[Item], Field(max_length=100)]


class Medication(BaseModel):
    name: Annotated[str, Field(min_length=1, max_length=200)]
    dose: Annotated[str, Field(max_length=200)] = NOT_MENTIONED
    frequency: Annotated[str, Field(max_length=200)] = NOT_MENTIONED


class SuggestedMedicine(BaseModel):
    """An over-the-counter suggestion; dose and warnings come from MedScribe's vetted table, not the LLM."""

    name: Annotated[str, Field(min_length=1, max_length=200)]
    dose: Annotated[str, Field(max_length=400)] = ""
    use: Annotated[str, Field(max_length=200)] = ""
    avoid: Annotated[str, Field(max_length=400)] = ""


class ClinicalSummary(BaseModel):
    """Structured note in SOAP order (Subjective, Objective, Assessment, Plan)."""

    chief_complaint: Text = NOT_MENTIONED
    history_of_present_illness: Text = NOT_MENTIONED
    past_medical_history: Items = Field(default_factory=list)
    medications: Annotated[list[Medication], Field(max_length=100)] = Field(default_factory=list)
    allergies: Items = Field(default_factory=list)
    vitals_and_findings: Items = Field(default_factory=list)
    assessment: Text = NOT_MENTIONED
    plan: Items = Field(default_factory=list)
    follow_up: Text = NOT_MENTIONED
    red_flags: Items = Field(default_factory=list)
    # AI-suggested over-the-counter medicines, with the disclaimer (or the reason there are none)
    suggested_medicines: Annotated[list[SuggestedMedicine], Field(max_length=10)] = Field(default_factory=list)
    suggestion_note: Annotated[str, Field(max_length=1000)] = ""

    def to_markdown(self, reviewed: bool = False) -> str:
        def bullets(items: list[str]) -> str:
            return "\n".join(f"- {i}" for i in items) if items else f"- {NOT_MENTIONED}"

        meds = (
            "\n".join(f"- {m.name} — {m.dose}, {m.frequency}" for m in self.medications)
            if self.medications
            else f"- {NOT_MENTIONED}"
        )
        return "\n".join(
            [
                "# Clinical Summary (reviewed by clinician)"
                if reviewed
                else "# Clinical Summary (AI draft — review before use)",
                "",
                "## Chief Complaint",
                self.chief_complaint,
                "",
                "## History of Present Illness",
                self.history_of_present_illness,
                "",
                "## Past Medical History",
                bullets(self.past_medical_history),
                "",
                "## Medications",
                meds,
                "",
                "## Allergies",
                bullets(self.allergies),
                "",
                "## Vitals & Findings",
                bullets(self.vitals_and_findings),
                "",
                "## Assessment",
                self.assessment,
                "",
                "## Plan",
                bullets(self.plan),
                "",
                "## Follow-up",
                self.follow_up,
                "",
                "## Red Flags",
                bullets(self.red_flags) if self.red_flags else "- None noted",
                "",
                *self._suggestions_markdown(),
            ]
        )

    def _suggestions_markdown(self) -> list[str]:
        if not self.suggested_medicines and not self.suggestion_note:
            return []
        lines = ["## Suggested Medicines (AI suggestion, not a prescription)"]
        for m in self.suggested_medicines:
            lines.append(f"- **{m.name}**{f' for {m.use}' if m.use else ''}: {m.dose}"
                         + (f". Avoid if: {m.avoid}" if m.avoid else ""))
        if self.suggestion_note:
            lines += ["", f"> {self.suggestion_note}"]
        return [*lines, ""]


class TranscriptSegment(BaseModel):
    id: int | None = None
    start: float
    end: float
    text: str  # polished text shown to the clinician and used for the note
    raw_text: str = ""  # exactly what Whisper heard, kept for audit
    edited: bool = False  # corrected by the clinician
    speaker: str = ""  # "" (unlabelled consultation audio) | "patient" | "assistant" (the interview avatar)
    translation: str = ""  # English meaning of a Hindi line (Hindi interviews)


SEX_VALUES = ("", "Female", "Male", "Other")


class PatientDetails(BaseModel):
    name: Annotated[str, Field(max_length=120)] = ""
    age: Annotated[str, Field(max_length=20)] = ""  # free text: "32", "8 months"
    sex: Annotated[str, Field(max_length=10)] = ""
    phone: Annotated[str, Field(max_length=30)] = ""

    @field_validator("name", "age", "phone")
    @classmethod
    def tidy(cls, v: str) -> str:
        return " ".join(v.split())

    @field_validator("sex")
    @classmethod
    def valid_sex(cls, v: str) -> str:
        v = v.strip().capitalize()
        if v not in SEX_VALUES:
            raise ValueError("sex must be Female, Male, Other or empty")
        return v


class ClinicProfile(BaseModel):
    """Letterhead details printed on reports (NMC: name, qualifications and registration number)."""

    clinic_name: Annotated[str, Field(max_length=120)] = ""
    clinic_address: Annotated[str, Field(max_length=300)] = ""
    clinic_phone: Annotated[str, Field(max_length=60)] = ""
    clinic_email: Annotated[str, Field(max_length=120)] = ""
    doctor_name: Annotated[str, Field(max_length=120)] = ""
    qualifications: Annotated[str, Field(max_length=120)] = ""
    registration_number: Annotated[str, Field(max_length=60)] = ""
    medicine_suggestions: bool = True  # add AI-suggested over-the-counter medicines to new reports


class SessionOut(BaseModel):
    id: str
    created_at: str
    title: str = ""
    segments: list[TranscriptSegment]
    summary: ClinicalSummary | None = None
    summary_reviewed: bool = False  # True once a clinician has saved or approved the note
    kind: str = "consultation"  # consultation (doctor and patient) | interview (patient and the avatar)
    patient: PatientDetails = Field(default_factory=PatientDetails)

    @property
    def transcript(self) -> str:
        if not any(s.speaker for s in self.segments):
            return " ".join(s.text for s in self.segments)
        labels = {"assistant": "Assistant", "patient": "Patient"}
        return "\n".join(
            f"{labels.get(s.speaker, 'Speaker')}: {s.text}" + (f" [English: {s.translation}]" if s.translation else "")
            for s in self.segments
        )


class SessionListItem(BaseModel):
    id: str
    created_at: str
    title: str = ""
    preview: str
    has_summary: bool
    summary_reviewed: bool = False
    kind: str = "consultation"
    patient_name: str = ""


class SessionUpdate(BaseModel):
    title: Annotated[str, Field(max_length=120)] | None = None
    patient: PatientDetails | None = None


class SummaryUpdate(BaseModel):
    summary: ClinicalSummary
    reviewed: bool = True


class User(BaseModel):
    id: str
    email: str
    name: str = ""
    created_at: str


class AuditEvent(BaseModel):
    at: str
    action: str
    session_id: str | None = None
    ip: str = ""
    detail: str = ""


Email = Annotated[str, Field(min_length=3, max_length=254)]
Password = Annotated[str, Field(max_length=200)]


class LoginRequest(BaseModel):
    email: Email
    password: Password


class SignupRequest(BaseModel):
    email: Email
    password: Annotated[str, Field(min_length=10, max_length=200)]
    name: Annotated[str, Field(max_length=120)] = ""
    signup_code: Annotated[str, Field(max_length=200)] = ""

    @field_validator("email")
    @classmethod
    def valid_email(cls, v: str) -> str:
        v = v.strip().lower()
        local, _, domain = v.partition("@")
        if not local or "." not in domain or " " in v or domain.startswith(".") or domain.endswith("."):
            raise ValueError("Enter a valid email address")
        return v


class PasswordChange(BaseModel):
    current_password: Password
    new_password: Annotated[str, Field(min_length=10, max_length=200)]


class SegmentEdit(BaseModel):
    text: Annotated[str, Field(min_length=1, max_length=5000)]
    remember: bool = True  # add newly typed words to the clinician's vocabulary


class Vocabulary(BaseModel):
    terms: Annotated[list[Annotated[str, Field(max_length=200)]], Field(max_length=500)]


class AccountDelete(BaseModel):
    password: Password
