"""Streaming voice activity detection (VAD) that cuts raw PCM audio into speech segments.

Audio arrives from the browser as 16-bit little-endian mono PCM in chunks of any size.
The segmenter splits it into fixed 30 ms frames, asks a VAD whether each frame is speech,
and emits a segment once the speaker pauses (``silence_ms`` of non-speech) or the segment
reaches ``max_segment_s``. Segments shorter than ``min_segment_s`` are held open across short
pauses (up to ``long_silence_ms``) so Whisper hears whole phrases rather than single words, which
is markedly more accurate. Cutting at pauses keeps latency low and stops Whisper from
hallucinating text over long silences.
"""

from __future__ import annotations

import collections
from collections.abc import Callable, Iterator
from dataclasses import dataclass

BYTES_PER_SAMPLE = 2  # int16


@dataclass
class Segment:
    pcm: bytes  # int16 LE mono
    start: float  # seconds from the start of the stream
    end: float

    @property
    def duration(self) -> float:
        return self.end - self.start


def webrtc_vad(sample_rate: int, aggressiveness: int) -> Callable[[bytes], bool]:
    """Return an ``is_speech(frame)`` function backed by Google's WebRTC VAD."""
    import webrtcvad

    vad = webrtcvad.Vad(aggressiveness)
    return lambda frame: vad.is_speech(frame, sample_rate)


class SpeechSegmenter:
    def __init__(
        self,
        sample_rate: int = 16_000,
        frame_ms: int = 30,
        padding_ms: int = 300,
        silence_ms: int = 700,
        min_speech_ms: int = 250,
        max_segment_s: float = 20.0,
        min_segment_s: float = 0.0,
        long_silence_ms: int = 1500,
        aggressiveness: int = 2,
        is_speech: Callable[[bytes], bool] | None = None,
        trigger_ratio: float = 0.6,
    ) -> None:
        if frame_ms not in (10, 20, 30):
            raise ValueError("WebRTC VAD only supports 10, 20 or 30 ms frames")
        self.sample_rate = sample_rate
        self.frame_ms = frame_ms
        self.frame_bytes = sample_rate * frame_ms // 1000 * BYTES_PER_SAMPLE
        self.padding_frames = max(1, padding_ms // frame_ms)
        self.silence_frames = max(1, silence_ms // frame_ms)
        self.min_speech_frames = max(1, min_speech_ms // frame_ms)
        self.max_segment_frames = max(1, int(max_segment_s * 1000) // frame_ms)
        self.min_segment_frames = int(min_segment_s * 1000) // frame_ms
        self.long_silence_frames = max(self.silence_frames, long_silence_ms // frame_ms)
        self.trigger_ratio = trigger_ratio
        self.is_speech = is_speech or webrtc_vad(sample_rate, aggressiveness)

        self._buffer = bytearray()
        self._frame_index = 0  # index of the next frame to be processed
        self._ring: collections.deque[tuple[int, bytes, bool]] = collections.deque(maxlen=self.padding_frames)
        self._triggered = False
        self._voiced: list[tuple[int, bytes, bool]] = []
        self._trailing_silence = 0

    # ------------------------------------------------------------------ public API
    def feed(self, pcm: bytes) -> list[Segment]:
        """Add audio and return any segments that were completed by it."""
        if len(pcm) % BYTES_PER_SAMPLE:
            raise ValueError("PCM chunk must contain whole int16 samples")
        self._buffer.extend(pcm)
        segments: list[Segment] = []
        for frame in self._frames():
            seg = self._process(frame)
            if seg is not None:
                segments.append(seg)
        return segments

    def flush(self) -> Segment | None:
        """Close the current segment at end of stream (partial trailing frame is dropped)."""
        self._buffer.clear()
        if not self._triggered:
            return None
        return self._close()

    # ------------------------------------------------------------------ internals
    def _frames(self) -> Iterator[bytes]:
        while len(self._buffer) >= self.frame_bytes:
            frame = bytes(self._buffer[: self.frame_bytes])
            del self._buffer[: self.frame_bytes]
            yield frame

    def _process(self, frame: bytes) -> Segment | None:
        idx = self._frame_index
        self._frame_index += 1
        speech = bool(self.is_speech(frame))

        if not self._triggered:
            self._ring.append((idx, frame, speech))
            voiced = sum(1 for _, _, s in self._ring if s)
            if len(self._ring) == self._ring.maxlen and voiced > self.trigger_ratio * self._ring.maxlen:
                # Speech started: keep the look-back frames so the first word isn't clipped.
                self._triggered = True
                self._voiced = list(self._ring)
                self._ring.clear()
                self._trailing_silence = 0
            return None

        self._voiced.append((idx, frame, speech))
        self._trailing_silence = 0 if speech else self._trailing_silence + 1
        if len(self._voiced) >= self.max_segment_frames:
            return self._close()
        if self._trailing_silence >= self.silence_frames:
            spoken = len(self._voiced) - self._trailing_silence
            if spoken >= self.min_segment_frames or self._trailing_silence >= self.long_silence_frames:
                return self._close()
        return None

    def _close(self) -> Segment | None:
        frames = self._voiced
        self._triggered = False
        self._voiced = []
        self._trailing_silence = 0
        # Trim trailing silence so timestamps end where speech ended.
        while frames and not frames[-1][2]:
            frames.pop()
        if sum(1 for _, _, s in frames if s) < self.min_speech_frames:
            return None
        start = frames[0][0] * self.frame_ms / 1000
        end = (frames[-1][0] + 1) * self.frame_ms / 1000
        return Segment(pcm=b"".join(f for _, f, _ in frames), start=start, end=end)
