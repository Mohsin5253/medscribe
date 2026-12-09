"""The interview assistant's voice: natural Hindi and Indian-English speech from Sarvam AI (Bulbul).

The assistant is female throughout: a female voice (Ritu, "medical" style), feminine Hindi grammar in
everything she says, and a female 3D avatar. Without SARVAM_API_KEY the browser's own voice is used.
Audio for repeated lines (greeting, closing) is cached, so they cost nothing after the first time.
"""

from __future__ import annotations

import base64
import hashlib
import logging
from collections import OrderedDict
from datetime import date
from pathlib import Path
from threading import Lock

import httpx

log = logging.getLogger(__name__)

SARVAM_URL = "https://api.sarvam.ai/text-to-speech"
LANGUAGE_CODES = {"hi": "hi-IN", "en": "en-IN"}
CACHE_SIZE = 300


class VoiceError(RuntimeError):
    pass


class SarvamVoice:
    def __init__(self, api_key: str, model: str = "bulbul:v4-flash", voices: dict[str, str] | None = None,
                 pace: float = 0.95, client: httpx.Client | None = None, cache_dir: str | None = None,
                 daily_char_limit: int = 0) -> None:
        if not api_key:
            raise VoiceError("SARVAM_API_KEY is not set")
        self.api_key = api_key
        self.model = model
        self.voices = voices or {"hi": "ritu_hi_medical", "en": "ritu_en_medical"}
        self.pace = pace
        self.client = client or httpx.Client(timeout=20.0)
        self._cache: OrderedDict[tuple[str, str], bytes] = OrderedDict()
        self._lock = Lock()
        # Lines already spoken are kept on disk, so they are never paid for twice (even after a restart).
        self.cache_dir = Path(cache_dir) if cache_dir else None
        if self.cache_dir:
            self.cache_dir.mkdir(parents=True, exist_ok=True)
        # Characters sent per day; above the limit the browser voice is used instead (0 = no limit).
        self.daily_char_limit = daily_char_limit
        self._day = date.today()
        self.used_today = 0

    def _file(self, language: str, text: str) -> Path | None:
        if not self.cache_dir:
            return None
        speaker = self.voices.get(language, self.voices["en"])
        digest = hashlib.sha256(f"{self.model}|{speaker}|{language}|{self.pace}|{text}".encode()).hexdigest()[:32]
        return self.cache_dir / f"{digest}.wav"

    def _spend(self, chars: int) -> None:
        with self._lock:
            if date.today() != self._day:
                self._day, self.used_today = date.today(), 0
            if self.daily_char_limit and self.used_today + chars > self.daily_char_limit:
                raise VoiceError("Daily voice budget reached; using the browser voice until tomorrow")
            self.used_today += chars

    def speak(self, text: str, language: str) -> bytes:
        """WAV audio of ``text`` (Devanagari for Hindi) in the assistant's voice."""
        key = (language, text)
        with self._lock:
            if key in self._cache:
                self._cache.move_to_end(key)
                return self._cache[key]
        path = self._file(language, text)
        if path and path.exists():
            audio = path.read_bytes()
            with self._lock:
                self._cache[key] = audio
            return audio
        self._spend(len(text))
        response = self.client.post(
            SARVAM_URL,
            headers={"api-subscription-key": self.api_key},
            json={
                "text": text[:2500],
                "language_code": LANGUAGE_CODES.get(language, "en-IN"),
                "model": self.model,
                "speaker": self.voices.get(language, self.voices["en"]),
                "pace": self.pace,
                "speech_sample_rate": 24000,
                "output_audio_codec": "wav",
            },
        )
        if response.status_code != 200:
            try:
                message = response.json().get("error", {}).get("message", "")
            except ValueError:
                message = response.text[:200]
            raise VoiceError(f"Sarvam TTS {response.status_code}: {message}")
        audios = response.json().get("audios") or []
        if not audios:
            raise VoiceError("Sarvam TTS returned no audio")
        audio = base64.b64decode(audios[0])
        if path:
            try:
                path.write_bytes(audio)
            except OSError as exc:
                log.warning("Could not cache voice audio: %s", exc)
        with self._lock:
            self._cache[key] = audio
            while len(self._cache) > CACHE_SIZE:
                self._cache.popitem(last=False)
        return audio
