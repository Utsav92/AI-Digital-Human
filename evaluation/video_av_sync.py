"""Measure lip sync in a finished video: mouth movement (pixels) vs speech loudness (audio).

Mouth openness = how dark the mouth region is (the vampire's skin is pale; an open mouth shows
the dark interior). Speech = audio RMS at the video frame rate. The best cross-correlation lag
between the two says whether the mouth leads (+) or lags (-) the sound.

    .venv/bin/python evaluation/video_av_sync.py docs/media/vampire_demo.mp4 [--roi 600,405,80,50]
"""
from __future__ import annotations

import argparse
import json
import subprocess

import numpy as np


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("video")
    ap.add_argument("--roi", default="598,402,84,56", help="x,y,w,h of the mouth in the 1280x720 video")
    ap.add_argument("--fps", type=int, default=30)
    a = ap.parse_args()
    x, y, w, h = map(int, a.roi.split(","))
    vid = subprocess.run(["ffmpeg", "-loglevel", "error", "-i", a.video, "-vf", f"fps={a.fps},crop={w}:{h}:{x}:{y},format=gray",
                          "-f", "rawvideo", "-"], capture_output=True, check=True).stdout
    frames = np.frombuffer(vid, np.uint8).reshape(-1, h, w).astype(np.float32)
    mouth = (frames < 90).mean(axis=(1, 2))  # share of dark pixels in the mouth box
    aud = subprocess.run(["ffmpeg", "-loglevel", "error", "-i", a.video, "-ac", "1", "-ar", "16000", "-f", "s16le", "-"],
                         capture_output=True, check=True).stdout
    pcm = np.frombuffer(aud, np.int16).astype(np.float32) / 32768
    hop = 16000 // a.fps
    n = min(len(mouth), len(pcm) // hop)
    rms = np.sqrt((pcm[: n * hop].reshape(n, hop) ** 2).mean(1))
    mouth = mouth[:n]
    speech = rms > np.percentile(rms, 95) * 0.1
    z = lambda v: (v - v.mean()) / (v.std() + 1e-9)
    mz, az = z(mouth), z(np.log(rms + 1e-4))
    best = max(range(-12, 13), key=lambda L: float(np.dot(mz[max(-L, 0): n - max(L, 0)], az[max(L, 0): n - max(-L, 0)])))
    corr = float(np.corrcoef(mz[max(-best, 0): n - max(best, 0)], az[max(best, 0): n - max(-best, 0)])[0, 1])
    res = {
        "frames": int(n),
        "mouth_open_share_while_speaking": round(float(mouth[speech].mean()), 4),
        "mouth_open_share_while_silent": round(float(mouth[~speech].mean()), 4),
        "best_lag_ms": round(best * 1000 / a.fps, 1),
        "meaning": "positive = mouth moves before the sound",
        "corr_at_best_lag": round(corr, 3),
    }
    print(json.dumps(res, indent=1))


if __name__ == "__main__":
    main()
