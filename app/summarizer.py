"""Turns a consultation transcript into a structured clinical note with an LLM (Groq, gpt-oss-120b by default)."""

from __future__ import annotations

import json
import logging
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
- Use the patient’s own words for the chief complaint when available.
- Keep patient-reported symptoms and home measurements in the history. Put only clinician-observed
  or clinician-measured findings in clinical examination and vital_signs. Include units when stated.
- Set a result flag only when stated by the clinician or source. Otherwise use "Not assessed".
- Record pending investigations as "Pending", with the expected date and follow-up owner if stated.
- Keep current medications distinct from medications newly prescribed. Record duration only if stated.
- Use assessment for the stated primary assessment and preserve its certainty. Record differential and
  ruled-out diagnoses separately, with reasoning if stated.
- Use plan for documented actions that do not fit the dedicated treatment or follow-up fields.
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
                return parse_summary(response.choices[0].message.content or "")
            except SummaryError as exc:
                log.warning("Summary attempt %d failed: %s", attempt + 1, exc)
                last_error = exc
        raise SummaryError(str(last_error))
