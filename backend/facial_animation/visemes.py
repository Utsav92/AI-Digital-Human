"""Audio-driven lip-sync fallback that needs no NVIDIA hardware.

Pipeline for one synthesized audio chunk:
  1. frame analysis at 100 Hz: RMS energy, spectral centroid, high-band (fricative) ratio
  2. viseme timeline:
       - if the TTS gave phonemes (IPA), they are spread over the voiced regions of the audio
         in proportion to a nominal per-phoneme duration
       - otherwise visemes are estimated from the spectrum alone (language independent)
  3. ARKit-compatible blendshape curves (jawOpen, mouthFunnel, ...) sampled at ``fps``,
     smoothed with an attack/release filter so the mouth never snaps.

Curve names follow Apple ARKit, which MetaHuman faces accept through the Live Link / ARKit
mapping pose. Times are seconds from the start of the chunk's audio.
"""
from __future__ import annotations

import numpy as np

VISEMES = ["sil", "PP", "FF", "TH", "DD", "kk", "CH", "SS", "nn", "RR", "aa", "E", "ih", "oh", "ou"]

# IPA symbol -> viseme. Covers the symbols misaki/espeak emit for the Kokoro languages.
_IPA = {}
for chars, v in [
    ("pbm", "PP"), ("fvʋ", "FF"), ("θð", "TH"), ("tdɾʈɖ", "DD"), ("kgŋqɡxɣχ", "kk"),
    ("ʃʒʧʤɕʑ", "CH"), ("szʂʐ", "SS"), ("nlɲɳɭ", "nn"), ("ɹrʁɻ", "RR"),
    ("aɑæɐʌ", "aa"), ("eɛəɜœ", "E"), ("iɪjyʏɨ", "ih"), ("oɔɒø", "oh"), ("uʊwɯ", "ou"),
    ("hʔ", "sil"),
]:
    for c in chars:
        _IPA[c] = v
_AFFRICATES = {"ʧ": "CH", "ʤ": "CH", "tʃ": "CH", "dʒ": "CH", "ts": "SS", "dz": "SS"}
_VOWEL_VIS = {"aa", "E", "ih", "oh", "ou"}

# viseme -> ARKit curve weights
ARKIT_CURVES = ["jawOpen", "mouthClose", "mouthFunnel", "mouthPucker", "mouthStretchLeft", "mouthStretchRight",
                "mouthSmileLeft", "mouthSmileRight", "mouthPressLeft", "mouthPressRight", "mouthRollLower",
                "mouthRollUpper", "mouthUpperUpLeft", "mouthUpperUpRight", "mouthLowerDownLeft",
                "mouthLowerDownRight", "mouthShrugUpper", "tongueOut"]
_VIS_POSE = {
    "sil": {},
    "PP": {"mouthClose": 0.55, "mouthPressLeft": 0.5, "mouthPressRight": 0.5, "jawOpen": 0.03},
    "FF": {"mouthRollLower": 0.55, "mouthUpperUpLeft": 0.25, "mouthUpperUpRight": 0.25, "jawOpen": 0.08},
    "TH": {"tongueOut": 0.35, "jawOpen": 0.15},
    "DD": {"jawOpen": 0.2, "mouthStretchLeft": 0.15, "mouthStretchRight": 0.15},
    "kk": {"jawOpen": 0.25, "mouthStretchLeft": 0.1, "mouthStretchRight": 0.1},
    "CH": {"mouthFunnel": 0.45, "jawOpen": 0.15, "mouthShrugUpper": 0.2},
    "SS": {"jawOpen": 0.08, "mouthStretchLeft": 0.35, "mouthStretchRight": 0.35, "mouthSmileLeft": 0.15, "mouthSmileRight": 0.15},
    "nn": {"jawOpen": 0.15, "mouthStretchLeft": 0.1, "mouthStretchRight": 0.1},
    "RR": {"mouthFunnel": 0.3, "mouthPucker": 0.2, "jawOpen": 0.15},
    "aa": {"jawOpen": 0.6, "mouthLowerDownLeft": 0.3, "mouthLowerDownRight": 0.3},
    "E": {"jawOpen": 0.35, "mouthStretchLeft": 0.35, "mouthStretchRight": 0.35, "mouthSmileLeft": 0.1, "mouthSmileRight": 0.1},
    "ih": {"jawOpen": 0.2, "mouthStretchLeft": 0.45, "mouthStretchRight": 0.45, "mouthSmileLeft": 0.2, "mouthSmileRight": 0.2},
    "oh": {"jawOpen": 0.4, "mouthFunnel": 0.55, "mouthPucker": 0.25},
    "ou": {"jawOpen": 0.15, "mouthPucker": 0.7, "mouthFunnel": 0.35},
}
_NOMINAL_S = {v: (0.09 if v in _VOWEL_VIS else 0.06) for v in VISEMES}

FRAME_HZ = 100


def ipa_to_visemes(ipa: str) -> list[str]:
    out: list[str] = []
    i = 0
    while i < len(ipa):
        two = ipa[i:i + 2]
        if two in _AFFRICATES:
            out.append(_AFFRICATES[two])
            i += 2
            continue
        c = ipa[i]
        if c == " ":
            out.append("sil")
        elif c in _IPA:
            out.append(_IPA[c])
        # stress marks, length marks, tone numbers, punctuation: skipped
        i += 1
    # collapse repeats
    collapsed = [v for j, v in enumerate(out) if j == 0 or v != out[j - 1]]
    return collapsed


def analyze(audio: np.ndarray, sr: int) -> dict[str, np.ndarray]:
    """Per-frame (10 ms) features."""
    if audio.dtype == np.int16:
        audio = audio.astype(np.float32) / 32768.0
    hop = sr // FRAME_HZ
    win = hop * 2
    n = max(1, int(np.ceil(audio.size / hop)))
    padded = np.concatenate([audio, np.zeros(win, np.float32)])
    frames = np.lib.stride_tricks.sliding_window_view(padded, win)[::hop][:n]
    w = np.hanning(win).astype(np.float32)
    spec = np.abs(np.fft.rfft(frames * w, axis=1)) + 1e-9
    freqs = np.fft.rfftfreq(win, 1 / sr)
    rms = np.sqrt(np.mean(frames ** 2, axis=1))
    power = spec ** 2
    centroid = (power * freqs).sum(1) / power.sum(1)
    hi = power[:, freqs > 4000].sum(1) / power.sum(1)
    return {"rms": rms, "centroid": centroid, "hi_ratio": hi}


def _voiced_mask(rms: np.ndarray) -> np.ndarray:
    if rms.size == 0:
        return rms.astype(bool)
    ref = np.percentile(rms, 95) + 1e-6
    return rms > ref * 0.08


def timeline_from_phonemes(ipa: str, feats: dict[str, np.ndarray]) -> list[tuple[float, str]]:
    """Distribute phoneme visemes over the voiced frames of the audio."""
    vis = [v for v in ipa_to_visemes(ipa)]
    voiced = _voiced_mask(feats["rms"])
    idx = np.flatnonzero(voiced)
    if not vis or idx.size == 0:
        return timeline_from_audio(feats)
    speech_vis = [v for v in vis if v != "sil"] or ["aa"]
    weights = np.array([_NOMINAL_S[v] for v in speech_vis])
    cum = np.concatenate([[0], np.cumsum(weights)]) / weights.sum()
    out: list[tuple[float, str]] = []
    prev_frame = -10
    for k, v in enumerate(speech_vis):
        f = int(idx[min(int(cum[k] * idx.size), idx.size - 1)])
        if f - prev_frame > 6:  # a gap in voicing (pause) -> close the mouth first
            out.append((max(0, prev_frame + 2) / FRAME_HZ, "sil"))
        out.append((f / FRAME_HZ, v))
        prev_frame = f
    out.append(((idx[-1] + 2) / FRAME_HZ, "sil"))
    return out


def timeline_from_audio(feats: dict[str, np.ndarray]) -> list[tuple[float, str]]:
    """Language independent estimate from spectrum shape only."""
    rms, cen, hi = feats["rms"], feats["centroid"], feats["hi_ratio"]
    voiced = _voiced_mask(rms)
    ref = np.percentile(rms, 95) + 1e-6
    out: list[tuple[float, str]] = []
    last = None
    for i in range(rms.size):
        if not voiced[i]:
            v = "sil"
        elif hi[i] > 0.35:
            v = "SS"
        elif rms[i] < ref * 0.25:
            v = "nn"
        elif cen[i] < 900:
            v = "ou" if rms[i] < ref * 0.5 else "oh"
        elif cen[i] < 1700:
            v = "aa"
        elif cen[i] < 2600:
            v = "E"
        else:
            v = "ih"
        if v != last:
            out.append((i / FRAME_HZ, v))
            last = v
    return out


def curves_from_timeline(timeline: list[tuple[float, str]], feats: dict[str, np.ndarray], duration_s: float,
                         fps: int = 60, attack_s: float = 0.035, release_s: float = 0.07) -> dict:
    """Sample ARKit curves at fps with attack/release smoothing, jaw scaled by loudness."""
    n = max(1, int(np.ceil(duration_s * fps)))
    target = np.zeros((n, len(ARKIT_CURVES)), np.float32)
    ci = {c: i for i, c in enumerate(ARKIT_CURVES)}
    times = [t for t, _ in timeline]
    rms = feats["rms"]
    ref = np.percentile(rms, 95) + 1e-6 if rms.size else 1.0
    j = 0
    for f in range(n):
        t = f / fps
        while j + 1 < len(timeline) and times[j + 1] <= t:
            j += 1
        v = timeline[j][1] if timeline and times[0] <= t else "sil"
        loud = float(np.clip(rms[min(int(t * FRAME_HZ), rms.size - 1)] / ref, 0, 1.2)) if rms.size else 0
        for name, w in _VIS_POSE[v].items():
            scale = (0.45 + 0.55 * loud) if name == "jawOpen" else 1.0
            target[f, ci[name]] = w * scale
    # attack/release one-pole smoothing
    a_up = 1 - np.exp(-1 / (attack_s * fps))
    a_dn = 1 - np.exp(-1 / (release_s * fps))
    out = np.zeros_like(target)
    cur = np.zeros(len(ARKIT_CURVES), np.float32)
    for f in range(n):
        d = target[f] - cur
        cur = cur + np.where(d > 0, a_up, a_dn) * d
        out[f] = cur
    return {"fps": fps, "names": ARKIT_CURVES, "frames": np.round(out, 3).tolist()}


def lipsync(audio: np.ndarray, sr: int, ipa: str | None = None, fps: int = 60) -> tuple[list[dict], dict]:
    feats = analyze(audio, sr)
    tl = timeline_from_phonemes(ipa, feats) if ipa else timeline_from_audio(feats)
    curves = curves_from_timeline(tl, feats, audio.size / sr, fps=fps)
    return [{"t": round(t, 3), "v": v} for t, v in tl], curves
