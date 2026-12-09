"""Turns a consultation transcript into a structured clinical note with an LLM (Groq, gpt-oss-120b by default)."""

from __future__ import annotations

import json
import logging
from typing import Protocol

from pydantic import ValidationError

from .schemas import ClinicalSummary

log = logging.getLogger(__name__)

SYSTEM_PROMPT = """You are a clinical documentation assistant. You receive the raw, unlabelled \
speech-to-text transcript of a doctor-patient consultation and write a concise clinical note.

Rules:
- Use ONLY information stated in the transcript. Never invent symptoms, vitals, doses or diagnoses.
- If something is not stated, use exactly "Not mentioned" for text fields and [] for lists.
- The transcript has no speaker labels; infer who is speaking from context.
- The patient may speak Hindi or Hinglish (Devanagari or romanised). Understand it, but always \
write the note in clear clinical English.
- Transcription errors are possible: correct obvious drug-name misspellings only when certain.
- Use standard medical terminology and keep each field short.
- "red_flags" lists urgent warning signs mentioned (e.g. chest pain, breathlessness, suicidal thoughts).

Return a single JSON object with exactly these keys:
{
  "chief_complaint": string,
  "history_of_present_illness": string,
  "past_medical_history": [string],
  "medications": [{"name": string, "dose": string, "frequency": string}],
  "allergies": [string],
  "vitals_and_findings": [string],
  "assessment": string,
  "plan": [string],
  "follow_up": string,
  "red_flags": [string]
}"""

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
