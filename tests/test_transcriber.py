import io
import wave
from types import SimpleNamespace

import numpy as np

from app.transcriber import (
    MEDICAL_PROMPT,
    PROMPT_MAX_CHARS,
    GroqTranscriber,
    WhisperTranscriber,
    build_prompt,
    pcm16_to_wav,
)

AUDIO = np.ones(1600, dtype="<i2").tobytes()


# ---------------------------------------------------------------------- Groq (hosted Whisper large-v3)
class FakeGroq:
    """Mimics client.audio.transcriptions.create with queued verbose_json responses."""

    def __init__(self, *responses):
        self.responses = list(responses)
        self.calls: list[dict] = []
        self.audio = SimpleNamespace(transcriptions=SimpleNamespace(create=self._create))

    def _create(self, **kwargs):
        self.calls.append(kwargs)
        return self.responses.pop(0)


def verbose(*segments, language="English"):
    return {"text": " ".join(s["text"] for s in segments), "language": language, "segments": list(segments)}


def gseg(text, no_speech_prob=0.01, avg_logprob=-0.2, compression_ratio=1.2):
    return {"text": text, "no_speech_prob": no_speech_prob, "avg_logprob": avg_logprob,
            "compression_ratio": compression_ratio}


def test_groq_sends_wav_model_prompt_and_context():
    client = FakeGroq(verbose(gseg(" Metformin 500 mg twice daily.")))
    t = GroqTranscriber("key", "whisper-large-v3-turbo", ["en"], client=client)
    assert t.transcribe(AUDIO, context="Patient has type 2 diabetes.") == "Metformin 500 mg twice daily."
    call = client.calls[0]
    assert call["model"] == "whisper-large-v3-turbo" and call["language"] == "en"
    assert call["response_format"] == "verbose_json" and call["temperature"] == 0.0
    assert call["prompt"].startswith(MEDICAL_PROMPT) and call["prompt"].endswith("Patient has type 2 diabetes.")
    name, wav = call["file"]
    with wave.open(io.BytesIO(wav)) as w:
        assert (w.getframerate(), w.getnchannels(), w.getsampwidth(), w.getnframes()) == (16000, 1, 2, 1600)


def test_groq_filters_hallucinations():
    client = FakeGroq(
        verbose(
            gseg(" No chest pain."),
            gseg(" Thank you."),  # classic silence hallucination
            gseg(" invented words", no_speech_prob=0.9, avg_logprob=-1.4),  # unsure and probably silence
            gseg(" the the the the the the", compression_ratio=3.1),  # repetition loop
            gseg(" " + MEDICAL_PROMPT[:60]),  # prompt echoed back
        )
    )
    t = GroqTranscriber("key", languages=["en"], client=client)
    assert t.transcribe(AUDIO) == "No chest pain."


def test_groq_auto_detects_among_allowed_languages():
    client = FakeGroq(verbose(gseg(" मुझे तीन दिन से बुखार है।"), language="Hindi"))
    t = GroqTranscriber("key", languages=["en", "hi"], client=client)
    assert t.transcribe(AUDIO) == "मुझे तीन दिन से बुखार है।"
    assert "language" not in client.calls[0]  # detection, not pinned
    assert "Hinglish" in client.calls[0]["prompt"]


def test_groq_retries_disallowed_language():
    # Hindi is often detected as Urdu (Arabic script); retry pinned to Hindi.
    client = FakeGroq(
        verbose(gseg(" مجھے بخار ہے"), language="Urdu"),
        verbose(gseg(" मुझे बुखार है"), language="Hindi"),
    )
    t = GroqTranscriber("key", languages=["en", "hi"], client=client)
    assert t.transcribe(AUDIO) == "मुझे बुखार है"
    assert client.calls[1]["language"] == "hi"


def test_groq_unrelated_language_falls_back_to_first():
    client = FakeGroq(verbose(gseg(" Iawn"), language="Welsh"), verbose(gseg(" Yeah."), language="English"))
    t = GroqTranscriber("key", languages=["en", "hi"], client=client)
    assert t.transcribe(AUDIO) == "Yeah."
    assert client.calls[1]["language"] == "en"


def test_groq_response_without_segments():
    client = FakeGroq(SimpleNamespace(text=" Thank you.", language="english", segments=None),
                      SimpleNamespace(text=" Take it with food.", language="english", segments=None))
    t = GroqTranscriber("key", languages=["en"], client=client)
    assert t.transcribe(AUDIO) == ""
    assert t.transcribe(AUDIO) == "Take it with food."


def test_groq_empty_audio_makes_no_call():
    client = FakeGroq()
    assert GroqTranscriber("key", client=client).transcribe(b"") == ""
    assert client.calls == []


def test_prompt_is_bounded_and_keeps_latest_context():
    prompt = build_prompt("old words " * 200 + "latest sentence.", ["en"])
    assert len(prompt) <= PROMPT_MAX_CHARS
    assert prompt.endswith("latest sentence.")


def test_wav_header():
    wav = pcm16_to_wav(AUDIO)
    assert wav[:4] == b"RIFF" and len(wav) == 44 + len(AUDIO)


# ---------------------------------------------------------------------- local faster-whisper
class FakeModel:
    def __init__(self, segments, language="en"):
        self.segments = segments
        self.language = language
        self.kwargs = None

    def transcribe(self, audio, **kwargs):
        self.kwargs = kwargs
        return iter(self.segments), SimpleNamespace(language=self.language)


def seg(text, no_speech_prob=0.05, avg_logprob=-0.3):
    return SimpleNamespace(text=text, no_speech_prob=no_speech_prob, avg_logprob=avg_logprob, compression_ratio=1.1)


def make(segments, **kw):
    t = WhisperTranscriber(**kw)
    t._model = FakeModel(segments)
    return t


def test_local_hallucinations_and_non_speech_are_dropped():
    t = make([seg(" Take metformin 500 mg."), seg(" Thank you."), seg(" mumble", no_speech_prob=0.9, avg_logprob=-1.5)])
    assert t.transcribe(AUDIO) == "Take metformin 500 mg."


def test_local_beam_size_prompt_and_context_are_passed():
    t = make([seg(" ok")], beam_size=3, languages=["en"])
    t.transcribe(AUDIO, context="Earlier text.")
    assert t._model.kwargs["beam_size"] == 3 and t._model.kwargs["language"] == "en"
    assert "metformin" in t._model.kwargs["initial_prompt"].lower()
    assert t._model.kwargs["initial_prompt"].endswith("Earlier text.")
    assert t.ready


def test_local_empty_audio():
    assert WhisperTranscriber().transcribe(b"") == ""


def test_repeating_earlier_words_is_not_treated_as_a_prompt_echo():
    said = " I have had a fever for three days and a dry cough."
    client = FakeGroq(verbose(gseg(said)))
    t = GroqTranscriber("key", languages=["en"], client=client)
    assert t.transcribe(AUDIO, context=said.strip()) == said.strip()  # in the context, still kept
