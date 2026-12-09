import numpy as np
import pytest

from app.transcriber import pcm16_to_float32
from app.vad import SpeechSegmenter

from .conftest import make_segmenter, silence, tone


def test_single_utterance_is_one_segment_with_timestamps():
    seg = make_segmenter(silence_ms=600)
    audio = silence(1.0) + tone(1.5) + silence(1.0)
    out = seg.feed(audio)
    assert len(out) == 1
    s = out[0]
    assert s.start == pytest.approx(0.99, abs=0.31)  # includes up to 300 ms look-back
    assert s.end == pytest.approx(2.5, abs=0.03)  # trailing silence is trimmed
    assert len(s.pcm) % 2 == 0


def test_two_utterances_split_on_pause():
    seg = make_segmenter(silence_ms=600)
    out = seg.feed(tone(1.0) + silence(1.0) + tone(1.0) + silence(1.0))
    assert len(out) == 2
    assert out[0].end <= out[1].start


def test_short_pause_does_not_split():
    seg = make_segmenter(silence_ms=700)
    out = seg.feed(tone(1.0) + silence(0.3) + tone(1.0) + silence(1.0))
    assert len(out) == 1


def test_chunk_boundaries_do_not_matter():
    audio = silence(0.5) + tone(1.2) + silence(1.0)
    whole = make_segmenter().feed(audio)
    seg = make_segmenter()
    pieces = []
    for i in range(0, len(audio), 1234 * 2):  # odd-sized chunks, like a browser would send
        pieces += seg.feed(audio[i : i + 1234 * 2])
    assert [(s.start, s.end, s.pcm) for s in pieces] == [(s.start, s.end, s.pcm) for s in whole]


def test_noise_blip_is_dropped():
    seg = make_segmenter(min_speech_ms=250)
    assert seg.feed(silence(0.5) + tone(0.12) + silence(1.0)) == []


def test_flush_returns_open_segment():
    seg = make_segmenter()
    assert seg.feed(tone(1.0)) == []
    last = seg.flush()
    assert last is not None and last.end == pytest.approx(1.0, abs=0.03)
    assert seg.flush() is None


def test_long_speech_is_force_split():
    seg = make_segmenter(max_segment_s=2.0)
    out = seg.feed(tone(5.0))
    assert len(out) == 2
    assert all(s.duration <= 2.01 for s in out)


def test_rejects_partial_samples():
    with pytest.raises(ValueError):
        make_segmenter().feed(b"\x00\x01\x02")


def test_rejects_unsupported_frame_size():
    with pytest.raises(ValueError):
        SpeechSegmenter(frame_ms=25, is_speech=lambda f: True)


def test_real_webrtc_vad_ignores_silence():
    seg = SpeechSegmenter()
    assert seg.feed(silence(2.0)) == []
    assert seg.flush() is None


def test_pcm_conversion_range():
    pcm = np.array([-32768, 0, 32767], dtype="<i2").tobytes()
    out = pcm16_to_float32(pcm)
    assert out.dtype == np.float32
    assert out[0] == -1.0 and out[1] == 0.0 and out[2] == pytest.approx(1.0, abs=1e-4)


def test_short_utterances_are_merged_for_context():
    # "Yes." <pause> "Since Monday." should reach Whisper as one phrase, not two fragments.
    seg = make_segmenter(silence_ms=600, min_segment_s=3.0, long_silence_ms=1500)
    out = seg.feed(tone(0.8) + silence(0.8) + tone(2.5) + silence(1.0))
    assert len(out) == 1
    assert out[0].duration == pytest.approx(4.1, abs=0.35)


def test_long_pause_still_closes_a_short_segment():
    seg = make_segmenter(silence_ms=600, min_segment_s=3.0, long_silence_ms=1500)
    out = seg.feed(tone(0.8) + silence(2.0))
    assert len(out) == 1
    assert out[0].end == pytest.approx(0.8, abs=0.03)  # trailing silence trimmed


def test_long_enough_segment_closes_on_normal_pause():
    seg = make_segmenter(silence_ms=600, min_segment_s=3.0, long_silence_ms=1500)
    out = seg.feed(tone(3.5) + silence(0.8) + tone(3.5) + silence(0.8))
    assert len(out) == 2
