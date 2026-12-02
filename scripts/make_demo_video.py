"""Record a demo video: the streamed Unreal vampire answers a list of questions live.

Needs the backend and scripts/run_avatar_stream.sh running. A headless browser opens /avatar,
switches the avatar to the "vampire_host" persona, asks each question as typed text, and records
the Pixel Streaming video + audio with MediaRecorder (the avatar's real voice and lip-sync,
nothing re-timed). ffmpeg then burns in the questions and answer captions and fits the result
to --seconds.

    .venv/bin/python scripts/make_demo_video.py --out docs/media/vampire_demo.mp4 --seconds 120
"""
from __future__ import annotations

import argparse
import asyncio
import base64
import json
import subprocess
import time
from pathlib import Path

import numpy as np
from playwright.async_api import async_playwright

ROOT = Path(__file__).resolve().parents[1]
EXE = Path.home() / "Library/Caches/ms-playwright/chromium_headless_shell-1254/chrome-headless-shell-mac-arm64/chrome-headless-shell"

# The user's requests in the build conversation, asked as questions, with the answers given in
# that conversation (condensed for speech). Spoken with the "say" command: same voice and
# lip-sync path as live replies, but the words are fixed so they match what was actually done.
QA = [
    ("Which MetaHuman are you using?",
     "I'm the Vampire MetaHuman you gave me, the vampire package from Fab. I'm rendered in Unreal Engine 5.8 "
     "on your Mac, and a local Python backend listens, thinks and speaks for me."),
    ("What languages do you speak?",
     "Only English. You asked to keep English and no other language, so speech recognition is pinned to English, "
     "the voice is English only, and the other languages were removed."),
    ("How did you import the vampire?",
     "The engine's automatic importer stripped my materials and left me flat grey. So the package was unpacked into "
     "the project exactly as shipped, and my skin, eyes and cape came back."),
    ("Why couldn't I see you lip syncing on the website?",
     "At first the website only drew a flat mouth, because I live inside Unreal. Now Unreal streams my picture and "
     "voice with Pixel Streaming, so you can watch me and talk to me right in the browser."),
    ("Your lip sync was not accurate. What changed?",
     "The old lip sync guessed the timing and skipped some vowels. Now it uses the exact length of every sound from "
     "the voice model, so my lips close on p, b and m, and my mouth moves on time."),
    ("Why do you sound like a man now?",
     "You said my voice sounded female, because the session defaulted to a female voice. It now uses a male voice "
     "called Michael."),
    ("Can you make a two minute demo video?",
     "This is it. Every answer is spoken by me, with live lip sync from the stream. Thank you for watching, and goodnight."),
]
QUESTIONS = [q for q, _ in QA]
STYLE = "Answer in two short sentences, in character."

HOOK = """
window.__ev = [];
const _WS = window.WebSocket;
window.WebSocket = function(url, p) {
  const ws = p ? new _WS(url, p) : new _WS(url);
  if (String(url).includes('/ws')) ws.addEventListener('message', (e) => {
    if (typeof e.data !== 'string') return;
    try { const m = JSON.parse(e.data); window.__ev.push({t: performance.now(), type: m.type, data: m.data}); } catch (_) {}
  });
  return ws;
};
window.WebSocket.prototype = _WS.prototype;
Object.assign(window.WebSocket, {CONNECTING: 0, OPEN: 1, CLOSING: 2, CLOSED: 3});
"""

START_REC = """() => {
  const v = document.getElementById('video');
  const mime = ['video/webm;codecs=vp9,opus', 'video/webm;codecs=vp8,opus', 'video/webm'].find(m => MediaRecorder.isTypeSupported(m));
  window.__chunks = [];
  window.__rec = new MediaRecorder(v.srcObject, {mimeType: mime, videoBitsPerSecond: 8_000_000, audioBitsPerSecond: 160_000});
  window.__rec.ondataavailable = (e) => e.data.size && window.__chunks.push(e.data);
  window.__rec.start(1000);
  window.__t0 = performance.now();
  return {mime, t0: window.__t0, tracks: v.srcObject.getTracks().map(t => t.kind)};
}"""

STOP_REC = """async () => {
  await new Promise(r => { window.__rec.onstop = r; window.__rec.stop(); });
  const b = new Blob(window.__chunks, {type: window.__rec.mimeType});
  const buf = new Uint8Array(await b.arrayBuffer());
  let s = ''; for (let i = 0; i < buf.length; i += 32768) s += String.fromCharCode.apply(null, buf.subarray(i, i + 32768));
  return btoa(s);
}"""


def ass_time(t: float) -> str:
    t = max(0.0, t)
    h, rem = divmod(t, 3600)
    m, s = divmod(rem, 60)
    return f"{int(h)}:{int(m):02d}:{s:05.2f}"


def esc(text: str) -> str:
    return text.replace("\\", "").replace("{", "(").replace("}", ")").replace("\n", " ")


def build_ass(cues: list[tuple[float, float, str, str]], w: int, h: int) -> str:
    u = w * 0.85 if h > w else h  # caption scale base: height for landscape, width for portrait
    portrait = h > w
    head = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {w}
PlayResY: {h}
WrapStyle: 0

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Q,Helvetica Neue,{int(u * (0.062 if portrait else 0.042))},&H00FFFFFF,&H00FFFFFF,&H00000000,&H99101010,1,0,0,0,100,100,0,0,3,{int(u * 0.02)},0,8,{int(w * 0.06)},{int(w * 0.06)},{int(h * (0.07 if portrait else 0.05))},1
Style: A,Helvetica Neue,{int(u * (0.058 if portrait else 0.038))},&H00FFFFFF,&H00FFFFFF,&H00000000,&H00000000,{1 if portrait else 0},0,0,0,100,100,0,0,1,{max(3, int(u * 0.006))},1,2,{int(w * 0.07)},{int(w * 0.07)},{int(h * (0.12 if portrait else 0.06))},1
Style: T,Helvetica Neue,{int(u * (0.036 if portrait else 0.03))},&H00D8D8D8,&H00FFFFFF,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,2,0,{8 if portrait else 7},30,30,{int(h * 0.025) if portrait else 24},1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    lines = [f"Dialogue: 0,{ass_time(a)},{ass_time(b)},{st},,0,0,0,,{esc(tx)}" for a, b, st, tx in cues]
    return head + "\n".join(lines) + "\n"


async def record(url: str, questions: list[str], gap_s: float, persona: str, answers: list[str] | None = None,
                 styles: list[str] | None = None) -> tuple[bytes, list, dict]:
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True, executable_path=str(EXE),
                                          args=["--autoplay-policy=no-user-gesture-required"])
        page = await browser.new_page(viewport={"width": 1280, "height": 760})
        await page.add_init_script(HOOK)
        await page.goto(url)
        await page.wait_for_function("document.getElementById('video').videoWidth > 0", timeout=60000)
        await page.wait_for_function("document.getElementById('state').dataset.s === 'listening' || document.getElementById('state').dataset.s === 'idle'", timeout=30000)
        await page.evaluate(f"send('config', {{persona: {json.dumps(persona)}, mic_enabled: false}})")
        await asyncio.sleep(1.0)
        info = await page.evaluate(START_REC)
        print("recording", info)
        await asyncio.sleep(1.5)
        marks = []
        for k, q in enumerate(questions):
            n0 = await page.evaluate("window.__ev.length")
            tq = await page.evaluate("performance.now()")
            if answers:
                await asyncio.sleep(1.2)  # let the viewer read the question first
                await page.evaluate(f"send('say', {{text: {json.dumps(answers[k])}}})")
            else:
                style = styles[k] if styles else STYLE
                await page.evaluate(f"send('text_input', {{text: {json.dumps(q + ' (' + style + ')')}}})")
            t_start = time.time()
            spoke = False
            while time.time() - t_start < 60:
                evs = await page.evaluate(f"window.__ev.slice({n0}).map(e => [e.type, e.data.state || ''])")
                if any(t == "state" and s == "speaking" for t, s in evs):
                    spoke = True
                if spoke and any(t == "state" and s in ("listening", "idle") for t, s in evs[[i for i, (t, s) in enumerate(evs) if s == "speaking"][0]:]):
                    break
                await asyncio.sleep(0.2)
            marks.append({"q": q, "t": tq, "n0": n0})
            if not spoke:
                print(f"WARNING: no spoken answer for: {q}")
            print(f"answered: {q}  ({time.time() - t_start:.1f}s)")
            await asyncio.sleep(gap_s)
        events = await page.evaluate("window.__ev")
        b64 = await page.evaluate(STOP_REC)
        t0 = info["t0"]
        await browser.close()
    return base64.b64decode(b64), events, {"t0": t0, "marks": marks}


def cues_from(events: list, meta: dict, av_delay_s: float) -> tuple[list, list]:
    t0 = meta["t0"]
    cues, transcript = [], []
    marks = meta["marks"]
    for k, mk in enumerate(marks):
        end_n = marks[k + 1]["n0"] if k + 1 < len(marks) else len(events)
        evs = events[mk["n0"]:end_n]
        tq = (mk["t"] - t0) / 1000
        tts = [e for e in evs if e["type"] == "tts_start"]
        done = [e for e in evs if e["type"] == "state" and e["data"].get("state") in ("listening", "idle")]
        t_end = ((done[-1]["t"] if done else evs[-1]["t"]) - t0) / 1000 + av_delay_s
        t_end = max(t_end, max((max((e["t"] - t0) / 1000 + av_delay_s, 0) for e in tts), default=0))
        cues.append((max(0, tq - 0.2), t_end + 0.3, "Q", mk["q"]))
        # Sentences are synthesized faster than they are spoken, so tts_start arrives early. Unreal plays
        # them back to back: a sentence starts when it arrived or when the previous one finished.
        play = 0.0
        for e in tts:
            a = max((e["t"] - t0) / 1000 + av_delay_s, play)
            play = a + float(e["data"].get("duration_s", 0.0))
            cues.append((a, play, "A", e["data"].get("text", "")))
        reply = next((e["data"]["text"] for e in evs if e["type"] == "llm_done"), " ".join(e["data"].get("text", "") for e in tts))
        transcript.append({"question": mk["q"], "answer": reply, "asked_at_s": round(tq, 2), "ended_at_s": round(t_end, 2)})
    return cues, transcript


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://127.0.0.1:8765/avatar")
    ap.add_argument("--out", default=str(ROOT / "docs/media/vampire_demo.mp4"))
    ap.add_argument("--seconds", type=float, default=120.0)
    ap.add_argument("--gap", type=float, default=1.2)
    ap.add_argument("--persona", default="vampire_host")
    ap.add_argument("--av-delay", type=float, default=0.15, help="message-to-screen delay for captions")
    ap.add_argument("--live", action="store_true", help="let the LLM answer instead of the conversation's answers")
    ap.add_argument("--questions", help='JSON file: [{"q": "...", "style": "answer instructions"}]; implies --live')
    ap.add_argument("--title", help="small caption shown in the corner for the whole video")
    ap.add_argument("--size", default="1280x720", help="output WxH, e.g. 1080x1920 for 9:16 (render Unreal at the same size)")
    ap.add_argument("--reencode", help="rebuild captions + mp4 from a previous run's folder (raw.webm, events.json)")
    a = ap.parse_args()

    out = Path(a.out)
    work = out.with_suffix("")
    work.mkdir(parents=True, exist_ok=True)
    questions, styles = QUESTIONS, None
    if a.questions:
        items = json.loads(Path(a.questions).read_text())
        questions, styles = [i["q"] for i in items], [i.get("style", STYLE) for i in items]
        says = [i.get("say") for i in items]
        a.live = not all(says)
        if not a.live:
            QA[:] = list(zip(questions, says))
    if a.reencode:
        work = Path(a.reencode)
        saved = json.loads((work / "events.json").read_text())
        events, meta = saved["events"], saved["meta"]
    else:
        raw, events, meta = asyncio.run(record(a.url, questions, a.gap, a.persona,
                                               None if a.live else [ans for _, ans in QA], styles))
        (work / "raw.webm").write_bytes(raw)
        (work / "events.json").write_text(json.dumps({"events": events, "meta": meta}))
    webm = work / "raw.webm"
    cues, transcript = cues_from(events, meta, a.av_delay)
    recorded = max(b for _, b, _, _ in cues) + 0.8
    if recorded > a.seconds:
        print(f"answers run {recorded:.1f}s, longer than {a.seconds:.0f}s: keeping them whole")
        a.seconds = float(np.ceil(recorded + 1.0))
    cues.insert(0, (0, a.seconds, "T", a.title or ("Vampire MetaHuman · Unreal Engine 5.8 · live LLM answers" if a.live else "Vampire MetaHuman · Unreal Engine 5.8 · live lip sync, answers from the build chat")))
    W, H = map(int, a.size.lower().split("x"))
    (work / "captions.ass").write_text(build_ass(cues, W, H))
    (work / "transcript.json").write_text(json.dumps(transcript, indent=1))
    print(f"recorded answers span {recorded:.1f}s; video {a.seconds:.0f}s")

    vf = f"fps=30,scale={W}:{H}:force_original_aspect_ratio=decrease,pad={W}:{H}:(ow-iw)/2:(oh-ih)/2,tpad=stop_mode=clone:stop_duration={max(0.0, a.seconds - recorded) + 2},subtitles={work / 'captions.ass'}"
    cmd = ["ffmpeg", "-y", "-loglevel", "error", "-i", str(webm), "-vf", vf,
           "-af", f"apad,atrim=0:{a.seconds}", "-t", str(a.seconds),
           "-c:v", "libx264", "-preset", "medium", "-crf", "18", "-pix_fmt", "yuv420p",
           "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart", str(out)]
    subprocess.run(cmd, check=True)
    print("wrote", out)


if __name__ == "__main__":
    main()
