"""Turns a consultation transcript into a structured clinical note with an LLM (Groq, gpt-oss-120b by default)."""

from __future__ import annotations

import json
import logging
import re
from typing import Protocol

from pydantic import ValidationError

from .schemas import ClinicalSummary

log = logging.getLogger(__name__)

# The report date and sign-off are supplied by the app and clinician.
REPORT_DRAFT_FIELDS = ClinicalSummary.model_fields.keys() - {
    "report_date", "signing_date", "suggested_medicines", "suggestion_note", "vitals_and_findings",
}
DRAFT_SCHEMA = ClinicalSummary.model_json_schema()
DRAFT_SCHEMA["properties"] = {
    key: value for key, value in DRAFT_SCHEMA["properties"].items() if key in REPORT_DRAFT_FIELDS
}

SYSTEM_PROMPT = """You are a clinical documentation assistant drafting a medical report from a
doctor-patient consultation. Return one JSON object matching this schema. Omit unknown optional fields
or use "Not mentioned", [] or {} as appropriate.

- Record only information explicitly stated. Never invent diagnoses, test results, doses, ICD codes,
  findings, counselling, follow-up owners, dates or identifiers.
- Use the patient’s own words for the chief complaint when available. Fill patient_name only when
  explicitly identified as the patient's name. Do not copy a clinician's or relative's name.
- Keep patient-reported symptoms and home measurements in the history. Put only clinician-observed
  or clinician-measured findings in clinical examination and vital_signs. Include units when stated.
- Set a result flag only when stated by the clinician or source. Otherwise use "Not assessed".
- Record pending investigations as "Pending", with the expected date and follow-up owner if stated.
- Keep current medications distinct from medications newly prescribed. Record duration only if stated.
- Use assessment for the stated primary assessment and preserve its certainty. Record differential and
  ruled-out diagnoses separately, with reasoning if stated.
- Map explicitly dictated exam findings by body system to physical_examination. Put the follow-up
  interval in follow_up, even if the clinician describes it as part of the plan. Use plan for actions
  that do not fit a dedicated treatment or follow-up field.
- Use history_status.prescribed_medications="none_reported" only if a clinician explicitly states
  no medication was prescribed for this visit. An empty medication list alone does not establish this.
- Red flags and urgent care instructions must come from the encounter. Distinguish explicitly
  reported urgent symptoms (reported_warning_signs) from symptoms the clinician advised the
  patient to monitor (red_flags).
- Follow the labelled speakers when present. Interpret a short yes or no in the context of the immediately
  preceding question. A question without an answer never establishes a fact.
- Preserve explicit negatives in the relevant field, e.g. allergies ["Patient reports no known drug
  allergies"] or past_medical_history ["Patient reports no ongoing medical conditions"]. Silence
  must not be interpreted as a negative.
- Use history_status for medications or investigations only if the patient explicitly reports none
  ("none_reported"), says they do not know ("unknown"), or declines ("declined"). Leave the matching
  list empty in these cases. "No medicine for this complaint" does not rule out regular medications.
- If a patient describes an earlier investigation, capture its stated name, result or pending status
  and follow-up details. Attribute unverified test details to the patient and keep exam findings separate.
- Write clear clinical English, including from Hindi and Hinglish transcripts. Preserve uncertainty
  when a term or drug name is ambiguous.
- Before returning the report, check every section against the transcript and recover any explicit
  detail you missed, including facts stated late or in passing. If a clinician dictates a complete
  exam or visit plan, populate each corresponding report field from the dictation. Never treat a
  planned or suggested action as completed.

Schema:
""" + json.dumps(DRAFT_SCHEMA)


MAX_TRANSCRIPT_CHARS = 60_000  # ~15k tokens, well inside the model's context window


def fit_transcript(transcript: str, limit: int = MAX_TRANSCRIPT_CHARS) -> str:
    """Keep the opening (chief complaint, history) and the close (plan) of very long consultations."""
    if len(transcript) <= limit:
        return transcript
    head = limit // 3
    gap = "\n[... middle of the consultation omitted for length ...]\n"
    return transcript[:head] + gap + transcript[-(limit - head):]


class SummaryError(RuntimeError):
    pass


class Summarizer(Protocol):
    def summarize(self, transcript: str) -> ClinicalSummary: ...


def parse_summary(raw: str) -> ClinicalSummary:
    """Parse model output into a ClinicalSummary, tolerating code fences around the JSON."""
    text = raw.strip()
    if text.startswith("```"):
        text = text.strip("`")
        text = text[text.find("{") :]
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end == -1:
        raise SummaryError("Model did not return JSON")
    try:
        return ClinicalSummary.model_validate(json.loads(text[start : end + 1]))
    except (json.JSONDecodeError, ValidationError) as exc:
        raise SummaryError(f"Invalid summary JSON: {exc}") from exc


def apply_explicit_no_prescription(summary: ClinicalSummary, transcript: str) -> None:
    """Keep an explicit clinician statement even if the model leaves the prescription list empty."""
    if summary.prescribed_medications or "prescribed_medications" in summary.history_status:
        return
    for line in transcript.splitlines():
        if not line.startswith("Clinician: "):
            continue
        for sentence in re.split(r"[.!?।]+", line.removeprefix("Clinician: ")):
            if re.fullmatch(r"no medications?(?: (?:was|were))? prescribed", sentence.strip(), re.IGNORECASE):
                summary.history_status["prescribed_medications"] = "none_reported"
                return


class GroqSummarizer:
    def __init__(self, api_key: str, model: str, temperature: float = 0.1, client: object | None = None):
        if client is None:
            if not api_key:
                raise SummaryError("GROQ_API_KEY is not set")
            from groq import Groq

            client = Groq(api_key=api_key, timeout=90.0, max_retries=2)
        self.client = client
        self.model = model
        self.temperature = temperature

    def summarize(self, transcript: str) -> ClinicalSummary:
        transcript = transcript.strip()
        if not transcript:
            raise SummaryError("Transcript is empty")
        transcript = fit_transcript(transcript)
        last_error: Exception | None = None
        for attempt in range(2):  # one retry if the JSON comes back malformed
            response = self.client.chat.completions.create(
                model=self.model,
                temperature=self.temperature,
                response_format={"type": "json_object"},
                messages=[
                    {"role": "system", "content": SYSTEM_PROMPT},
                    {"role": "user", "content": f"Transcript:\n\"\"\"\n{transcript}\n\"\"\""},
                ],
            )
            try:
                summary = parse_summary(response.choices[0].message.content or "")
                apply_explicit_no_prescription(summary, transcript)
                return summary
            except SummaryError as exc:
                log.warning("Summary attempt %d failed: %s", attempt + 1, exc)
                last_error = exc
        raise SummaryError(str(last_error))
