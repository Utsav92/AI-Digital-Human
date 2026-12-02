"""Lip-sync: phoneme timing -> visemes -> ARKit blendshape curves.

Primary path (Kokoro TTS): the TTS model predicts a duration for every phoneme it speaks
(``pred_dur``, 600 samples = 25 ms per unit at 24 kHz; the durations sum exactly to the audio
length). ``segments_from_durations`` turns those into exact phoneme start/end times, so
visemes land where the sound is instead of being spread evenly over the audio.

Curves are built with a dominance-function coarticulation model (after Cohen & Massaro 1993):
every phoneme pulls each curve toward its target pose with a strength that peaks at the
phoneme's centre and falls off with time. Lip consonants (p b m, f v, rounded vowels) dominate
the lips; tongue consonants (t d n k s ...) barely constrain the lips and mostly inherit them
from neighbouring vowels, as real speech does. Bilabials are forced to a full lip closure.
Curves lead the audio slightly (``lead_s``): lips visibly move before the sound, and Unreal shows
a pose a frame or two after it is computed.

Fallbacks: IPA without durations is spread over the voiced audio; no phonemes at all uses
spectral features only.

Curve names follow Apple ARKit, which MetaHuman faces accept through Live Link.
Times are seconds from the start of the chunk's audio.
"""
from __future__ import annotations

import numpy as np

VISEMES = ["sil", "PP", "FF", "TH", "DD", "kk", "CH", "SS", "nn", "RR", "aa", "E", "ih", "oh", "ou", "hh"]

# Phoneme symbol -> viseme(s). Covers Kokoro/misaki English (incl. its diphthong letters
# A=eɪ I=aɪ O=oʊ W=aʊ Y=ɔɪ Q=əʊ and ᵊ ᵻ ɚ ɾ) plus plain IPA.
_PH: dict[str, tuple[str, ...]] = {}
for chars, v in [
    ("pbm", ("PP",)), ("fvʋ", ("FF",)), ("θð", ("TH",)), ("tdɾʈɖT", ("DD",)), ("kgŋqɡxɣχ", ("kk",)),
    ("ʃʒʧʤɕʑʨʥ", ("CH",)), ("szʂʐʦʣS", ("SS",)), ("nlɲɳɭ", ("nn",)), ("ɹrʁɻ", ("RR",)),
    ("ɚɝ", ("RR",)), ("aɑæɐʌ", ("aa",)), ("eɛəɜœᵊ", ("E",)), ("iɪjyʏɨᵻ", ("ih",)),
    ("oɔɒø", ("oh",)), ("uʊwɯ", ("ou",)), ("hʔç", ("hh",)),
]:
    for c in chars:
        _PH[c] = v
_PH.update({"A": ("E", "ih"), "I": ("aa", "ih"), "O": ("oh", "ou"), "W": ("aa", "ou"), "Y": ("oh", "ih"), "Q": ("E", "ou")})
_AFFRICATES = {"tʃ": "CH", "dʒ": "CH", "ts": "SS", "dz": "SS"}
_MARKS = set("ˈˌːˑ̃ʰʲ")  # stress / length / diacritics: no shape of their own
_PAUSE = set(".,!?;:—…\"“”()")
_VOWEL_VIS = {"aa", "E", "ih", "oh", "ou"}

ARKIT_CURVES = ["jawOpen", "mouthClose", "mouthFunnel", "mouthPucker", "mouthStretchLeft", "mouthStretchRight",
                "mouthSmileLeft", "mouthSmileRight", "mouthPressLeft", "mouthPressRight", "mouthRollLower",
                "mouthRollUpper", "mouthUpperUpLeft", "mouthUpperUpRight", "mouthLowerDownLeft",
                "mouthLowerDownRight", "mouthShrugUpper", "tongueOut"]

# Target poses (final curve values; Unreal applies them with gain 1.0).
_VIS_POSE: dict[str, dict[str, float]] = {
    "sil": {},
    "hh": {"jawOpen": 0.12},
    "PP": {"mouthClose": 0.35, "mouthPressLeft": 0.55, "mouthPressRight": 0.55, "mouthRollLower": 0.2, "mouthRollUpper": 0.15},
    "FF": {"mouthRollLower": 0.65, "mouthUpperUpLeft": 0.3, "mouthUpperUpRight": 0.3, "jawOpen": 0.07},
    "TH": {"tongueOut": 0.4, "jawOpen": 0.16, "mouthLowerDownLeft": 0.15, "mouthLowerDownRight": 0.15},
    "DD": {"jawOpen": 0.17, "mouthLowerDownLeft": 0.15, "mouthLowerDownRight": 0.15},
    "kk": {"jawOpen": 0.22},
    "CH": {"mouthFunnel": 0.5, "mouthPucker": 0.25, "jawOpen": 0.13, "mouthShrugUpper": 0.25,
           "mouthUpperUpLeft": 0.15, "mouthUpperUpRight": 0.15},
    "SS": {"jawOpen": 0.06, "mouthStretchLeft": 0.35, "mouthStretchRight": 0.35, "mouthUpperUpLeft": 0.15,
           "mouthUpperUpRight": 0.15, "mouthLowerDownLeft": 0.2, "mouthLowerDownRight": 0.2},
    "nn": {"jawOpen": 0.14},
    "RR": {"mouthFunnel": 0.35, "mouthPucker": 0.3, "jawOpen": 0.16},
    "aa": {"jawOpen": 0.6, "mouthLowerDownLeft": 0.3, "mouthLowerDownRight": 0.3, "mouthUpperUpLeft": 0.1, "mouthUpperUpRight": 0.1},
    "E": {"jawOpen": 0.36, "mouthStretchLeft": 0.3, "mouthStretchRight": 0.3, "mouthLowerDownLeft": 0.2, "mouthLowerDownRight": 0.2},
    "ih": {"jawOpen": 0.2, "mouthStretchLeft": 0.45, "mouthStretchRight": 0.45, "mouthSmileLeft": 0.2, "mouthSmileRight": 0.2},
    "oh": {"jawOpen": 0.42, "mouthFunnel": 0.6, "mouthPucker": 0.3},
    "ou": {"jawOpen": 0.14, "mouthPucker": 0.8, "mouthFunnel": 0.4},
}
# Dominance (lips, jaw): how strongly a viseme holds each part against its neighbours.
_DOM: dict[str, tuple[float, float]] = {
    "sil": (0.6, 0.6), "hh": (0.05, 0.1),
    "PP": (4.0, 3.0), "FF": (3.0, 1.5), "TH": (0.8, 1.0), "CH": (1.6, 0.8), "RR": (1.2, 0.6),
    "DD": (0.25, 0.7), "kk": (0.15, 0.6), "SS": (0.6, 1.2), "nn": (0.2, 0.6),
    "aa": (0.9, 1.2), "E": (0.9, 1.0), "ih": (0.9, 1.0), "oh": (1.4, 1.0), "ou": (1.8, 0.9),
}
_JAW = {"jawOpen"}
_NOMINAL_S = {v: (0.09 if v in _VOWEL_VIS else 0.06) for v in VISEMES}

FRAME_HZ = 100
KOKORO_FRAME_S = 600 / 24000  # one pred_dur unit


# ------------------------------------------------------------------ phoneme timing
KOKORO_ONSET_SHIFT = 3  # frames; Kokoro's own timestamps subtract 3 BOS frames (measured here: audio ~55 ms early)


def segments_from_durations(phonemes: str, pred_dur, vocab, frame_s: float = KOKORO_FRAME_S,
                            shift_frames: int = KOKORO_ONSET_SHIFT) -> list[tuple[float, float, str]] | None:
    """Exact (start_s, end_s, symbol) per phoneme from Kokoro's predicted durations.

    Kokoro feeds the model only the symbols present in its vocab, wrapped in BOS/EOS, so
    ``pred_dur`` has len(kept)+2 entries. Returns None if that does not hold.
    """
    durs = [int(d) for d in (pred_dur.tolist() if hasattr(pred_dur, "tolist") else pred_dur)]
    kept = [c for c in phonemes if c in vocab]
    if len(durs) != len(kept) + 2:
        return None
    t = max(0, durs[0] - shift_frames) * frame_s
    out: list[tuple[float, float, str]] = []
    carry = 0.0  # a stress mark's time belongs to the phoneme it marks (the next one)
    for c, d in zip(kept, durs[1:-1]):
        dt = d * frame_s
        if c in _MARKS:
            carry += dt
        else:
            out.append((t - carry, t + dt, c))
            carry = 0.0
        t += dt
    return out


def visemes_from_segments(segs: list[tuple[float, float, str]]) -> list[tuple[float, float, str]]:
    """Phoneme segments -> viseme segments (diphthongs split 60/40, pauses -> sil, merges repeats)."""
    out: list[tuple[float, float, str]] = []
    i = 0
    while i < len(segs):
        s, e, c = segs[i]
        if i + 1 < len(segs) and c + segs[i + 1][2] in _AFFRICATES:
            out.append((s, segs[i + 1][1], _AFFRICATES[c + segs[i + 1][2]]))
            i += 2
            continue
        if c in _PAUSE:
            out.append((s, e, "sil"))
        elif c == " ":
            if e - s >= 0.12:  # a real pause between words
                out.append((s, e, "sil"))
        elif c in _PH:
            v = _PH[c]
            if len(v) == 2:
                m = s + (e - s) * 0.6
                out += [(s, m, v[0]), (m, e, v[1])]
            else:
                out.append((s, e, v[0]))
        i += 1
    merged: list[tuple[float, float, str]] = []
    for seg in out:
        if merged and merged[-1][2] == seg[2] and abs(merged[-1][1] - seg[0]) < 1e-6:
            merged[-1] = (merged[-1][0], seg[1], seg[2])
        else:
            merged.append(seg)
    return merged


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
        if c == " " or c in _PAUSE:
            out.append("sil")
        elif c in _PH:
            out.extend(_PH[c])
        i += 1
    return [v for j, v in enumerate(out) if j == 0 or v != out[j - 1]]


# ------------------------------------------------------------------ audio features (fallbacks, jaw emphasis)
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


def _points_to_segments(points: list[tuple[float, str]], end_s: float) -> list[tuple[float, float, str]]:
    segs = []
    for k, (t, v) in enumerate(points):
        e = points[k + 1][0] if k + 1 < len(points) else end_s
        if e > t:
            segs.append((t, e, v))
    return segs


def timeline_from_phonemes(ipa: str, feats: dict[str, np.ndarray]) -> list[tuple[float, str]]:
    """Fallback without durations: distribute phoneme visemes over the voiced frames."""
    vis = ipa_to_visemes(ipa)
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
        if f - prev_frame > 6:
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


# ------------------------------------------------------------------ curves
def curves_from_segments(segs: list[tuple[float, float, str]], feats: dict[str, np.ndarray], duration_s: float,
                         fps: int = 60, lead_s: float = 0.045) -> dict:
    """Dominance-blended ARKit curves sampled at ``fps``.

    value_c(t) = sum_i D_ic(t) * T_ic / sum_i D_ic(t),  D_ic(t) = a_ic * exp(-((t - mid_i) / w_i)^2)
    with w_i = half the segment length + 35 ms, plus silence padding at both ends.
    """
    n = max(1, int(np.ceil(duration_s * fps)))
    nc = len(ARKIT_CURVES)
    ci = {c: i for i, c in enumerate(ARKIT_CURVES)}
    pad = [(-0.4, 0.0, "sil")] if not segs or segs[0][0] > -0.4 else []
    end = max(duration_s, segs[-1][1] if segs else 0.0)
    segs = pad + list(segs) + [(end, end + 0.4, "sil")]

    m = len(segs)
    mids = np.array([(s + e) / 2 for s, e, _ in segs])
    widths = np.array([(e - s) / 2 + 0.035 for s, e, _ in segs])
    targets = np.zeros((m, nc), np.float32)
    alphas = np.zeros((m, nc), np.float32)
    for k, (_, _, v) in enumerate(segs):
        lip_a, jaw_a = _DOM[v]
        alphas[k] = lip_a
        alphas[k, ci["jawOpen"]] = jaw_a
        for name, w in _VIS_POSE[v].items():
            targets[k, ci[name]] = w

    t = np.arange(n) / fps + lead_s
    dist = (t[:, None] - mids[None, :]) / widths[None, :]
    g = np.exp(-dist ** 2)  # (n, m)
    num = np.einsum("nm,mc->nc", g, alphas * targets)
    den = np.einsum("nm,mc->nc", g, alphas) + 1e-6
    out = num / den

    # Jaw emphasis follows loudness a little (stressed syllables open wider).
    rms = feats.get("rms", np.zeros(0))
    if rms.size:
        ref = np.percentile(rms, 95) + 1e-6
        loud = np.clip(rms[np.clip(((t - lead_s) * FRAME_HZ).astype(int), 0, rms.size - 1)] / ref, 0, 1.2)
        out[:, ci["jawOpen"]] *= 0.75 + 0.3 * loud

    # Bilabials must seal: inside every p/b/m, the lips close and the jaw rests nearly shut.
    for s, e, v in segs:
        if v != "PP":
            continue
        a, b = int(np.floor((s - lead_s) * fps)), int(np.ceil((e - lead_s) * fps))
        core = slice(max(a, 0), min(max(b, a + 1), n))
        out[core, ci["jawOpen"]] = np.minimum(out[core, ci["jawOpen"]], 0.04)
        for name in ("mouthPressLeft", "mouthPressRight", "mouthClose"):
            out[core, ci[name]] = np.maximum(out[core, ci[name]], _VIS_POSE["PP"][name])
        for name in ("mouthFunnel", "mouthLowerDownLeft", "mouthLowerDownRight", "mouthUpperUpLeft", "mouthUpperUpRight"):
            out[core, ci[name]] *= 0.3
    return {"fps": fps, "names": ARKIT_CURVES, "frames": np.round(np.clip(out, 0, 1), 3).tolist()}


def lipsync(audio: np.ndarray, sr: int, ipa: str | None = None, fps: int = 60,
            segments: list[tuple[float, float, str]] | None = None, lead_s: float = 0.045
            ) -> tuple[list[dict], dict]:
    """Returns (viseme events [{t, v}], ARKit curve track).

    ``segments``: exact phoneme timing from the TTS (preferred); else ``ipa`` is spread over the
    voiced audio; else the audio spectrum alone is used.
    """
    feats = analyze(audio, sr)
    duration = audio.size / sr
    if segments:
        vsegs = visemes_from_segments(segments)
    else:
        points = timeline_from_phonemes(ipa, feats) if ipa else timeline_from_audio(feats)
        vsegs = _points_to_segments(points, duration)
    curves = curves_from_segments(vsegs, feats, duration, fps=fps, lead_s=lead_s)
    return [{"t": round(s, 3), "v": v} for s, _, v in vsegs], curves
