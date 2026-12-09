import pytest

from app import vocabulary as vocab
from app.transcriber import build_prompt

from .conftest import build_client, sign_up, silence, tone
from .test_api import record

NAME = vocab.name_terms("Dr. Mohsin Ismail Sidhpurwala")


@pytest.mark.parametrize(
    "heard, expected",
    [
        ("Hello, my name is Mohasin Ismail Sidhpurwala.", "Hello, my name is Mohsin Ismail Sidhpurwala."),
        ("Patient Mohsin Siddhpurwala, 32 years old.", "Patient Mohsin Sidhpurwala, 32 years old."),
        ("Doctor Mohsen Ismael Sid pur wala here.", "Doctor Mohsin Ismail Sidhpurwala here."),  # split into 3
        ("mr. sidhpur wala", "mr. Sidhpurwala"),
    ],
)
def test_name_is_spelled_exactly(heard, expected):
    assert vocab.apply(heard, NAME) == expected


@pytest.mark.parametrize(
    "text",
    [
        "I sent you an email about the mission, it was smaller and similar.",
        "Take this medicine more often, and come back on Monday.",
        "No fever, mild cough since Sunday.",
    ],
)
def test_ordinary_speech_is_untouched(text):
    assert vocab.apply(text, NAME + ["Telmisartan", "Apollo Clinic"]) == text


def test_doses_are_never_absorbed_into_a_term():
    out = vocab.apply("please take telmisartin 40 mg", ["Telmisartan"])
    assert out == "please take Telmisartan 40 mg"


def test_name_terms_strip_titles():
    assert vocab.name_terms("Dr. Asha Rao") == ["Asha Rao"]
    assert vocab.name_terms("") == []


def test_normalize_dedupes_and_bounds():
    assert vocab.normalize(["  Mohsin  ", "mohsin", "", "Apollo   Clinic"]) == ["Mohsin", "Apollo Clinic"]
    assert len(vocab.normalize([f"t{i}" for i in range(1000)])) == vocab.MAX_TERMS


def test_new_words_from_a_correction():
    assert vocab.new_words("my name is Mohasin", "My name is Mohsin, from Apollo.") == ["Mohsin", "Apollo"]
    assert vocab.new_words("take 40 mg", "take 50 mg") == []  # numbers are not vocabulary


def test_vocabulary_goes_into_the_whisper_prompt():
    prompt = build_prompt("Earlier words.", ["en"], NAME + ["Telmisartan"])
    assert "Names and terms: Mohsin Ismail Sidhpurwala, Telmisartan." in prompt
    assert prompt.endswith("Earlier words.") and len(prompt) <= 880


# ---------------------------------------------------------------------- through the app
def test_live_transcript_uses_account_name_and_vocabulary(fakes, store):
    transcriber, _ = fakes
    with build_client(fakes, store) as c:
        c.post("/api/signup", json={"email": "m@example.com", "password": "correct horse battery",
                                    "name": "Dr. Mohsin Ismail Sidhpurwala"})
        assert c.put("/api/account/vocabulary", json={"terms": ["Telmisartan", "telmisartan"]}).json()["terms"] == [
            "Telmisartan"
        ]
        transcriber.replies = ["my name is Mohasin Ismail Siddhpurwala, starting telmisartin 40 mg"]
        sid, msgs = record(c, tone(1.0) + silence(1.0))
        seg = next(m for m in msgs if m["type"] == "segment")
        assert seg["text"] == "my name is Mohsin Ismail Sidhpurwala, starting Telmisartan 40 mg"
        assert seg["raw_text"] == "my name is Mohasin Ismail Siddhpurwala, starting telmisartin 40 mg"  # kept for audit
        assert transcriber.vocabularies[0] == ["Mohsin Ismail Sidhpurwala", "Telmisartan"]


def test_clinician_can_correct_a_segment_and_words_are_remembered(client):
    sid, _ = record(client, tone(1.0) + silence(1.0))
    seg = client.get(f"/api/sessions/{sid}").json()["segments"][0]
    r = client.patch(f"/api/sessions/{sid}/segments/{seg['id']}",
                     json={"text": "  Patient   Mohsin Sidhpurwala has fever. "})
    assert r.status_code == 200
    body = r.json()
    assert body["text"] == "Patient Mohsin Sidhpurwala has fever."
    assert body["remembered"] == ["Mohsin", "Sidhpurwala"]  # everyday words like "Patient" are skipped
    after = client.get(f"/api/sessions/{sid}").json()["segments"][0]
    assert after["text"] == "Patient Mohsin Sidhpurwala has fever." and after["edited"] is True
    assert after["raw_text"] == "segment 1"
    assert client.get("/api/account/vocabulary").json()["terms"] == ["Mohsin", "Sidhpurwala"]
    # The note is generated from the corrected transcript.
    client.post(f"/api/sessions/{sid}/summary")
    assert "segment_edit" in [e["action"] for e in client.get("/api/audit").json()]


def test_edit_without_remembering(client):
    sid, _ = record(client, tone(1.0) + silence(1.0))
    seg_id = client.get(f"/api/sessions/{sid}").json()["segments"][0]["id"]
    r = client.patch(f"/api/sessions/{sid}/segments/{seg_id}", json={"text": "Zyloprim", "remember": False})
    assert r.json()["remembered"] == []
    assert client.get("/api/account/vocabulary").json()["terms"] == []


def test_segment_edit_validation_and_isolation(fakes, store):
    with build_client(fakes, store) as alice, build_client(fakes, store) as bob:
        sign_up(alice, email="alice@example.com")
        sign_up(bob, email="bob@example.com")
        sid, _ = record(alice, tone(1.0) + silence(1.0))
        seg_id = alice.get(f"/api/sessions/{sid}").json()["segments"][0]["id"]
        assert bob.patch(f"/api/sessions/{sid}/segments/{seg_id}", json={"text": "x"}).status_code == 404
        assert alice.patch(f"/api/sessions/{sid}/segments/999", json={"text": "x"}).status_code == 404
        assert alice.patch(f"/api/sessions/{sid}/segments/{seg_id}", json={"text": "   "}).status_code == 422
        assert alice.patch(f"/api/sessions/{sid}/segments/{seg_id}", json={"text": ""}).status_code == 422
        assert alice.get(f"/api/sessions/{sid}").json()["segments"][0]["text"] == "segment 1"


def test_polish_never_overwrites_a_manual_edit(store):
    user = store.create_user("a@example.com", "", "h")
    sid = store.create_session(user.id)
    from app.schemas import TranscriptSegment

    seg_id = store.add_segment(sid, TranscriptSegment(start=0, end=1, text="raw", raw_text="raw"))
    store.edit_segment(sid, user.id, seg_id, "Fixed by hand")
    assert store.update_segment_text(seg_id, "Polished", expected="raw") is False
    assert store.get_session(sid, user.id).segments[0].text == "Fixed by hand"


@pytest.mark.parametrize(
    "heard, expected",
    [
        ("Please continue tell Misartan 40 mg", "Please continue telmisartan 40 mg"),  # not Losartan
        ("start her on azithro my sin five hundred", "start her on azithromycin five hundred"),
        ("I've been taking pan to pra zole forty", "I've been taking pantoprazole forty"),
        ("He takes metforming and a torvastatin at night.", "He takes metformin and atorvastatin at night."),
        ("uh a ml o deep in five once a day", "uh amlodipine five once a day"),
        ("Continue amlodipine and losartan, stop it if dizzy.", "Continue amlodipine and losartan, stop it if dizzy."),
    ],
)
def test_common_drug_names_are_spelled_exactly(heard, expected):
    assert vocab.apply(heard, []) == expected


@pytest.mark.parametrize(
    "text",
    [
        "I have a headache and some dizziness since Tuesday, my mother has diabetes too.",
        "Please sit down, open your mouth and say ah. Any vomiting or loose motions?",
        "We will do a blood test, an ultrasound and maybe an x-ray of the chest.",
        "Drink more water, take rest, avoid oily food and come back on Friday.",
        "Mujhe teen din se bukhar hai aur sir mein bahut dard hai.",
    ],
)
def test_drug_list_leaves_conversation_alone(text):
    assert vocab.apply(text, []) == text


def test_clinicians_spelling_beats_the_drug_list():
    assert vocab.apply("start Telmisartan-H", ["Telmisartan-H"]) == "start Telmisartan-H"
    assert vocab.apply("give paracitamol", ["Paracetamol"]) == "give Paracetamol"
