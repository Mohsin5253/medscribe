from app.hindi import GroqRenderer, has_devanagari
from app.transcriber import HINDI_ONLY_PROMPT, GroqTranscriber, build_prompt

from .conftest import FakeInterviewer, build_client, sign_up, tone
from .test_transcriber import AUDIO, FakeGroq, gseg, verbose


def test_hindi_interview_uses_large_v3_locked_to_hindi_with_devanagari_prompt():
    client = FakeGroq(verbose(gseg(" मुझे तीन दिन से बुखार है"), language="Hindi"))
    t = GroqTranscriber("k", "whisper-large-v3-turbo", ["en", "hi"], client=client, models={"hi": "whisper-large-v3"})
    assert t.transcribe(AUDIO, language="hi") == "मुझे तीन दिन से बुखार है"
    call = client.calls[0]
    assert call["model"] == "whisper-large-v3" and call["language"] == "hi"
    assert call["prompt"].startswith(HINDI_ONLY_PROMPT[:20])
    from app.transcriber import prompt_length

    assert prompt_length(build_prompt("पिछली बात " * 100, ["hi"], ["Mohsin Ismail Sidhpurwala"])) <= 880


class FakeChat:
    def __init__(self, reply):
        from types import SimpleNamespace as NS

        self.chat = NS(completions=NS(create=lambda **kw: NS(choices=[NS(message=NS(content=reply))])))


def test_renderer_returns_roman_and_english():
    reply = '{"roman": "Mujhe teen din se bukhar hai", "english": "I have had a fever for three days"}'
    r = GroqRenderer("k", client=FakeChat(reply))
    assert r.render("मुझे तीन दिन से बुखार है") == ("Mujhe teen din se bukhar hai", "I have had a fever for three days")



def test_renderer_suppresses_translation_that_changes_a_written_dose():
    broken = '{"roman": "Main 50 mg leti hoon", "english": "I take 50 mg"}'
    rendered = GroqRenderer("k", client=FakeChat(broken)).render("मैं 500 mg लेती हूँ")
    assert "500 mg" in rendered.roman
    assert rendered.english == ""


def test_auto_hindi_uses_a_pinned_accuracy_pass():
    client = FakeGroq(verbose(gseg("मुझे दवा याद नहीं"), language="Hindi"),
                      verbose(gseg("मुझे दवा का नाम याद नहीं"), language="Hindi"))
    transcriber = GroqTranscriber("k", languages=["en", "hi"], client=client,
                                 models={"hi": "whisper-large-v3"})
    assert transcriber.transcribe(AUDIO) == "मुझे दवा का नाम याद नहीं"
    assert client.calls[1]["language"] == "hi"
    assert client.calls[1]["model"] == "whisper-large-v3"


def test_renderer_never_shows_devanagari_as_roman():
    r = GroqRenderer("k", client=FakeChat('{"roman": "मुझे बुखार", "english": "fever"}'))
    out = r.render("मुझे बुखार है")
    assert not has_devanagari(out.roman) and out.roman.startswith("Mujhe")  # word-for-word fallback
    broken = GroqRenderer("k", client=FakeChat("not json"))
    assert broken.render("मुझे बुखार है").english == ""


def test_hindi_interview_end_to_end(fakes, store):
    transcriber, _ = fakes
    from app.interview import Turn

    interviewer = FakeInterviewer()
    interviewer.turns = [Turn(question_hi="आपको बुखार कब से है?", question_roman="Aapko bukhar kab se hai?",
                              question_en="Since when have you had the fever?"), Turn(done=True)]
    with build_client(fakes, store, interviewer=interviewer) as c:
        sign_up(c)
        with c.websocket_connect("/ws/transcribe?mode=interview&lang=hi") as ws:
            sid = ws.receive_json()["session_id"]
            c.patch(f"/api/sessions/{sid}", json={"patient": {"name": "Mohsin", "age": "32"}})
            first = c.post(f"/api/sessions/{sid}/interview", json={"language": "hi", "at": 0}).json()
            assert first["question"].startswith("Namaste Mohsin.") and "नमस्ते" in first["speak"]
            assert first["translation"].startswith("Hello Mohsin.")
            ws.send_bytes(tone(1.5))
            ws.send_json({"type": "flush"})
            seg = ws.receive_json()
            assert seg["type"] == "segment" and seg["speaker"] == "patient"
            assert seg["text"] == "roman(segment 1)" and seg["translation"] == "english(segment 1)"
            assert seg["raw_text"] == "segment 1"
            assert ws.receive_json()["type"] == "flushed"
            follow = c.post(f"/api/sessions/{sid}/interview", json={"language": "hi", "at": 3}).json()
            assert follow["question"] == "Aapko bukhar kab se hai?" and follow["speak"] == "आपको बुखार कब से है?"
            ws.send_json({"type": "stop"})
            while ws.receive_json()["type"] != "done":
                pass
        assert transcriber.languages == ["hi"]  # Whisper was locked to Hindi
        session = c.get(f"/api/sessions/{sid}").json()
        assistant = session["segments"][0]
        assert assistant["text"].startswith("Namaste") and assistant["translation"].startswith("Hello")
        # The note is written from the English meaning as well as the Hindi.
        _, summarizer = fakes
        c.post(f"/api/sessions/{sid}/summary")
        assert "Patient: roman(segment 1) [English: english(segment 1)]" in summarizer.last_transcript


def test_hindi_prompt_fits_groq_limit_even_with_nukta_letters():
    from app.transcriber import PROMPT_MAX_CHARS, prompt_length

    context = "रात को खांसी ज़्यादा होती है, ज़ुकाम और फ़्लू जैसा लगता है। " * 40  # 3 bytes per letter
    p = build_prompt(context, ["hi"], ["Mohsin Ismail Sidhpurwala", "Apollo Clinic"])
    assert prompt_length(p) <= PROMPT_MAX_CHARS and p.startswith(HINDI_ONLY_PROMPT[:20])


def test_rejected_prompt_is_retried_short():
    from types import SimpleNamespace as NS

    calls = []

    def create(**kw):
        calls.append(kw)
        if len(calls) == 1:
            raise RuntimeError("Error code: 400 - prompt length must be 896 characters or fewer")  # noqa
        return verbose(gseg(" मुझे बुखार है"), language="Hindi")

    t = GroqTranscriber("k", client=NS(audio=NS(transcriptions=NS(create=create))), languages=["hi"])
    assert t.transcribe(AUDIO, context="पिछली बात " * 50, language="hi") == "मुझे बुखार है"
    assert len(calls) == 2 and len(calls[1]["prompt"]) <= 200


def test_transliteration_must_be_word_for_word():
    from app.hindi import same_words

    # The model "improved" the sentence (dropped and reworded words): rejected, the exact words are kept.
    reworded = '{"roman": "Bukhar hai", "english": "I have fever"}'
    out = GroqRenderer("k", client=FakeChat(reworded)).render("मुझे तीन दिन से बुखार है")
    assert out.roman.lower().startswith("mujhe") and len(out.roman.split()) == 6
    assert out.english == "I have fever"
    assert same_words("मुझे तीन दिन से बुखार है", "Mujhe teen din se bukhar hai")


def test_assistant_speaks_as_a_woman_in_hindi():
    from app.interview import SYSTEM_PROMPT, line

    hi = line("opening", "hi", "Mohsin")
    assert "पूछूँगी" in hi.speak and "पूछूँगा" not in hi.speak
    assert "poochhoongi" in hi.text
    assert "female" in SYSTEM_PROMPT and "पूछूँगी" in SYSTEM_PROMPT


def test_sarvam_voice_request_and_cache():
    import base64

    import httpx

    from app.voice import SarvamVoice, VoiceError

    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(200, json={"request_id": "r1", "audios": [base64.b64encode(b"RIFFwav").decode()]})

    voice = SarvamVoice("key", client=httpx.Client(transport=httpx.MockTransport(handler)))
    assert voice.speak("नमस्ते", "hi") == b"RIFFwav"
    assert voice.speak("नमस्ते", "hi") == b"RIFFwav"  # cached: one request
    assert len(calls) == 1
    import json as _json

    body = _json.loads(calls[0].content)
    assert calls[0].headers["api-subscription-key"] == "key"
    assert body["language_code"] == "hi-IN" and body["speaker"] == "ritu_hi_medical"
    assert body["model"] == "bulbul:v4-flash" and body["output_audio_codec"] == "wav"
    voice.speak("Hello", "en")
    assert _json.loads(calls[1].content)["speaker"] == "ritu_en_medical"

    def failing(request):
        return httpx.Response(400, json={"error": {"message": "bad speaker"}})

    bad = SarvamVoice("key", client=httpx.Client(transport=httpx.MockTransport(failing)))
    import pytest

    with pytest.raises(VoiceError, match="bad speaker"):
        bad.speak("x", "hi")


def test_english_interview_answers_are_verbatim_and_whole(fakes, store):
    from .conftest import FakeCleaner, silence

    transcriber, _ = fakes
    cleaner = FakeCleaner()
    with build_client(fakes, store, cleaner=cleaner) as c:
        sign_up(c)
        with c.websocket_connect("/ws/transcribe?mode=interview&lang=en") as ws:
            ws.receive_json()
            audio = tone(1.0) + silence(1.0) + tone(1.0)  # one answer with a pause in the middle
            for i in range(0, len(audio), 3200):
                ws.send_bytes(audio[i:i + 3200])
            ws.send_json({"type": "flush"})
            texts = []
            while (msg := ws.receive_json())["type"] != "flushed":
                texts.append(msg["text"])
            assert texts and all(t.startswith("segment ") for t in texts)  # exactly what Whisper heard
            ws.send_json({"type": "stop"})
            while ws.receive_json()["type"] != "done":
                pass
        assert cleaner.calls == [] and set(transcriber.languages) == {"en"}  # locked to English, never polished


def test_interview_segmenter_keeps_a_paused_answer_whole():
    from app.config import Settings
    from app.main import interview_segmenter

    from .conftest import energy_vad, silence

    seg = interview_segmenter(Settings(_env_file=None))
    seg.is_speech = energy_vad
    assert seg.feed(tone(2.0) + silence(1.5) + tone(2.0) + silence(1.0)) == []  # a mid-answer pause doesn't cut
    whole = seg.flush()
    assert whole is not None and whole.duration > 5


def test_sarvam_disk_cache_and_daily_budget(tmp_path):
    import base64

    import httpx
    import pytest

    from app.voice import SarvamVoice, VoiceError

    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(200, json={"audios": [base64.b64encode(b"RIFFwav").decode()]})

    def make():
        return SarvamVoice("key", client=httpx.Client(transport=httpx.MockTransport(handler)),
                           cache_dir=str(tmp_path / "voice"), daily_char_limit=20)

    make().speak("नमस्ते", "hi")
    assert make().speak("नमस्ते", "hi") == b"RIFFwav"  # a fresh instance (restart) reads the disk cache
    assert len(calls) == 1
    v = make()
    v.speak("0123456789", "en")
    with pytest.raises(VoiceError, match="budget"):
        v.speak("this line is far too long for today", "en")  # over the daily cap: browser voice instead
    assert len(calls) == 2


def test_hindi_voice_says_the_name_in_devanagari_but_screen_keeps_it(fakes, store):
    with build_client(fakes, store) as c:
        sign_up(c)
        with c.websocket_connect("/ws/transcribe?mode=interview&lang=hi") as ws:
            sid = ws.receive_json()["session_id"]
            c.patch(f"/api/sessions/{sid}", json={"patient": {"name": "Mohsin Ismail Sidhpurwala"}})
            r = c.post(f"/api/sessions/{sid}/interview", json={"language": "hi"}).json()
            assert r["speak"].startswith("नमस्ते मोहसिन।")  # voice: the name in Hindi script
            assert r["question"].startswith("Namaste Mohsin.")  # screen: the name as typed
            assert "कृपया" not in r["speak"]  # everyday Hindi, not formal
            ws.send_json({"type": "stop"})
            while ws.receive_json()["type"] != "done":
                pass


def test_name_speller_only_trusts_devanagari():
    from app.hindi import NameSpeller

    good = NameSpeller("k", client=FakeChat('{"name": "मोहसिन"}'))
    assert good.spell("Mohsin") == "मोहसिन"
    bad = NameSpeller("k", client=FakeChat('{"name": "Mohsin"}'))
    assert bad.spell("Mohsin") == "Mohsin"  # not Devanagari: keep the typed name
