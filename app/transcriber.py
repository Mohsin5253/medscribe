"""Speech-to-text with OpenAI Whisper large-v3, hosted on Groq (default) or run locally through faster-whisper.

Accuracy comes from three things on top of the model itself:
- a clinical-vocabulary prompt plus the tail of the transcript so far, so each segment keeps the thread
  of the conversation (drug names, numbers and half-finished sentences resolve far better with context);
- a language guard: Whisper detects the language per segment, and a detection outside the configured
  languages (Hindi is often mistaken for Urdu, short English for Welsh) is retried in an allowed one;
- filters for the known Whisper failure modes: text over silence, repetition loops and prompt echoes.
"""

from __future__ import annotations

import io
import logging
import threading
import wave
from collections.abc import Sequence
from typing import Any, Protocol

import numpy as np

from . import vocabulary as vocab

log = logging.getLogger(__name__)

# Biases Whisper toward clinical vocabulary (drug names, dosages, symptoms). Naming common drugs
# matters: without them smaller models hear "metformin 500 mg" as "met 400 mg".
MEDICAL_PROMPT = (
    "Doctor-patient consultation. Symptoms, history, medications with dosages in mg, allergies, "
    "blood pressure, diagnosis and plan. Metformin, amlodipine, atorvastatin, telmisartan, losartan, "
    "pantoprazole, paracetamol, ibuprofen, amoxicillin, azithromycin, salbutamol, levothyroxine, "
    "insulin, aspirin, clopidogrel, prednisolone, cetirizine."
)
HINDI_PROMPT = " Patient may speak Hindi or Hinglish: bukhar, khansi, dard, saans, chakkar, ulti."
# For Hindi-only audio (Hindi interviews): a Devanagari prompt keeps Whisper in Devanagari, the script it
# transcribes Hindi best in, and primes everyday clinic words and English loanwords patients use.
HINDI_ONLY_PROMPT = (
    "डॉक्टर-मरीज़ बातचीत। बुखार, खांसी, सिर दर्द, पेट दर्द, उल्टी, दस्त, चक्कर। "
    "शुगर, बीपी, दवाई, मेटफॉर्मिन, एलर्जी। बोलचाल की हिंदी और English medical terms। मिलीग्राम, सुबह, रात।"
)
PROMPT_MAX_CHARS = 880  # Groq rejects prompts over 896 *bytes* of UTF-8 (a Hindi letter is 3 bytes)
VOCAB_PROMPT_CHARS = 250  # room for the clinician's names and terms; the rest is conversation context

# Phrases Whisper is known to produce over breath noise or silence.
HALLUCINATIONS = {
    "thank you.", "thank you", "thanks for watching!", "thank you for watching.", "thanks for watching.",
    "you", "bye.", ".", "please subscribe.", "subtitles by the amara.org community", "धन्यवाद।", "धन्यवाद",
}
MAX_COMPRESSION_RATIO = 2.4  # above this, the text is a repetition loop ("the the the ...")
MIN_AVG_LOGPROB = -1.0  # with a high no-speech probability, low confidence means invented text

LANGUAGE_CODES = {
    "english": "en", "hindi": "hi", "urdu": "ur", "marathi": "mr", "bengali": "bn", "gujarati": "gu",
    "tamil": "ta", "telugu": "te", "kannada": "kn", "malayalam": "ml", "punjabi": "pa", "nepali": "ne",
    "welsh": "cy", "spanish": "es", "french": "fr", "german": "de", "arabic": "ar",
}
# When Whisper detects a language that is not allowed, retry as its nearest allowed neighbour.
NEAREST_LANGUAGE = {"ur": "hi", "pa": "hi", "ne": "hi", "mr": "hi"}


class Transcriber(Protocol):
    def transcribe(self, pcm: bytes, context: str = "", vocabulary: Sequence[str] = (),
                   language: str | None = None) -> str: ...


def pcm16_to_float32(pcm: bytes) -> np.ndarray:
    """int16 little-endian bytes -> float32 samples in [-1, 1], the format Whisper expects."""
    return np.frombuffer(pcm, dtype="<i2").astype(np.float32) / 32768.0


def pcm16_to_wav(pcm: bytes, sample_rate: int = 16_000) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sample_rate)
        w.writeframes(pcm)
    return buf.getvalue()


def prompt_length(text: str) -> int:
    """Length as Groq counts it: UTF-8 bytes, so each Devanagari letter or sign counts as three."""
    return len(text.encode("utf-8"))


def build_prompt(context: str, languages: list[str], vocabulary: Sequence[str] = ()) -> str:
    if languages == ["hi"]:
        base = HINDI_ONLY_PROMPT
    else:
        base = MEDICAL_PROMPT + (HINDI_PROMPT if "hi" in languages else "")
    terms = vocab.prompt_text(list(vocabulary), VOCAB_PROMPT_CHARS)
    if terms:
        base += f" Names and terms: {terms}."
    # Whisper treats the prompt as preceding speech. Keep recent complete words within the byte budget.
    remaining = PROMPT_MAX_CHARS - prompt_length(base)
    tail = []
    for word in reversed(context.split()):
        cost = prompt_length(word) + 1
        if cost > remaining:
            break
        tail.append(word)
        remaining -= cost
    return " ".join([base, *reversed(tail)])


def language_code(name: str | None) -> str | None:
    if not name:
        return None
    name = name.strip().lower()
    return LANGUAGE_CODES.get(name, name if len(name) <= 3 else None)


def _get(obj: Any, key: str, default: Any = None) -> Any:
    return obj.get(key, default) if isinstance(obj, dict) else getattr(obj, key, default)


def keep_segment(text: str, no_speech_prob: float, avg_logprob: float, compression_ratio: float,
                 prompt: str, no_speech_threshold: float) -> bool:
    cleaned = text.strip()
    if not cleaned or cleaned.lower() in HALLUCINATIONS:
        return False
    if no_speech_prob > no_speech_threshold and avg_logprob < MIN_AVG_LOGPROB:
        return False
    if compression_ratio > MAX_COMPRESSION_RATIO:
        return False
    # Over unclear audio Whisper sometimes just repeats its prompt back.
    return not (len(cleaned) > 25 and cleaned.lower() in prompt.lower())


class GroqTranscriber:
    """Whisper large-v3(-turbo) on Groq: ~0.3 s per segment, no GPU needed on this server."""

    ready = True

    def __init__(
        self,
        api_key: str,
        model: str = "whisper-large-v3-turbo",
        languages: list[str] | None = None,
        sample_rate: int = 16_000,
        no_speech_threshold: float = 0.6,
        client: object | None = None,
        models: dict[str, str] | None = None,
    ) -> None:
        if client is None:
            if not api_key:
                raise RuntimeError("GROQ_API_KEY is not set")
            from groq import Groq

            client = Groq(api_key=api_key, timeout=30.0, max_retries=3)  # retries 429/5xx with backoff
        self.client = client
        self.model = model
        self.languages = languages or ["en"]
        self.sample_rate = sample_rate
        self.no_speech_threshold = no_speech_threshold
        self.models = models or {}  # per-language model, e.g. {"hi": "whisper-large-v3"}

    def _call(self, wav: bytes, prompt: str, language: str | None, model: str | None = None) -> Any:
        kwargs: dict[str, Any] = {
            "file": ("segment.wav", wav),
            "model": model or self.model,
            "prompt": prompt,
            "response_format": "verbose_json",
            "temperature": 0.0,
        }
        if language:
            kwargs["language"] = language
        try:
            return self.client.audio.transcriptions.create(**kwargs)
        except Exception as exc:
            # Never lose an answer to a prompt the API rejects: retry with a short, safe prompt.
            if "prompt" not in str(exc).lower() or prompt_length(prompt) <= 200:
                raise
            log.warning("Whisper rejected a transcription prompt; retrying with a short one")
            short = prompt.encode("utf-8")[:200].decode("utf-8", errors="ignore")
            kwargs["prompt"] = short.rsplit(" ", 1)[0] if " " in short else short
            return self.client.audio.transcriptions.create(**kwargs)

    def transcribe(self, pcm: bytes, context: str = "", vocabulary: Sequence[str] = (),
                   language: str | None = None) -> str:
        if not pcm:
            return ""
        wav = pcm16_to_wav(pcm, self.sample_rate)
        pinned = language or (self.languages[0] if len(self.languages) == 1 else None)
        prompt_languages = [pinned] if pinned else self.languages
        prompt = build_prompt(context, prompt_languages, vocabulary)
        result = self._call(wav, prompt, pinned, self.models.get(pinned))
        if pinned is None:
            detected = language_code(_get(result, "language"))
            if detected and detected not in self.languages:
                retry = NEAREST_LANGUAGE.get(detected)
                retry = retry if retry in self.languages else self.languages[0]
                log.info("Detected language %s is not allowed; retrying as %s", detected, retry)
                prompt_languages = [retry]
                prompt = build_prompt(context, prompt_languages, vocabulary)
                result = self._call(wav, prompt, retry, self.models.get(retry))
            elif detected == "hi" and self.models.get("hi", self.model) != self.model:
                # Auto detection identifies Hindi with the fast pass; use the accuracy model for the text.
                hindi_prompt = build_prompt(context, ["hi"], vocabulary)
                try:
                    refined = self._call(wav, hindi_prompt, "hi", self.models["hi"])
                    text = self._text(refined, build_prompt("", ["hi"], vocabulary))
                    if text:
                        return text
                except Exception as exc:
                    log.warning("Hindi transcription refinement unavailable (%s)", type(exc).__name__)
        # Check echoes against fixed vocabulary, since repeated words can be real speech.
        return self._text(result, build_prompt("", prompt_languages, vocabulary))

    def _text(self, result: Any, prompt: str) -> str:
        segments = _get(result, "segments")
        if not segments:  # response without segment details: only the blanket filters apply
            text = (_get(result, "text") or "").strip()
            return text if keep_segment(text, 0.0, 0.0, 0.0, prompt, self.no_speech_threshold) else ""
        kept = [
            _get(s, "text", "").strip()
            for s in segments
            if keep_segment(
                _get(s, "text", ""),
                float(_get(s, "no_speech_prob", 0.0) or 0.0),
                float(_get(s, "avg_logprob", 0.0) or 0.0),
                float(_get(s, "compression_ratio", 0.0) or 0.0),
                prompt,
                self.no_speech_threshold,
            )
        ]
        return " ".join(t for t in kept if t).strip()


class WhisperTranscriber:
    """Local faster-whisper: audio never leaves this server. Needs a GPU to keep up with large models."""

    def __init__(
        self,
        model_size: str = "large-v3-turbo",
        device: str = "auto",
        compute_type: str = "int8",
        languages: list[str] | None = None,
        beam_size: int = 5,
        no_speech_threshold: float = 0.6,
    ) -> None:
        self.model_size = model_size
        self.device = device
        self.compute_type = compute_type
        self.languages = languages or ["en"]
        self.beam_size = beam_size
        self.no_speech_threshold = no_speech_threshold
        self._model = None
        self._lock = threading.Lock()  # one inference at a time; the model is shared

    def _load(self):
        if self._model is None:
            from faster_whisper import WhisperModel

            log.info("Loading Whisper model %s (%s, %s)", self.model_size, self.device, self.compute_type)
            self._model = WhisperModel(self.model_size, device=self.device, compute_type=self.compute_type)
        return self._model

    @property
    def ready(self) -> bool:
        return self._model is not None

    def warm_up(self) -> None:
        with self._lock:
            self._load()

    def transcribe(self, pcm: bytes, context: str = "", vocabulary: Sequence[str] = (),
                   language: str | None = None) -> str:
        audio = pcm16_to_float32(pcm)
        if audio.size == 0:
            return ""
        prompt = build_prompt(context, [language] if language else self.languages, vocabulary)
        echo_base = build_prompt("", [language] if language else self.languages, vocabulary)
        with self._lock:
            model = self._load()
            language = language or (self.languages[0] if len(self.languages) == 1 else None)
            segments, info = model.transcribe(
                audio,
                language=language,
                beam_size=self.beam_size,
                vad_filter=False,  # audio is already cut by our own VAD
                condition_on_previous_text=False,
                initial_prompt=prompt,
            )
            segments = list(segments)
            detected = getattr(info, "language", None)
            if language is None and detected and detected not in self.languages:
                retry = NEAREST_LANGUAGE.get(detected)
                retry = retry if retry in self.languages else self.languages[0]
                segments, _ = model.transcribe(
                    audio, language=retry, beam_size=self.beam_size, vad_filter=False,
                    condition_on_previous_text=False, initial_prompt=build_prompt(context, [retry], vocabulary),
                )
                echo_base = build_prompt("", [retry], vocabulary)
                segments = list(segments)
            kept = [
                s.text.strip()
                for s in segments
                if keep_segment(
                    s.text,
                    s.no_speech_prob,
                    getattr(s, "avg_logprob", 0.0),
                    getattr(s, "compression_ratio", 0.0),
                    echo_base,
                    self.no_speech_threshold,
                )
            ]
            return " ".join(t for t in kept if t).strip()
