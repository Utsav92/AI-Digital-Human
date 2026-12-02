"""Browser check of /avatar: does the Pixel Streaming video arrive, and does the vampire answer
typed text with audio in the stream? Saves screenshots to docs/media/browser_avatar_*.png.

    .venv/bin/python evaluation/browser_avatar.py [--text "Hello"] [--url http://127.0.0.1:8765/avatar]
"""
from __future__ import annotations

import argparse
import asyncio
import json
import time
from pathlib import Path

from playwright.async_api import async_playwright

OUT = Path(__file__).resolve().parents[1] / "docs" / "media"

STATS_JS = """async () => {
  const v = document.getElementById('video');
  const r = { video_w: v.videoWidth, video_h: v.videoHeight, state: document.getElementById('state').textContent,
              subtitle: document.getElementById('subtitle').textContent,
              log: [...document.querySelectorAll('.msg')].map(e => e.className + ': ' + e.textContent) };
  if (window.pc) {
    const s = await window.pc.getStats();
    s.forEach(x => { if (x.type === 'inbound-rtp') r[x.kind] = { frames: x.framesDecoded, fps: x.framesPerSecond,
      bytes: x.bytesReceived, codec: x.codecId, audioLevel: x.audioLevel, energy: x.totalAudioEnergy }; });
  }
  return r;
}"""


async def main(url: str, text: str) -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True, executable_path=str(Path.home() / "Library/Caches/ms-playwright/chromium_headless_shell-1254/chrome-headless-shell-mac-arm64/chrome-headless-shell"),
                                          args=["--autoplay-policy=no-user-gesture-required"])
        page = await browser.new_page(viewport={"width": 1280, "height": 760})
        page.on("console", lambda m: m.type == "error" and print("console:", m.text))
        await page.add_init_script("window.__RTC = window.RTCPeerConnection; window.RTCPeerConnection = function(c){ const pc = new window.__RTC(c); window.pc = pc; return pc; }; window.RTCPeerConnection.prototype = window.__RTC.prototype;")
        await page.goto(url)
        t0 = time.time()
        while time.time() - t0 < 30:
            st = await page.evaluate(STATS_JS)
            if st.get("video_w"):
                break
            await asyncio.sleep(0.5)
        print("stream connect s:", round(time.time() - t0, 2))
        await asyncio.sleep(2)
        st = await page.evaluate(STATS_JS)
        print("idle:", json.dumps({k: st.get(k) for k in ("video_w", "video_h", "video", "audio", "state")}))
        await page.screenshot(path=str(OUT / "browser_avatar_idle.png"))
        if not st.get("video_w"):
            await browser.close()
            print("FAIL: no video")
            return 1
        await page.click("#sound")
        await page.fill("#t", text)
        await page.press("#t", "Enter")
        e0 = (st.get("audio") or {}).get("energy") or 0
        shots, t1, spoke = 0, time.time(), False
        while time.time() - t1 < 40:
            st = await page.evaluate(STATS_JS)
            if st.get("state") == "speaking" and shots < 3:
                await asyncio.sleep(0.4)
                await page.screenshot(path=str(OUT / f"browser_avatar_speaking_{shots}.png"))
                shots += 1
                spoke = True
            if spoke and st.get("state") in ("listening", "idle"):
                break
            await asyncio.sleep(0.5)
        st = await page.evaluate(STATS_JS)
        e1 = (st.get("audio") or {}).get("energy") or 0
        print("after:", json.dumps({k: st.get(k) for k in ("video", "audio", "state")}))
        print("audio energy delta:", round(e1 - e0, 4))
        print("log:", *st["log"][-4:], sep="\n  ")
        await browser.close()
        ok = spoke and e1 - e0 > 0
        print("PASS" if ok else "FAIL")
        return 0 if ok else 1


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://127.0.0.1:8765/avatar")
    ap.add_argument("--text", default="Hello! Please introduce yourself in one sentence.")
    a = ap.parse_args()
    raise SystemExit(asyncio.run(main(a.url, a.text)))
