"""End-to-end voice test against a running backend.

User speech is synthesised with macOS `say` (a different engine from the avatar's voice),
streamed to /ws in real time as 100 ms PCM frames followed by silence, exactly like a mic.
Measures, per turn: ASR result, LLM reply, time from end of user speech to the first
avatar audio byte, and whether lip-sync curves arrived for every audio stream.

    .venv/bin/python -m evaluation.e2e_voice --scenario basic
    .venv/bin/python -m evaluation.e2e_voice --scenario conversation
    .venv/bin/python -m evaluation.e2e_voice --scenario interrupt
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import subprocess
import tempfile
import time
import uuid

import numpy as np
import soundfile as sf
import websockets

from backend.websocket.protocol import HEADER_SIZE, BinaryKind, pack_binary

SCENARIOS = {
    "basic": [("Samantha", "en", "Hi! What is the capital of France?")],
    "conversation": [  # multi-turn context: the follow-up only makes sense with memory of turn 1
        ("Samantha", "en", "Hello, can you tell me one interesting fact about the moon?"),
        ("Daniel", "en", "How far away is it from the Earth?"),
        ("Samantha", "en", "And how long would it take to fly there?"),
    ],
    "interrupt": [  # demo scenario 3
        ("Samantha", "en", "Please explain in detail how a jet engine works, step by step."),
        ("Samantha", "en", "Stop. Actually, what time zone is Tokyo in?"),
    ],
}


def say_to_16k(voice: str, text: str) -> np.ndarray:
    with tempfile.TemporaryDirectory() as td:
        p = os.path.join(td, "u.wav")
        subprocess.run(["say", "-v", voice, "-o", p, "--file-format=WAVE", "--data-format=LEI16@16000", text], check=True)
        a, sr = sf.read(p, dtype="int16")
    assert sr == 16000
    return a


class Client:
    def __init__(self, url: str):
        self.url = url
        self.sid = uuid.uuid4()
        self.seq = 0
        self.events: list[tuple[float, dict | tuple]] = []
        self.ws = None

    def _seq(self):
        self.seq += 1
        return self.seq

    async def connect(self, cfg: dict):
        self.ws = await websockets.connect(self.url, max_size=None)
        await self.send("session_init", {"config": cfg})
        self.reader = asyncio.create_task(self._read())
        while not any(isinstance(e, dict) and e["type"] == "session_ready" for _, e in self.events):
            await asyncio.sleep(0.05)
        ready = next(e for _, e in self.events if isinstance(e, dict) and e["type"] == "session_ready")
        self.sid = uuid.UUID(ready["data"]["session_id"])
        return ready["data"]

    async def send(self, t, data=None):
        await self.ws.send(json.dumps({"type": t, "session_id": str(self.sid), "seq": self._seq(),
                                       "ts": int(time.time() * 1000), "data": data or {}}))

    async def _read(self):
        async for m in self.ws:
            now = time.perf_counter()
            if isinstance(m, bytes):
                stream_id = int.from_bytes(m[6:8], "little")
                self.events.append((now, ("audio", stream_id, len(m) - HEADER_SIZE, bool(m[5] & 1))))
            else:
                msg = json.loads(m)
                self.events.append((now, msg))
                if msg["type"] == "tts_end":  # pretend playback finished instantly
                    pass

    async def stream_audio(self, pcm: np.ndarray, tail_silence_s: float = 1.2):
        """Real-time pacing. Returns perf_counter time at which the speech itself ended."""
        step = 1600
        t_start = time.perf_counter()
        for i in range(0, pcm.size, step):
            await self.ws.send(pack_binary(BinaryKind.MIC_AUDIO, self.sid, self._seq(), pcm[i:i + step].tobytes()))
            target = t_start + (i + step) / 16000
            await asyncio.sleep(max(0, target - time.perf_counter()))
        speech_end = time.perf_counter()
        silence = np.zeros(step, np.int16)
        for k in range(int(tail_silence_s * 10)):
            await self.ws.send(pack_binary(BinaryKind.MIC_AUDIO, self.sid, self._seq(), silence.tobytes()))
            await asyncio.sleep(0.1)
        return speech_end

    def since(self, t0):
        return [(t, e) for t, e in self.events if t >= t0]

    async def wait_for(self, pred, t0, timeout=60):
        end = time.perf_counter() + timeout
        while time.perf_counter() < end:
            for t, e in self.since(t0):
                if pred(e):
                    return t, e
            await asyncio.sleep(0.02)
        return None, None


def is_type(*types):
    return lambda e: isinstance(e, dict) and e["type"] in types


async def run_turn(c: Client, voice, lang, text, t_mark=None):
    t0 = time.perf_counter()
    if voice:
        pcm = say_to_16k(voice, text)
        speech_end = await c.stream_audio(pcm)
    else:
        await c.send("text_input", {"text": text})
        speech_end = time.perf_counter()
    _, done = await c.wait_for(is_type("llm_done", "error"), t0, timeout=90)
    t_audio, _ = await c.wait_for(lambda e: isinstance(e, tuple) and e[0] == "audio", t0, timeout=30)
    await asyncio.sleep(0.5)
    evs = [e for _, e in c.since(t0)]
    final = next((e["data"] for e in evs if isinstance(e, dict) and e["type"] == "transcript_final"), None)
    partials = [e["data"]["text"] for e in evs if isinstance(e, dict) and e["type"] == "transcript_partial"]
    starts = [e["data"] for e in evs if isinstance(e, dict) and e["type"] == "tts_start"]
    curves = {e["data"]["stream_id"] for e in evs if isinstance(e, dict) and e["type"] == "face_curves"}
    errors = [e["data"] for e in evs if isinstance(e, dict) and e["type"] == "error"]
    turn_metrics = next((e["data"]["turn"] for e in evs if isinstance(e, dict) and e["type"] == "metrics"), None)
    # tell the server playback finished so it returns to listening
    for s in starts:
        await c.send("playback_status", {"stream_id": s["stream_id"], "status": "finished"})
    return {
        "input_language": lang, "input_text": text, "input_mode": "speech" if voice else "text",
        "asr_text": final and final["text"],
        "n_partials": len(partials), "reply": done and done["data"].get("text"),
        "tts_providers": sorted({s["provider"] for s in starts}),
        "audio_streams": len(starts), "streams_with_curves": len(curves & {s["stream_id"] for s in starts}),
        "end_of_speech_to_first_audio_ms": round((t_audio - speech_end) * 1000) if t_audio else None,
        "server_marks_ms": turn_metrics, "errors": errors,
    }


async def scenario_interrupt(c: Client):
    (v1, _, q1), (v2, _, q2) = SCENARIOS["interrupt"]
    t0 = time.perf_counter()
    await c.stream_audio(say_to_16k(v1, q1))
    t_audio, _ = await c.wait_for(lambda e: isinstance(e, tuple) and e[0] == "audio", t0, timeout=60)
    if not t_audio:
        return {"error": "avatar never started speaking"}
    barge_pcm = say_to_16k(v2, q2)  # synthesise BEFORE starting the clock
    await asyncio.sleep(1.0)  # avatar is mid-sentence
    t_barge = time.perf_counter()
    task = asyncio.create_task(c.stream_audio(barge_pcm))
    t_int, ev = await c.wait_for(lambda e: is_type("state")(e) and e["data"]["state"] == "interrupted", t_barge, 20)
    await task
    _, done = await c.wait_for(is_type("llm_done"), t_int or t_barge, 60)
    finals = [e["data"]["text"] for _, e in c.since(t_barge) if is_type("transcript_final")(e)]
    return {
        "interrupted": bool(t_int), "stop_stream_ids": ev and ev["data"].get("stop_stream_ids"),
        "barge_audio_start_to_interrupt_ms": round((t_int - t_barge) * 1000) if t_int else None,
        "note": "includes VAD min-speech (200-250 ms) by design",
        "new_question_asr": finals, "new_reply": done and done["data"]["text"],
    }


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="ws://127.0.0.1:8765/ws")
    ap.add_argument("--scenario", default="basic", choices=list(SCENARIOS))
    ap.add_argument("--out", default=None)
    a = ap.parse_args()
    c = Client(a.url)
    ready = await c.connect({"mode": "continuous", "persona": "assistant"})
    results = {"scenario": a.scenario, "providers": ready.get("providers"), "turns": []}
    if a.scenario == "interrupt":
        results["interrupt"] = await scenario_interrupt(c)
    else:
        for voice, lang, text in SCENARIOS[a.scenario]:
            results["turns"].append(await run_turn(c, voice, lang, text))
    await c.ws.close()
    out = json.dumps(results, ensure_ascii=False, indent=1)
    print(out)
    if a.out:
        with open(a.out, "w") as f:
            f.write(out)


if __name__ == "__main__":
    asyncio.run(main())
