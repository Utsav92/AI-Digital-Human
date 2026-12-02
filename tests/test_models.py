"""Tests against real downloaded models (pytest -m models)."""
import os
import subprocess
import tempfile

import numpy as np
import pytest
import soundfile as sf

pytestmark = pytest.mark.models


def say16k(voice, text):
    with tempfile.TemporaryDirectory() as td:
        p = os.path.join(td, "u.wav")
        subprocess.run(["say", "-v", voice, "-o", p, "--file-format=WAVE", "--data-format=LEI16@16000", text], check=True)
        a, _ = sf.read(p, dtype="int16")
    return a


@pytest.fixture(scope="module")
def asr():
    from backend.speech_recognition.asr import MLXWhisperASR
    a = MLXWhisperASR("mlx-community/whisper-large-v3-turbo")
    a.warmup()
    return a


def test_vad_segments_one_utterance():
    from backend.speech_recognition.vad import UtteranceSegmenter
    pcm = say16k("Samantha", "Hello there, how are you doing today?")
    audio = np.concatenate([np.zeros(8000, np.int16), pcm, np.zeros(16000, np.int16)])
    seg = UtteranceSegmenter()
    ev = []
    for i in range(0, audio.size, 1600):
        ev += seg.feed(audio[i:i + 1600])
    kinds = [e[0] for e in ev]
    assert kinds == ["speech_start", "speech_end"], kinds
    utt = ev[1][2]
    assert abs(utt.size / 16000 - pcm.size / 16000) < 0.8  # utterance length ~ speech length


def test_vad_ignores_noise():
    from backend.speech_recognition.vad import UtteranceSegmenter
    rng = np.random.default_rng(0)
    noise = (rng.normal(0, 300, 16000 * 3)).astype(np.int16)  # ~-40 dBFS hiss
    seg = UtteranceSegmenter()
    ev = []
    for i in range(0, noise.size, 1600):
        ev += seg.feed(noise[i:i + 1600])
    assert not ev


@pytest.mark.parametrize("voice,text,expect", [
    ("Samantha", "What is the capital of France?", ["capital", "france"]),
    ("Daniel", "Can you explain how a jet engine works?", ["jet engine", "work"]),
    ("Samantha", "Please remind me to call the robotics lab tomorrow.", ["robotics", "tomorrow"]),
])
def test_asr_english(asr, voice, text, expect):
    tr = asr.transcribe(say16k(voice, text))
    low = tr.text.lower()
    assert all(w in low for w in expect), tr.text


def test_tts_roundtrip_intelligible(asr):
    """Kokoro output must be transcribed back to the same words (intelligibility proxy)."""
    from backend.speech_synthesis.tts import KokoroTTS
    tts = KokoroTTS()
    text = "The robot uses lidar and cameras to map the room."
    ch = list(tts.synthesize(text))
    a = np.concatenate([c.audio for c in ch])
    idx = (np.arange(int(a.size * 16000 / 24000)) * 24000 / 16000).astype(int)
    back = asr.transcribe(a[idx]).text.lower()
    assert all(w in back for w in ["robot", "lidar", "cameras", "map", "room"]), back
    assert ch[0].phonemes  # phonemes available for lip-sync
