import numpy as np
import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.schemas import ClinicalSummary, Medication
from app.storage import Store
from app.vad import SpeechSegmenter

RATE = 16_000
PASSWORD = "correct horse battery"


def tone(seconds: float, amplitude: int = 3000) -> bytes:
    """A 'speech' stand-in: non-zero samples."""
    n = int(RATE * seconds)
    t = np.arange(n) / RATE
    return (amplitude * np.sin(2 * np.pi * 220 * t)).astype("<i2").tobytes()


def silence(seconds: float) -> bytes:
    return np.zeros(int(RATE * seconds), dtype="<i2").tobytes()


def energy_vad(frame: bytes) -> bool:
    """Deterministic VAD for tests: a frame is speech if it has any energy."""
    return bool(np.abs(np.frombuffer(frame, dtype="<i2")).max() > 500)


def make_segmenter(**kw) -> SpeechSegmenter:
    return SpeechSegmenter(sample_rate=RATE, is_speech=energy_vad, **kw)


class FakeTranscriber:
    def __init__(self):
        self.calls = 0
        self.contexts: list[str] = []
        self.vocabularies: list[list[str]] = []
        self.replies: list[str] = []  # queued transcripts; "segment N" when empty

    def transcribe(self, pcm: bytes, context: str = "", vocabulary=(), language=None) -> str:
        self.calls += 1
        self.languages = getattr(self, "languages", []) + [language]
        self.contexts.append(context)
        self.vocabularies.append(list(vocabulary))
        return self.replies.pop(0) if self.replies else f"segment {self.calls}"


class FakeCleaner:
    """Polishes like the real cleaner would: capitalises and adds a full stop."""

    def __init__(self):
        self.calls: list[tuple[str, str]] = []

    def clean(self, text: str, context: str = "", vocabulary=()) -> str:
        self.calls.append((text, context))
        return text[:1].upper() + text[1:] + "."


class FakeInterviewer:
    """Asks queued follow-up questions, then ends; records the conversations it was shown."""

    def __init__(self):
        from app.interview import Turn

        self.turns = [Turn(question="How long have you had it?"), Turn(question="Any allergies?"), Turn(done=True)]
        self.conversations: list[str] = []

    def next_turn(self, conversation: str, language: str):
        from app.interview import Turn

        self.conversations.append(conversation)
        return self.turns.pop(0) if self.turns else Turn(done=True)


class FakeChooser:
    """Picks queued medicines (by name) for the suggestion step; records the notes it saw."""

    def __init__(self, picks=None):
        self.picks = picks if picks is not None else [{"name": "Paracetamol", "use": "fever"}]
        self.notes: list[str] = []

    def choose(self, note: str) -> list[dict]:
        self.notes.append(note)
        return self.picks


class FakeRenderer:
    """Hindi -> English letters + English, for tests."""

    def render(self, text: str, context: str = ""):
        from app.hindi import Rendered

        return Rendered(f"roman({text})", f"english({text})")


class FakeSpeller:
    """Names in Devanagari for the Hindi voice, without the network."""

    def spell(self, name: str) -> str:
        return {"Mohsin": "मोहसिन"}.get(name, name)


class FakeSummarizer:
    def __init__(self):
        self.last_transcript = None

    def summarize(self, transcript: str) -> ClinicalSummary:
        self.last_transcript = transcript
        return ClinicalSummary(
            chief_complaint="Headache for 3 days",
            medications=[Medication(name="Paracetamol", dose="500 mg", frequency="twice daily")],
            plan=["Hydration", "Review in 1 week"],
        )


@pytest.fixture
def fakes():
    return FakeTranscriber(), FakeSummarizer()


@pytest.fixture
def cleaner():
    return FakeCleaner()


@pytest.fixture
def store():
    return Store(":memory:")


def build_client(fakes, store, cleaner=None, interviewer=None, chooser=None, **settings):
    transcriber, summarizer = fakes
    app = create_app(
        interviewer=interviewer or FakeInterviewer(),
        chooser=chooser or FakeChooser(),
        renderer=FakeRenderer(),
        name_speller=FakeSpeller(),
        settings=Settings(groq_api_key="test", database_path=":memory:", transcript_cleanup=False,
                          _env_file=None, **settings),
        transcriber=transcriber,
        summarizer=summarizer,
        cleaner=cleaner,
        store=store,
        segmenter_factory=make_segmenter,
        warm_up=False,
    )
    return TestClient(app)


def sign_up(client: TestClient, email: str = "doctor@example.com", password: str = PASSWORD, **extra):
    return client.post("/api/signup", json={"email": email, "password": password, "name": "Dr. Test", **extra})


@pytest.fixture
def anon_client(fakes, store):
    with build_client(fakes, store) as c:
        yield c


@pytest.fixture
def client(fakes, store, cleaner):
    """A signed-in clinician."""
    with build_client(fakes, store, cleaner) as c:
        assert sign_up(c).status_code == 201
        yield c
