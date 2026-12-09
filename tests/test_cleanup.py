from types import SimpleNamespace

import pytest

from app.cleanup import CLEANUP_PROMPT, GroqCleaner, acceptable


class FakeChat:
    def __init__(self, reply=None, error=None):
        self.reply, self.error = reply, error
        self.kwargs = None
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def _create(self, **kwargs):
        self.kwargs = kwargs
        if self.error:
            raise self.error
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=self.reply))])


def test_fixes_misheard_drug_names_and_numbers():
    raw = "so he's been taking met forming five hundred milligrams twice a day"
    client = FakeChat("So he's been taking metformin 500 mg twice a day.")
    out = GroqCleaner("k", client=client).clean(raw, "Type 2 diabetes.")
    assert out == "So he's been taking metformin 500 mg twice a day."
    sent = client.kwargs["messages"]
    assert sent[0]["content"] == CLEANUP_PROMPT
    assert "Type 2 diabetes." in sent[1]["content"] and raw in sent[1]["content"]
    assert client.kwargs["temperature"] == 0


@pytest.mark.parametrize(
    "raw, cleaned",
    [
        # dropped words
        ("so he's been taking metformin 500 mg twice a day and amlodipine 5", "metformin 500 mg and amlodipine 5"),
        ("BP is 140 over 90", "BP is 150/90."),  # changed a vital
        ("no chest pain", "The patient reports no chest pain, no breathlessness and no palpitations at rest."),  # added
        ("take one tablet", ""),
        ("no chest pain no shortness of breath", "No chest pain, shortness of breath."),  # lost a negation
        ("I don't have any fever", "I have fever."),
        ("मुझे बुखार नहीं है", "मुझे बुखार है।"),  # Hindi negation dropped
        ("please continue tell Misartan 40 mg", "Please continue to tell Losartan 40 mg."),  # a different drug
        ("start azithromycin five hundred daily", "Start azithromycin 500 mg daily."),  # unit never spoken
    ],
)
def test_rewrites_are_rejected(raw, cleaned):
    assert not acceptable(raw, cleaned)
    assert GroqCleaner("k", client=FakeChat(cleaned)).clean(raw) == raw


def test_light_edits_are_accepted():
    assert acceptable("no chest pain no shortness of breath bp is one forty over ninety",
                      "No chest pain, no shortness of breath. BP is 140/90.")
    assert acceptable("mujhe teen din se bukhar hai", "Mujhe teen din se bukhar hai.")
    assert acceptable("she is allergic to pencil in", "She is allergic to penicillin.")
    assert acceptable("um so he's been taking met forming five hundred milligrams twice a day",
                      "So he's been taking metformin 500 mg twice a day.")


def test_provider_failure_keeps_raw_text():
    client = FakeChat(error=RuntimeError("rate limited"))
    assert GroqCleaner("k", client=client).clean("take paracetamol") == "take paracetamol"


def test_tiny_segments_skip_the_llm():
    client = FakeChat("Ok.")
    assert GroqCleaner("k", client=client).clean("ok") == "ok"
    assert client.kwargs is None
