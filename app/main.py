"""MedScribe API: live medical transcription over WebSocket plus AI clinical summaries, for many clinicians.

WebSocket protocol (``/ws/transcribe``, requires a signed-in cookie; ``?mode=interview`` records a patient
talking to the interview avatar, so every segment is labelled as the patient's):
  server -> {"type": "session", "session_id": "..."}               on connect
  client -> binary frames: 16 kHz mono int16 little-endian PCM      while recording
  server -> {"type": "segment", "id": 1, "start": 1.2, "end": 4.8, "text": "...", "raw_text": "..."}
                                                                     per speech segment, as Whisper heard it
  server -> {"type": "segment_update", "id": 1, "text": "..."}       the polished text, a moment later
  server -> {"type": "error", "message": "..."}                     on a recoverable problem
  client -> {"type": "flush"}                                        close the current phrase now (the patient
  server -> {"type": "flushed"}                                      finished an answer); acknowledged once
                                                                     everything said so far is transcribed
  client -> {"type": "stop"}                                         when recording ends
  server -> {"type": "done", "session_id": "..." | null}             after the last segment
                                                                     (null: no speech, session discarded)
"""

from __future__ import annotations

import asyncio
import json
import logging
import threading
import time
from collections.abc import Callable
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Request, Response, WebSocket, WebSocketDisconnect
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import security
from . import vocabulary as vocab
from .cleanup import Cleaner, GroqCleaner
from .config import Settings, get_settings
from .hindi import GroqRenderer, NameSpeller, Renderer, transliterate
from .interview import (
    GroqInterviewer,
    Interviewer,
    InterviewReply,
    InterviewRequest,
    closing,
    first_name,
    line,
    next_reply,
)
from .report import build_report, report_date, report_filename, report_markdown
from .schemas import (
    NOT_MENTIONED,
    AccountDelete,
    AuditEvent,
    ClinicalSummary,
    ClinicProfile,
    LoginRequest,
    PasswordChange,
    SegmentEdit,
    SessionListItem,
    SessionOut,
    SessionUpdate,
    SignupRequest,
    SummaryUpdate,
    TranscriptSegment,
    User,
    Vocabulary,
)
from .storage import Store
from .suggest import Chooser, GroqChooser, suggest
from .summarizer import GroqSummarizer, Summarizer, SummaryError
from .transcriber import GroqTranscriber, Transcriber, WhisperTranscriber
from .vad import Segment, SpeechSegmenter
from .voice import SarvamVoice

log = logging.getLogger("medscribe")
STATIC_DIR = Path(__file__).resolve().parent.parent / "static"
MAX_CHUNK_BYTES = 64 * 1024  # the browser sends ~3.2 kB every 100 ms; anything far larger is abuse
MAX_BODY_BYTES = 1024 * 1024  # JSON bodies (an edited note is a few kB)
WS_POLICY_VIOLATION = 1008
WS_UNAUTHORIZED = 4401
WS_BUSY = 4409
WS_QUOTA = 4429
VERSION = "2.1.0"
INTERVIEW_NOTE = (
    "[This is a patient interview with an automated intake assistant before seeing the doctor. Lines starting "
    "'Assistant:' are the assistant's questions, not facts. Record only what the patient says. There was no "
    "examination or treatment decision. Set assessment to \"Pending clinician assessment\". Keep "
    "patient-reported measurements in the history. Leave clinician findings, diagnosis and treatment fields empty.]\n"
)


class TTSRequest(BaseModel):
    text: str = Field(min_length=1, max_length=600)
    language: str = Field(default="en", pattern="^(en|hi)$")


def default_segmenter_factory(settings: Settings) -> Callable[[], SpeechSegmenter]:
    return lambda: SpeechSegmenter(
        sample_rate=settings.sample_rate,
        frame_ms=settings.vad_frame_ms,
        padding_ms=settings.vad_padding_ms,
        silence_ms=settings.vad_silence_ms,
        min_speech_ms=settings.vad_min_speech_ms,
        max_segment_s=settings.vad_max_segment_s,
        min_segment_s=settings.vad_min_segment_s,
        long_silence_ms=settings.vad_long_silence_ms,
        aggressiveness=settings.vad_aggressiveness,
    )


def interview_segmenter(settings: Settings) -> SpeechSegmenter:
    """Interview answers are transcribed whole: the browser flushes when the patient has finished, so the
    segment only closes early on a very long pause or near Whisper's 30 s window. Whisper is markedly more
    accurate on a complete answer than on fragments cut at every breath."""
    return SpeechSegmenter(
        sample_rate=settings.sample_rate,
        frame_ms=settings.vad_frame_ms,
        padding_ms=settings.vad_padding_ms,
        silence_ms=settings.vad_silence_ms,
        min_speech_ms=min(180, settings.vad_min_speech_ms),  # Keep brief Hindi answers like हाँ and नहीं.
        max_segment_s=28.0,
        min_segment_s=28.0,
        long_silence_ms=6000,
        aggressiveness=settings.vad_aggressiveness,
    )


def default_transcriber(settings: Settings) -> Transcriber | None:
    if settings.stt_provider == "local":
        return WhisperTranscriber(
            settings.whisper_model,
            settings.whisper_device,
            settings.whisper_compute_type,
            settings.languages,
            beam_size=settings.whisper_beam_size,
            no_speech_threshold=settings.whisper_no_speech_threshold,
        )
    if not settings.groq_api_key:
        return None
    return GroqTranscriber(
        settings.groq_api_key,
        settings.groq_stt_model,
        settings.languages,
        sample_rate=settings.sample_rate,
        no_speech_threshold=settings.whisper_no_speech_threshold,
        models={"hi": settings.groq_stt_model_interview, "en": settings.groq_stt_model_interview},
    )


def stt_model_name(settings: Settings) -> str:
    return settings.whisper_model if settings.stt_provider == "local" else settings.groq_stt_model


def configure_logging(level: str) -> None:
    # uvicorn only configures its own loggers; without this the app's messages are never printed.
    if not logging.getLogger().handlers:
        logging.basicConfig(level=level.upper(), format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    log.setLevel(level.upper())


def provider_error_message(exc: Exception) -> tuple[int, str]:
    """Turn provider exceptions into a short message the clinician can act on."""
    name = type(exc).__name__
    if name == "AuthenticationError":
        return 502, "The Groq API key was rejected. Check GROQ_API_KEY."
    if name == "RateLimitError":
        return 429, "The AI provider's rate limit was reached. Wait a minute and try again."
    if name in {"APITimeoutError", "APIConnectionError"}:
        return 504, "Could not reach the AI provider. Check the internet connection and try again."
    return 502, f"AI provider error ({name})."


def start_of_today_utc() -> datetime:
    now = datetime.now(timezone.utc)
    return now.replace(hour=0, minute=0, second=0, microsecond=0)


def create_app(
    settings: Settings | None = None,
    transcriber: Transcriber | None = None,
    summarizer: Summarizer | None = None,
    cleaner: Cleaner | None = None,
    interviewer: Interviewer | None = None,
    chooser: Chooser | None = None,
    renderer: Renderer | None = None,
    name_speller: NameSpeller | None = None,
    store: Store | None = None,
    segmenter_factory: Callable[[], SpeechSegmenter] | None = None,
    warm_up: bool = True,
) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings.log_level)
    transcriber = transcriber or default_transcriber(settings)
    if cleaner is None and settings.transcript_cleanup and settings.groq_api_key:
        cleaner = GroqCleaner(settings.groq_api_key, settings.cleanup_model)
    store = store or Store(settings.database_path)
    segmenter_factory_is_default = segmenter_factory is None
    segmenter_factory = segmenter_factory or default_segmenter_factory(settings)
    login_limiter = security.RateLimiter(max_events=10, window_s=300)
    summary_limiter = security.RateLimiter(max_events=settings.summaries_per_hour, window_s=3600)
    recording_users: set[str] = set()  # one live recording per account

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        if transcriber is None:
            log.error("Speech-to-text is not configured: set GROQ_API_KEY (or STT_PROVIDER=local)")
        if not settings.cookie_secure:
            log.warning("COOKIE_SECURE is false: fine on localhost, but set it to true when serving over HTTPS")
        # Load a local Whisper model in the background so the first recording doesn't wait for it.
        if warm_up and transcriber is not None and hasattr(transcriber, "warm_up"):

            def _warm() -> None:
                try:
                    started = time.perf_counter()
                    transcriber.warm_up()
                    log.info("Whisper model ready in %.1fs", time.perf_counter() - started)
                except Exception as exc:  # e.g. no internet on first run; retried on first segment
                    log.warning("Whisper warm-up failed: %s", exc)

            threading.Thread(target=_warm, daemon=True).start()
        yield

    app = FastAPI(title="MedScribe", version=VERSION, lifespan=lifespan)
    state: dict = {"summarizer": summarizer, "interviewer": interviewer, "chooser": chooser, "renderer": renderer,
                   "tts_blocked_until": 0.0, "voice": None}
    if settings.sarvam_api_key:
        state["voice"] = SarvamVoice(settings.sarvam_api_key, settings.sarvam_tts_model,
                                     {"hi": settings.sarvam_voice_hi, "en": settings.sarvam_voice_en},
                                     pace=settings.sarvam_pace,
                                     cache_dir=str(Path(settings.database_path).parent / "voice-cache")
                                     if settings.database_path != ":memory:" else None,
                                     daily_char_limit=settings.sarvam_daily_char_limit)

    # ------------------------------------------------------------------ middleware
    @app.middleware("http")
    async def guard(request: Request, call_next):
        path = request.url.path
        token = security.cookie_token(request)
        request.state.user = store.user_for_token(security.token_hash(token)) if token else None
        length = request.headers.get("content-length", "")
        if length.isdigit() and int(length) > MAX_BODY_BYTES:
            response: Response = JSONResponse({"detail": "Request too large"}, status_code=413)
        elif request.method not in security.SAFE_METHODS and not security.origin_allowed(
            request, settings.extra_origins
        ):
            response = JSONResponse({"detail": "Cross-site request blocked"}, status_code=403)
        elif not security.is_public(path) and request.state.user is None:
            response = JSONResponse({"detail": "Sign in required"}, status_code=401)
        else:
            response = await call_next(request)
        for name, value in security.SECURITY_HEADERS.items():
            response.headers.setdefault(name, value)
        if settings.cookie_secure:
            response.headers.setdefault("Strict-Transport-Security", security.HSTS)
        if path not in security.DOCS_PATHS:
            response.headers.setdefault("Content-Security-Policy", security.CSP)
        if path.startswith("/api/"):
            response.headers.setdefault("Cache-Control", "no-store")  # patient data must not be cached
        elif path.startswith("/static/"):
            # Always revalidate (the ETag makes that a cheap 304): without this a browser keeps running the old
            # script after a deploy, so fixes to the 3D doctor never reach returning visitors.
            response.headers.setdefault("Cache-Control", "no-cache")
        return response

    def current_user(request: Request) -> User:
        user = request.state.user
        if user is None:  # the middleware already blocks this; kept so routes never see None
            raise HTTPException(401, "Sign in required")
        return user

    def audit(request: Request, user_id: str | None, action: str, session_id: str | None = None,
              detail: str = "") -> None:
        store.audit(user_id, action, session_id, security.client_ip(request), detail)

    def get_summarizer() -> Summarizer:
        if state["summarizer"] is None:
            try:
                state["summarizer"] = GroqSummarizer(
                    settings.groq_api_key, settings.groq_model, settings.llm_temperature
                )
            except SummaryError as exc:
                raise HTTPException(503, f"{exc}. Add it to .env and restart the server.") from exc
        return state["summarizer"]

    def get_interviewer() -> Interviewer:
        if state["interviewer"] is None:
            if not settings.groq_api_key:
                raise HTTPException(503, "GROQ_API_KEY is not set. Add it to .env and restart the server.")
            state["interviewer"] = GroqInterviewer(settings.groq_api_key, settings.groq_model)
        return state["interviewer"]

    name_speller = name_speller or NameSpeller(settings.groq_api_key, settings.cleanup_model)

    def get_renderer() -> Renderer:
        if state["renderer"] is None:
            # The bigger model: an exact English meaning matters more here than a few hundred milliseconds.
            state["renderer"] = GroqRenderer(settings.groq_api_key, settings.groq_model)
        return state["renderer"]

    def get_chooser() -> Chooser:
        if state["chooser"] is None:
            state["chooser"] = GroqChooser(settings.groq_api_key, settings.groq_model)
        return state["chooser"]

    def require_session(session_id: str, user: User) -> SessionOut:
        session = store.get_session(session_id, user.id)
        if session is None:
            raise HTTPException(404, "Session not found")
        return session

    def user_terms(user: User) -> list[str]:
        """The clinician's own name plus their saved vocabulary, spelled exactly as they wrote it."""
        return vocab.normalize(vocab.name_terms(user.name) + store.get_vocabulary(user.id))

    def set_auth_cookie(response: Response, user: User, remember_me: bool) -> None:
        token = security.new_token()
        hours = settings.remembered_session_hours if remember_me else settings.session_hours
        store.create_auth_session(security.token_hash(token), user.id, hours)
        response.set_cookie(
            security.COOKIE_NAME,
            token,
            max_age=hours * 3600,
            httponly=True,
            samesite="strict",
            secure=settings.cookie_secure,
            path="/",
        )

    # ------------------------------------------------------------------ accounts
    @app.get("/api/auth")
    def auth_status(request: Request) -> dict:
        user: User | None = request.state.user
        return {
            "authenticated": user is not None,
            "user": user.model_dump() if user else None,
            "signup_allowed": settings.allow_signup,
        }

    @app.post("/api/signup", status_code=201)
    def signup(body: SignupRequest, request: Request, response: Response) -> User:
        if not settings.allow_signup:
            raise HTTPException(403, "Sign-up is closed on this server. Ask the administrator for an account.")
        ip = security.client_ip(request)
        if login_limiter.blocked(f"ip:{ip}"):
            raise HTTPException(429, "Too many attempts. Try again in a few minutes.")
        user = store.create_user(body.email, body.name, security.hash_password(body.password))
        if user is None:
            raise HTTPException(409, "An account with this email already exists. Sign in instead.")
        set_auth_cookie(response, user, body.remember_me)
        audit(request, user.id, "signup")
        log.info("New account %s", user.id)
        return user

    @app.post("/api/login")
    def login(body: LoginRequest, request: Request, response: Response) -> User:
        ip, email = security.client_ip(request), body.email.strip().lower()
        if login_limiter.blocked(f"ip:{ip}") or login_limiter.blocked(f"email:{email}"):
            raise HTTPException(429, "Too many failed attempts. Try again in a few minutes.")
        found = store.user_credentials(email)
        # Always run one hash check so an unknown email takes as long as a wrong password.
        ok = security.verify_password(body.password, found[1] if found else security.DUMMY_HASH)
        if not (found and ok):
            login_limiter.hit(f"ip:{ip}")
            login_limiter.hit(f"email:{email}")
            audit(request, found[0].id if found else None, "login_failed", detail=email if not found else "")
            log.warning("Failed login from %s", ip)
            raise HTTPException(401, "Incorrect email or password")
        user = found[0]
        login_limiter.reset(f"email:{email}")
        set_auth_cookie(response, user, body.remember_me)
        audit(request, user.id, "login")
        return user

    @app.post("/api/logout")
    def logout(request: Request, response: Response) -> dict:
        token = security.cookie_token(request)
        if token:
            store.delete_auth_session(security.token_hash(token))
        if request.state.user:
            audit(request, request.state.user.id, "logout")
        response.delete_cookie(security.COOKIE_NAME, path="/", httponly=True,
                               secure=settings.cookie_secure, samesite="strict")
        return {"authenticated": False}

    @app.get("/api/me")
    def me(user: User = Depends(current_user)) -> User:
        return user

    @app.post("/api/account/password")
    def change_password(body: PasswordChange, request: Request, user: User = Depends(current_user)) -> dict:
        if login_limiter.blocked(f"pw:{user.id}"):
            raise HTTPException(429, "Too many failed attempts. Try again in a few minutes.")
        if not security.verify_password(body.current_password, store.password_hash(user.id) or ""):
            login_limiter.hit(f"pw:{user.id}")
            raise HTTPException(403, "The current password is incorrect")
        store.set_password(user.id, security.hash_password(body.new_password))
        store.delete_other_auth_sessions(user.id, security.token_hash(security.cookie_token(request)))
        audit(request, user.id, "password_change")
        return {"ok": True}

    @app.delete("/api/account", status_code=204)
    def delete_account(body: AccountDelete, request: Request, response: Response,
                       user: User = Depends(current_user)) -> None:
        if not security.verify_password(body.password, store.password_hash(user.id) or ""):
            raise HTTPException(403, "The password is incorrect")
        audit(request, user.id, "account_delete")  # audit rows outlive the account by design
        store.delete_user(user.id)
        response.delete_cookie(security.COOKIE_NAME, path="/")
        log.info("Deleted account %s and all its data", user.id)

    @app.get("/api/account/vocabulary")
    def get_vocabulary(user: User = Depends(current_user)) -> dict:
        return {"terms": store.get_vocabulary(user.id), "name_terms": vocab.name_terms(user.name)}

    @app.put("/api/account/vocabulary")
    def put_vocabulary(body: Vocabulary, request: Request, user: User = Depends(current_user)) -> dict:
        terms = vocab.normalize(body.terms)
        store.set_vocabulary(user.id, terms)
        audit(request, user.id, "vocabulary_update", detail=f"{len(terms)} terms")
        return {"terms": terms, "name_terms": vocab.name_terms(user.name)}

    @app.get("/api/account/profile", response_model=ClinicProfile)
    def get_profile(user: User = Depends(current_user)) -> ClinicProfile:
        profile = store.get_profile(user.id)
        if not profile.doctor_name:
            profile.doctor_name = user.name
        return profile

    @app.put("/api/account/profile", response_model=ClinicProfile)
    def put_profile(body: ClinicProfile, request: Request, user: User = Depends(current_user)) -> ClinicProfile:
        store.set_profile(user.id, body)
        audit(request, user.id, "profile_update")
        return body

    @app.get("/api/audit", response_model=list[AuditEvent])
    def audit_log(user: User = Depends(current_user)) -> list[AuditEvent]:
        return store.audit_events(user.id)

    # ------------------------------------------------------------------ REST
    @app.get("/health")
    def health() -> dict:
        return {
            "status": "ok",
            "version": VERSION,
            "stt_provider": settings.stt_provider,
            "stt_model": stt_model_name(settings),
            "stt_ready": transcriber is not None and bool(getattr(transcriber, "ready", True)),
            "transcript_cleanup": cleaner is not None,
            "voice": "sarvam" if state["voice"] else "browser",
            "llm_model": settings.groq_model,
            "llm_configured": bool(settings.groq_api_key) or summarizer is not None,
        }

    @app.get("/api/sessions", response_model=list[SessionListItem])
    def list_sessions(user: User = Depends(current_user)) -> list[SessionListItem]:
        return store.list_sessions(user.id)

    @app.get("/api/sessions/{session_id}", response_model=SessionOut)
    def get_session(session_id: str, request: Request, user: User = Depends(current_user)) -> SessionOut:
        session = require_session(session_id, user)
        audit(request, user.id, "session_view", session_id)
        return session

    @app.patch("/api/sessions/{session_id}", response_model=SessionOut)
    def update_session(session_id: str, body: SessionUpdate, request: Request,
                       user: User = Depends(current_user)) -> SessionOut:
        require_session(session_id, user)
        if body.title is not None:
            store.set_title(session_id, user.id, body.title)
            audit(request, user.id, "session_rename", session_id)
        if body.patient is not None:
            store.set_patient(session_id, user.id, body.patient)
            audit(request, user.id, "patient_update", session_id)
        return require_session(session_id, user)

    @app.delete("/api/sessions/{session_id}", status_code=204)
    def delete_session(session_id: str, request: Request, user: User = Depends(current_user)) -> None:
        if not store.delete_session(session_id, user.id):
            raise HTTPException(404, "Session not found")
        audit(request, user.id, "session_delete", session_id)
        log.info("Deleted session %s", session_id)

    @app.patch("/api/sessions/{session_id}/segments/{segment_id}")
    def edit_segment(session_id: str, segment_id: int, body: SegmentEdit, request: Request,
                     user: User = Depends(current_user)) -> dict:
        """A clinician's correction of one transcript line; new words can be remembered for next time."""
        text = " ".join(body.text.split())
        if not text:
            raise HTTPException(422, "The segment text cannot be empty")
        before = store.edit_segment(session_id, user.id, segment_id, text)
        if before is None:
            raise HTTPException(404, "Segment not found")
        remembered: list[str] = []
        if body.remember:
            saved = store.get_vocabulary(user.id)
            known = {t.lower() for t in saved + vocab.words_of(saved)}
            remembered = [w for w in vocab.new_words(before, text) if w.lower() not in known]
            if remembered:
                store.set_vocabulary(user.id, vocab.normalize(saved + remembered))
        audit(request, user.id, "segment_edit", session_id)
        return {"id": segment_id, "text": text, "edited": True, "remembered": remembered}

    @app.post("/api/sessions/{session_id}/summary", response_model=ClinicalSummary)
    async def summarize(session_id: str, request: Request, user: User = Depends(current_user)) -> ClinicalSummary:
        session = require_session(session_id, user)
        if not session.transcript.strip():
            raise HTTPException(400, "Transcript is empty — record some speech first")
        if summary_limiter.blocked(user.id):
            limit = settings.summaries_per_hour
            raise HTTPException(429, f"Summary limit reached ({limit} per hour). Try again later.")
        llm = get_summarizer()
        summary_limiter.hit(user.id)
        started = time.perf_counter()
        transcript = session.transcript
        intake_only = session.kind == "interview" and not any(s.speaker == "clinician" for s in session.segments)
        if session.kind == "interview":
            p = session.patient
            who = ", ".join(x for x in [p.age and f"age {p.age}", p.sex] if x)
            instructions = INTERVIEW_NOTE if intake_only else (
                "[Intake followed by clinician dictation. Use Clinician: lines to document the examination, "
                "assessment and plan explicitly stated. Attribute Patient: answers to the patient. Do not infer "
                "clinical findings or decisions from patient answers or assistant questions.]\n"
            )
            transcript = instructions + (f"[Patient: {who}]\n" if who else "") + session.intake_transcript()
        try:
            summary = await run_in_threadpool(llm.summarize, transcript)
        except SummaryError as exc:
            raise HTTPException(502, f"Summary failed: {exc}") from exc
        except Exception as exc:  # network / auth errors from the LLM provider
            log.exception("LLM call failed")
            status, message = provider_error_message(exc)
            raise HTTPException(status, message) from exc
        if session.kind == "interview":
            # An automated intake has no clinician exam or treatment decision. Keep reported history and
            # let the clinician fill in these sections during review.
            summary.date_of_birth = session.patient.date_of_birth or summary.date_of_birth
            summary.occupation = session.patient.occupation or summary.occupation
            summary.requested_by = session.patient.requested_by or summary.requested_by
            if summary.reason_for_report.strip() in {"", NOT_MENTIONED}:
                summary.reason_for_report = "Pre-consultation patient intake for clinician review."
        if intake_only:
            summary.vital_signs = {}
            summary.vitals_and_findings = []
            summary.general_appearance = NOT_MENTIONED
            summary.physical_examination = []
            summary.mental_status = NOT_MENTIONED
            summary.assessment = "Pending clinician assessment"
            summary.icd_code = NOT_MENTIONED
            summary.differential_diagnoses = []
            summary.ruled_out_diagnoses = []
            summary.clinical_reasoning = NOT_MENTIONED
            summary.plan = []
            summary.prescribed_medications = []
            summary.history_status.pop("prescribed_medications", None)
        summary.report_date = report_date(settings.clinic_timezone)
        summary.signing_date = NOT_MENTIONED
        if store.get_profile(user.id).medicine_suggestions:
            picked = await run_in_threadpool(suggest, get_chooser(), summary, session.patient, session.transcript)
            summary.suggested_medicines, summary.suggestion_note = picked.medicines, picked.note
        if not store.save_summary(session_id, user.id, summary, reviewed=False):
            raise HTTPException(404, "Session not found")  # deleted while the note was being written
        audit(request, user.id, "summary_generate", session_id)
        log.info("Summary for %s generated in %.1fs", session_id, time.perf_counter() - started)
        return summary

    @app.put("/api/sessions/{session_id}/summary", response_model=SessionOut)
    def save_summary(session_id: str, body: SummaryUpdate, request: Request,
                     user: User = Depends(current_user)) -> SessionOut:
        """Save the clinician's edited note and mark whether it has been reviewed."""
        if not store.save_summary(session_id, user.id, body.summary, reviewed=body.reviewed):
            raise HTTPException(404, "Session not found")
        audit(request, user.id, "summary_review" if body.reviewed else "summary_edit", session_id)
        return require_session(session_id, user)

    @app.post("/api/sessions/{session_id}/interview", response_model=InterviewReply)
    async def interview_turn(session_id: str, body: InterviewRequest, request: Request,
                             user: User = Depends(current_user)) -> InterviewReply:
        """The avatar's next line: the opening question, a follow-up, or the closing (``done``)."""
        session = require_session(session_id, user)
        asked = [s for s in session.segments if s.speaker == "assistant"]
        trailing = 0  # assistant lines since the patient last spoke
        for s in reversed(session.segments):
            if s.speaker != "assistant":
                break
            trailing += 1
        if asked and trailing >= 2:  # asked twice with no answer: wrap up rather than loop
            reply = InterviewReply(question=closing(body.language, session.patient.name), done=True,
                                   follow_ups=max(0, len(asked) - 1))
        else:
            try:
                spoken = ""
                if body.language == "hi" and session.patient.name and settings.groq_api_key:
                    spoken = await run_in_threadpool(name_speller.spell, first_name(session.patient.name))
                p = session.patient
                about = ", ".join(x for x in [p.sex, p.age and f"age {p.age}"] if x)
                previous = store.get_session(session.follow_up_of, user.id) if session.follow_up_of else None
                if previous and not asked:
                    reply = InterviewReply.of(line("follow_up", body.language, p.name, spoken))
                else:
                    conversation = ""
                    if asked:
                        metadata = f"[Patient: {about}]\n" if about else ""
                        if previous and (
                            not previous.patient.name or previous.patient.name.casefold() == p.name.casefold()
                        ):
                            concern = previous.summary.chief_complaint if previous.summary else ""
                            if not concern or concern == NOT_MENTIONED:
                                concern = next((s.text for s in previous.segments if s.speaker == "patient"), "")
                            if concern:
                                history = json.dumps(" ".join(concern.split())[:300], ensure_ascii=False)
                                metadata += f"[Previous-visit concern, context only: {history}]\n"
                        conversation = metadata + session.intake_transcript(max_segments=32)
                    reply = await run_in_threadpool(
                        next_reply, get_interviewer() if asked else None, conversation,
                        max(0, len(asked) - 1), body.language, p.name, trailing == 0, spoken,
                    )
            except HTTPException:
                raise
            except Exception as exc:
                log.exception("Interview turn failed")
                status, message = provider_error_message(exc)
                raise HTTPException(status, message) from exc
        store.add_segment(session_id, TranscriptSegment(start=body.at, end=body.at, text=reply.question,
                                                        raw_text=reply.speak or reply.question, speaker="assistant",
                                                        translation=reply.translation))
        if reply.urgent:
            audit(request, user.id, "interview_urgent", session_id)
            log.warning("Interview %s flagged urgent", session_id)
        return reply

    @app.get("/api/sessions/{session_id}/report.pdf")
    async def report_pdf(session_id: str, request: Request, user: User = Depends(current_user)) -> Response:
        session = require_session(session_id, user)
        if session.summary is None:
            raise HTTPException(400, "Generate the summary first")
        pdf = await run_in_threadpool(build_report, session, store.get_profile(user.id), user.name or user.email,
                                      settings.clinic_timezone)
        audit(request, user.id, "report_download", session_id)
        name = report_filename(session)
        return Response(pdf, media_type="application/pdf", headers={
            "Content-Disposition": f'attachment; filename="{name}"; filename*=UTF-8\'\'{name}',
        })

    @app.post("/api/tts")
    async def tts(body: TTSRequest, user: User = Depends(current_user)) -> Response:
        """The assistant's natural voice: Sarvam (Hindi and English), else Groq (English). 503 = browser voice."""
        if summary_limiter.blocked(f"tts:{user.id}"):
            raise HTTPException(429, "Too many voice requests")
        summary_limiter.hit(f"tts:{user.id}")
        if state["voice"] is not None:
            try:
                audio = await run_in_threadpool(state["voice"].speak, body.text, body.language)
            except Exception as exc:
                log.warning("Sarvam voice failed: %s", str(exc)[:200])
                raise HTTPException(503, "Server voice unavailable; use the browser voice") from exc
            return Response(audio, media_type="audio/wav", headers={"Cache-Control": "no-store"})
        if body.language != "en" or not settings.groq_api_key or time.monotonic() < state["tts_blocked_until"]:
            raise HTTPException(503, "Server voice unavailable; use the browser voice")

        def speak() -> bytes:
            from groq import Groq

            client = Groq(api_key=settings.groq_api_key, timeout=20.0, max_retries=1)
            return client.audio.speech.create(model=settings.tts_model, voice=settings.tts_voice,
                                              input=body.text, response_format="wav").read()

        try:
            audio = await run_in_threadpool(speak)
        except Exception as exc:
            # e.g. the model's terms are not accepted yet: don't retry for a while, the browser voice works.
            state["tts_blocked_until"] = time.monotonic() + 600
            log.warning("Server voice unavailable: %s", str(exc)[:200])
            raise HTTPException(503, "Server voice unavailable; use the browser voice") from exc
        return Response(audio, media_type="audio/wav", headers={"Cache-Control": "no-store"})

    @app.get("/api/sessions/{session_id}/export.md", response_class=PlainTextResponse)
    def export_markdown(session_id: str, request: Request, user: User = Depends(current_user)) -> PlainTextResponse:
        session = require_session(session_id, user)
        audit(request, user.id, "session_export", session_id)
        heading = f"# {session.title}" if session.title else f"# MedScribe session {session.id}"
        clinician = user.name or user.email
        lines = [heading, f"_Recorded {session.created_at} (UTC) by {clinician} · session {session.id}_", ""]
        if session.summary:
            lines += [report_markdown(session, store.get_profile(user.id), clinician), ""]
        lines += ["# Transcript", ""]
        lines += [f"[{fmt_ts(s.start)}–{fmt_ts(s.end)}] {s.text}" for s in session.segments]
        return PlainTextResponse(
            "\n".join(lines) + "\n",
            media_type="text/markdown",
            headers={"Content-Disposition": f'attachment; filename="medscribe-{session.id}.md"'},
        )

    # ------------------------------------------------------------------ WebSocket
    @app.websocket("/ws/transcribe")
    async def transcribe_ws(ws: WebSocket) -> None:
        if not security.origin_allowed(ws, settings.extra_origins):
            log.warning("Rejected WebSocket from origin %s", ws.headers.get("origin"))
            await ws.close(code=WS_POLICY_VIOLATION)
            return
        await ws.accept()
        token = security.cookie_token(ws)
        user = store.user_for_token(security.token_hash(token)) if token else None
        if user is None:
            # Accept first so the browser sees the close code and can show the sign-in screen.
            await ws.close(code=WS_UNAUTHORIZED)
            return
        if transcriber is None:
            await ws.send_json({"type": "error", "message": "Speech-to-text is not configured on the server."})
            await ws.close(code=WS_POLICY_VIOLATION)
            return
        if user.id in recording_users:
            await ws.send_json({"type": "error", "message": "You are already recording in another tab."})
            await ws.close(code=WS_BUSY)
            return
        used = store.recorded_seconds_since(user.id, start_of_today_utc())
        if used >= settings.daily_recording_minutes * 60:
            await ws.send_json(
                {"type": "error", "message": f"Daily limit of {settings.daily_recording_minutes} minutes reached."}
            )
            await ws.close(code=WS_QUOTA)
            return

        mode = ws.query_params.get("mode")
        interview = mode == "interview"
        dictation = None
        if mode == "clinician":
            dictation = store.get_session(ws.query_params.get("session_id", ""), user.id)
            if dictation is None or dictation.kind != "interview":
                await ws.send_json({"type": "error", "message": "Interview session not found."})
                await ws.close(code=WS_POLICY_VIOLATION)
                return

        previous = None
        follow_up_of = ws.query_params.get("follow_up_of")
        if interview and follow_up_of:
            previous = store.get_session(follow_up_of, user.id)
            if previous is None or previous.kind != "interview":
                await ws.send_json({"type": "error", "message": "Previous interview not found."})
                await ws.close(code=WS_POLICY_VIOLATION)
                return

        recording_users.add(user.id)
        ip = security.client_ip(ws)
        speaker = "patient" if interview else ("clinician" if dictation else "")
        # A Hindi interview: Whisper is locked to Hindi, and each answer is shown in English letters + English.
        hindi = interview and ws.query_params.get("lang") == "hi"
        # Interviews: the answer exactly as spoken, Whisper locked to the interview language, no AI polish.
        requested_language = ws.query_params.get("lang")
        language = ("hi" if hindi else "en") if interview else (
            requested_language if requested_language in {"hi", "en"} else None
        )
        session_id = dictation.id if dictation else store.create_session(
            user.id, kind="interview" if interview else "consultation",
            patient=previous.patient if previous else None,
            follow_up_of=previous.id if previous else None,
        )
        recording_offset = max((s.end for s in dictation.segments), default=0.0) if dictation else 0.0
        clinician_count = sum(s.speaker == "clinician" for s in dictation.segments) if dictation else 0
        store.audit(user.id, "recording_start", session_id, ip)
        log.info("Recording session %s started", session_id)
        segmenter = interview_segmenter(settings) if interview and segmenter_factory_is_default else segmenter_factory()
        queue: asyncio.Queue[Segment | str | None] = asyncio.Queue()  # str: a "flushed" marker
        connected = True
        deadline = time.monotonic() + settings.max_session_minutes * 60
        context: list[str] = []  # polished text so far, fed back to Whisper and the cleaner
        heard: list[str] = []  # Hindi interviews: Whisper's Devanagari, the context Whisper itself needs

        async def send(payload: dict) -> None:
            if connected:
                try:
                    await ws.send_json(payload)
                except Exception:  # client went away; keep saving segments anyway
                    pass

        async def worker() -> None:
            # Transcribe segments in order, one at a time, off the event loop.
            while (seg := await queue.get()) is not None:
                if isinstance(seg, str):  # everything before the flush is transcribed
                    await send({"type": "flushed"})
                    continue
                prior = " ".join(context)[-600:]
                terms = user_terms(user)  # re-read each time, so words remembered mid-recording apply at once
                try:
                    if hindi:
                        raw = await run_in_threadpool(
                            transcriber.transcribe, seg.pcm, " ".join(heard)[-settings.stt_context_chars:], terms, "hi"
                        )
                    elif language:
                        raw = await run_in_threadpool(
                            transcriber.transcribe, seg.pcm, prior[-settings.stt_context_chars:], terms, language
                        )
                    else:
                        raw = await run_in_threadpool(
                            transcriber.transcribe, seg.pcm, prior[-settings.stt_context_chars:], terms
                        )
                except Exception as exc:
                    log.exception("Transcription failed")
                    _, message = provider_error_message(exc)
                    await send({"type": "error", "message": f"A segment could not be transcribed. {message}"})
                    continue
                if not raw:
                    continue
                if hindi:
                    try:
                        rendered = await run_in_threadpool(get_renderer().render, raw, prior)
                        display, translation = rendered
                    except Exception as exc:
                        # Transliteration is optional. Preserve the answer even if the text provider is unavailable.
                        log.warning("Hindi display rendering unavailable (%s)", type(exc).__name__)
                        display, translation = transliterate(raw), ""
                    heard.append(raw)
                    del heard[:-40]
                    item = TranscriptSegment(start=round(seg.start, 2), end=round(seg.end, 2),
                                             text=vocab.apply(display, terms), raw_text=raw,
                                             speaker=speaker, translation=translation)
                    item.id = store.add_segment(session_id, item)
                    await send({"type": "segment", **item.model_dump()})
                    context.append(item.text)
                    del context[:-40]
                    continue
                first = vocab.apply(raw, terms)  # exact spelling of names and terms, immediately
                item = TranscriptSegment(start=round(recording_offset + seg.start, 2),
                                         end=round(recording_offset + seg.end, 2), text=first, raw_text=raw,
                                         speaker=speaker)
                item.id = store.add_segment(session_id, item)
                await send({"type": "segment", **item.model_dump()})
                text = first
                if cleaner is not None and not interview and not dictation and language != "hi":
                    polished = vocab.apply(await run_in_threadpool(cleaner.clean, first, prior, terms), terms)
                    # Skip the update if the clinician already corrected this line by hand.
                    if polished != first and store.update_segment_text(item.id, polished, expected=first):
                        text = polished
                        await send({"type": "segment_update", "id": item.id, "text": text})
                context.append(text)
                del context[:-40]  # bounded memory on two-hour recordings

        worker_task = asyncio.create_task(worker())
        await send({"type": "session", "session_id": session_id})
        try:
            while True:
                message = await ws.receive()
                if message["type"] == "websocket.disconnect":
                    connected = False
                    break
                if time.monotonic() > deadline:
                    await send(
                        {
                            "type": "error",
                            "message": f"Recording stopped after the {settings.max_session_minutes}-minute limit.",
                        }
                    )
                    break
                if message.get("bytes"):
                    chunk = message["bytes"]
                    if len(chunk) > MAX_CHUNK_BYTES:
                        await send({"type": "error", "message": "Audio chunk too large"})
                        continue
                    try:
                        for seg in segmenter.feed(chunk):
                            queue.put_nowait(seg)
                    except ValueError as exc:
                        await send({"type": "error", "message": str(exc)})
                elif message.get("text"):
                    try:
                        data = json.loads(message["text"])
                    except json.JSONDecodeError:
                        continue
                    if isinstance(data, dict) and data.get("type") == "stop":
                        break
                    if isinstance(data, dict) and data.get("type") == "flush":
                        last = segmenter.flush()
                        if last is not None:
                            queue.put_nowait(last)
                        queue.put_nowait("flushed")
        except WebSocketDisconnect:
            connected = False
        finally:
            try:
                last = segmenter.flush()
                if last is not None:
                    queue.put_nowait(last)
                queue.put_nowait(None)
                await worker_task
            finally:
                recording_users.discard(user.id)

        # A recording with no speech is noise in the history; drop it.
        kept = store.segment_count(session_id, speaker or None) > clinician_count
        if not kept and not dictation:
            store.delete_session(session_id, user.id)
        store.audit(user.id, "recording_end", session_id if kept else None, ip, "" if kept else "no speech")
        log.info("Recording session %s finished (%s)", session_id, "saved" if kept else "no speech, discarded")
        await send({"type": "done", "session_id": session_id if kept else None})
        if connected:
            try:
                await ws.close()
            except Exception:
                pass

    # ------------------------------------------------------------------ frontend
    @app.get("/", include_in_schema=False)
    def index() -> FileResponse:
        return FileResponse(STATIC_DIR / "landing.html", headers={"Cache-Control": "no-cache"})

    @app.get("/app", include_in_schema=False)
    def workspace() -> FileResponse:
        return FileResponse(STATIC_DIR / "index.html", headers={"Cache-Control": "no-cache"})

    @app.get("/favicon.ico", include_in_schema=False)
    def favicon() -> FileResponse:
        return FileResponse(STATIC_DIR / "favicon.svg", media_type="image/svg+xml")

    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
    return app


def fmt_ts(seconds: float) -> str:
    m, s = divmod(int(seconds), 60)
    return f"{m:02d}:{s:02d}"


# Run with:  uvicorn app.main:create_app --factory --host 0.0.0.0 --port 8000
