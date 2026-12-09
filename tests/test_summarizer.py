import json
from types import SimpleNamespace

import pytest

from app.schemas import NOT_MENTIONED, ClinicalSummary
from app.summarizer import GroqSummarizer, SummaryError, parse_summary

VALID = {
    "chief_complaint": "Fever and cough for 4 days",
    "history_of_present_illness": "Productive cough, fever up to 101F.",
    "past_medical_history": ["Type 2 diabetes"],
    "medications": [{"name": "Metformin", "dose": "500 mg", "frequency": "twice daily"}],
    "allergies": ["Penicillin"],
    "vitals_and_findings": ["Temp 101F"],
    "assessment": "Suspected lower respiratory tract infection",
    "plan": ["Chest X-ray", "Azithromycin 500 mg once daily for 3 days"],
    "follow_up": "Review in 3 days",
    "red_flags": [],
}


class FakeClient:
    """Mimics groq.Groq().chat.completions.create and records the request."""

    def __init__(self, replies):
        self.replies = list(replies)
        self.requests = []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def _create(self, **kwargs):
        self.requests.append(kwargs)
        content = self.replies.pop(0)
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=content))])


def test_parse_valid_json():
    s = parse_summary(json.dumps(VALID))
    assert s.medications[0].name == "Metformin"
    assert s.allergies == ["Penicillin"]


def test_parse_tolerates_code_fences():
    s = parse_summary("```json\n" + json.dumps(VALID) + "\n```")
    assert s.chief_complaint.startswith("Fever")


def test_missing_fields_default_to_not_mentioned():
    s = parse_summary('{"chief_complaint": "Back pain"}')
    assert s.assessment == NOT_MENTIONED and s.plan == []


@pytest.mark.parametrize("bad", ["no json here", "{not valid json}", '{"medications": "aspirin"}'])
def test_parse_rejects_bad_output(bad):
    with pytest.raises(SummaryError):
        parse_summary(bad)


def test_summarizer_sends_json_mode_and_transcript():
    client = FakeClient([json.dumps(VALID)])
    s = GroqSummarizer(api_key="", model="openai/gpt-oss-120b", client=client).summarize("patient has fever")
    req = client.requests[0]
    assert req["response_format"] == {"type": "json_object"}
    assert req["model"] == "openai/gpt-oss-120b"
    assert "patient has fever" in req["messages"][1]["content"]
    assert isinstance(s, ClinicalSummary)



def test_summary_preserves_explicit_clinician_no_prescription():
    client = FakeClient(['{}', '{}'])
    summarizer = GroqSummarizer(api_key="", model="m", client=client)
    note = summarizer.summarize("Clinician: No medication prescribed. Follow up in one week.")
    assert note.history_status["prescribed_medications"] == "none_reported"
    note = summarizer.summarize("Patient: No medication prescribed.")
    assert "prescribed_medications" not in note.history_status


def test_summarizer_retries_once_on_bad_json():
    client = FakeClient(["oops", json.dumps(VALID)])
    s = GroqSummarizer(api_key="", model="m", client=client).summarize("text")
    assert len(client.requests) == 2 and s.follow_up == "Review in 3 days"


def test_summarizer_gives_up_after_two_bad_replies():
    client = FakeClient(["oops", "still bad"])
    with pytest.raises(SummaryError):
        GroqSummarizer(api_key="", model="m", client=client).summarize("text")


def test_empty_transcript_rejected():
    with pytest.raises(SummaryError):
        GroqSummarizer(api_key="", model="m", client=FakeClient([])).summarize("   ")


def test_missing_api_key_is_clear_error():
    with pytest.raises(SummaryError, match="GROQ_API_KEY"):
        GroqSummarizer(api_key="", model="m")


def test_markdown_export_contains_sections():
    md = ClinicalSummary.model_validate(VALID).to_markdown()
    assert "## Medications" in md and "Metformin — 500 mg, twice daily" in md
    assert "## Red Flags" in md and "None noted" in md
