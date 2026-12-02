"""Lip-sync accuracy: old (v1, even spread + smoothing) vs new (TTS durations + coarticulation).

1. Timing ground truth check: Kokoro's predicted phoneme durations are converted to word onsets
   and compared with Whisper's word timestamps on the same audio (independent measurement).
2. For each method, against the duration-derived phoneme segments:
   - bilabial seal rate: share of p/b/m where the lips actually close (jawOpen <= 0.08 and
     press >= 0.3) at some frame inside the phoneme
   - vowel/consonant jaw contrast: mean jawOpen inside open vowels minus inside closed consonants
   - jaw timing lag: lag (ms) that best aligns the method's jawOpen with an "ideal" jaw track
     built from the true segments; 0 is perfect, positive = mouth is late
Results -> evaluation/results/lipsync_accuracy.json

    .venv/bin/python evaluation/lipsync_accuracy.py
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from backend.facial_animation import visemes as new  # noqa: E402
from evaluation._baseline import visemes_v1 as old  # noqa: E402
from backend.speech_synthesis.tts import KokoroTTS  # noqa: E402

SENTENCES = [
    "Good evening. Welcome to my castle, my friend.",
    "Bob bought a big blue map of Peru, maybe by mistake.",
    "Please remember, the moon is brightest when the night is quiet.",
    "I have lived for a very long time, and I have seen many beautiful things.",
    "Would you like to hear about the old stories of the mountains?",
]
FPS = 60
OPEN_V = {"aa", "E", "oh"}
CLOSED_C = {"PP", "FF", "SS"}


def word_onsets_from_segments(segs):
    """Start of each word = first phoneme after a space/start."""
    onsets, new_word = [], True
    for s, e, c in segs:
        if c == " " or c in new._PAUSE:
            new_word = True
            continue
        if new_word:
            onsets.append(s)
            new_word = False
    return onsets


def whisper_word_onsets(audio24k):
    import mlx_whisper
    a16 = np.interp(np.arange(0, audio24k.size, 1.5), np.arange(audio24k.size), audio24k).astype(np.float32)
    r = mlx_whisper.transcribe(a16, path_or_hf_repo="mlx-community/whisper-large-v3-turbo", language="en",
                               word_timestamps=True)
    return [w["start"] for seg in r["segments"] for w in seg.get("words", [])], r["text"]


def ideal_jaw(vsegs, n):
    t = np.arange(n) / FPS
    y = np.zeros(n)
    for s, e, v in vsegs:
        y[(t >= s) & (t < e)] = new._VIS_POSE[v].get("jawOpen", 0.0)
    return y


def best_lag_ms(x, ref, max_ms=200):
    best, lag_best = -1e9, 0
    x = (x - x.mean()) / (x.std() + 1e-9)
    ref = (ref - ref.mean()) / (ref.std() + 1e-9)
    for lag in range(-int(max_ms * FPS / 1000), int(max_ms * FPS / 1000) + 1):
        if lag >= 0:
            c = np.dot(x[lag:], ref[:len(ref) - lag]) / (len(ref) - lag)
        else:
            c = np.dot(x[:lag], ref[-lag:]) / (len(ref) + lag)
        if c > best:
            best, lag_best = c, lag
    return lag_best * 1000 / FPS, best


def metrics(frames, names, vsegs):
    f = np.asarray(frames)
    jaw = f[:, names.index("jawOpen")]
    press = np.maximum(f[:, names.index("mouthPressLeft")], f[:, names.index("mouthClose")])
    n = len(jaw)
    sealed = total = 0
    v_open, c_closed = [], []
    for s, e, v in vsegs:
        a, b = int(s * FPS), max(int(s * FPS) + 1, int(np.ceil(e * FPS)))
        if a >= n:
            continue
        sl = slice(a, min(b, n))
        if v == "PP":
            total += 1
            sealed += bool(np.any((jaw[sl] <= 0.08) & (press[sl] >= 0.3)))
        if v in OPEN_V:
            v_open.append(jaw[sl].mean())
        if v in CLOSED_C:
            c_closed.append(jaw[sl].mean())
    lag, corr = best_lag_ms(jaw, ideal_jaw(vsegs, n))
    return {"bilabials": total, "bilabial_seal_rate": round(sealed / max(total, 1), 3),
            "jaw_vowel_minus_consonant": round(float(np.mean(v_open) - np.mean(c_closed)), 3),
            "jaw_lag_ms": round(lag, 1), "jaw_corr": round(float(corr), 3), "jaw_max": round(float(jaw.max()), 3)}


def main():
    tts = KokoroTTS()
    tts.warmup()
    rows = []
    for text in SENTENCES:
        for ch in tts.synthesize(text, gender="male"):
            segs = ch.segments
            vsegs = new.visemes_from_segments(segs)
            kok = word_onsets_from_segments(segs)
            wh, heard = whisper_word_onsets(ch.audio)
            k = min(len(kok), len(wh))
            # Whisper snaps the first word to t=0, so it is not used
            onset_err = [abs(a - b) * 1000 for a, b in zip(kok[1:k], wh[1:k])]
            # old method (v1): phonemes spread over voiced audio + attack/release smoothing; Unreal gain 1.7
            _, c_old = old.lipsync(ch.audio, ch.sample_rate, ch.phonemes, fps=FPS)
            f_old = np.clip(np.asarray(c_old["frames"]) * 1.7, 0, 1)
            # new: exact durations + coarticulation, evaluated without the render lead so lags are comparable
            _, c_new = new.lipsync(ch.audio, ch.sample_rate, ch.phonemes, fps=FPS, segments=segs, lead_s=0.0)
            row = {"text": ch.text, "heard": heard.strip(), "words": k,
                   "duration_vs_whisper_word_onset_ms": {"mean": round(float(np.mean(onset_err)), 1),
                                                         "p95": round(float(np.percentile(onset_err, 95)), 1)},
                   "old": metrics(f_old, c_old["names"], vsegs), "new": metrics(c_new["frames"], c_new["names"], vsegs)}
            rows.append(row)
            print(json.dumps(row))
    agg = {}
    for m in ("old", "new"):
        agg[m] = {key: round(float(np.mean([r[m][key] for r in rows])), 3)
                  for key in ("bilabial_seal_rate", "jaw_vowel_minus_consonant", "jaw_lag_ms", "jaw_corr", "jaw_max")}
    agg["duration_vs_whisper_word_onset_ms_mean"] = round(float(np.mean([r["duration_vs_whisper_word_onset_ms"]["mean"] for r in rows])), 1)
    print("SUMMARY", json.dumps(agg))
    out = ROOT / "evaluation" / "results" / "lipsync_accuracy.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"summary": agg, "rows": rows}, indent=1))


if __name__ == "__main__":
    main()
