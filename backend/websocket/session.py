"""One conversational session over one WebSocket.

Turn pipeline (continuous mode):
  mic PCM -> Silero VAD segmenter -> (partial Whisper re-decodes while speaking)
  -> end of speech -> final Whisper -> LLM token stream -> sentence segmenter
  -> TTS per sentence -> lip-sync curves -> audio + curves to client

Barge-in: if the user starts speaking while the avatar is thinking/speaking, the response
task is cancelled, queued audio is dropped and the client is told to stop playback.
"""
from __future__ import annotations

import asyncio
import contextlib
import logging
import time
import uuid
from dataclasses import dataclass, field

import numpy as np
from fastapi import WebSocket

from backend.agents.directives import StreamSegmenter
from backend.agents.personas import PERSONAS, system_prompt
from backend.config.settings import Settings
from backend.facial_animation.visemes import lipsync
from backend.monitoring.metrics import METRICS, Stopwatch
from backend.speech_recognition.asr import is_probable_hallucination
from backend.speech_recognition.vad import UtteranceSegmenter
from backend.websocket.bridge import BRIDGE
from backend.websocket.protocol import (BinaryKind, MsgType, envelope, pack_binary, parse_envelope,
                                        unpack_binary)

log = logging.getLogger("adh.session")

DROPPABLE = {MsgType.LLM_TOKEN.value, MsgType.VAD.value, MsgType.TRANSCRIPT_PARTIAL.value, MsgType.METRICS.value}
AUDIO_CHUNK_SAMPLES = 4800  # 200 ms at 24 kHz


@dataclass
class WorkingMemory:
    """Recent turns kept for context. Persisted across reconnects for a short TTL only."""
    turns: list[dict] = field(default_factory=list)
    max_chars: int = 12000
    updated: float = field(default_factory=time.time)

    def add(self, role: str, content: str) -> None:
        if self.turns and self.turns[-1]["role"] == role:
            self.turns[-1]["content"] += "\n" + content
        else:
            self.turns.append({"role": role, "content": content})
        while sum(len(t["content"]) for t in self.turns) > self.max_chars and len(self.turns) > 2:
            self.turns.pop(0)
        if self.turns and self.turns[0]["role"] != "user":
            self.turns.pop(0)
        self.updated = time.time()


class SessionStore:
    """In-process store so a client that reconnects within ``ttl_s`` resumes its context."""

    def __init__(self, ttl_s: float = 600) -> None:
        self.ttl_s = ttl_s
        self._d: dict[uuid.UUID, tuple[WorkingMemory, dict]] = {}

    def get(self, sid: uuid.UUID):
        self.gc()
        return self._d.get(sid)

    def put(self, sid: uuid.UUID, mem: WorkingMemory, cfg: dict) -> None:
        self._d[sid] = (mem, cfg)

    def delete(self, sid: uuid.UUID) -> None:
        self._d.pop(sid, None)

    def gc(self) -> None:
        now = time.time()
        for k in [k for k, (m, _) in self._d.items() if now - m.updated > self.ttl_s]:
            del self._d[k]


class Session:
    def __init__(self, ws: WebSocket, services, settings: Settings, store: SessionStore) -> None:
        self.ws = ws
        self.svc = services
        self.s = settings
        self.store = store
        self.sid = uuid.uuid4()
        self.seq = 0
        self.out: asyncio.Queue = asyncio.Queue(maxsize=512)
        self.cfg = {"persona": settings.default_persona, "mode": "continuous", "barge_in": True, "voice_gender": settings.default_voice_gender, "mic_enabled": True}
        self.mem = WorkingMemory()
        self.seg = UtteranceSegmenter(threshold=settings.vad_threshold, min_speech_ms=settings.vad_min_speech_ms,
                                      min_silence_ms=settings.vad_min_silence_ms,
                                      speech_pad_ms=settings.vad_speech_pad_ms)
        self.state = "idle"
        self.response_task: asyncio.Task | None = None
        self.cancel_evt: asyncio.Event | None = None
        self.stream_id = 0
        self.active_streams: set[int] = set()
        self.playback_done_streams: set[int] = set()
        self.ptt_active = False
        self.ptt_buf: list[np.ndarray] = []
        self.last_partial_at = 0.0
        self.partial_busy = False
        self.speech_started_at: float | None = None
        self.last_heartbeat = time.time()
        self.tasks: list[asyncio.Task] = []
        self.closed = False
        self.client = ""  # "unreal" for the avatar; its events are mirrored to attached browsers

    # ---------------------------------------------------------------- transport
    def _next_seq(self) -> int:
        self.seq += 1
        return self.seq

    async def send(self, t: MsgType, data: dict | None = None) -> None:
        msg = envelope(t, self.sid, self._next_seq(), data)
        if self.out.full() and t.value in DROPPABLE:
            METRICS.incr("dropped_messages")
            return
        await self.out.put(msg)
        if self.client == "unreal":
            BRIDGE.mirror(msg)

    async def send_audio(self, pcm16: bytes, stream_id: int, last: bool) -> None:
        await self.out.put(pack_binary(BinaryKind.TTS_AUDIO, self.sid, self._next_seq(), pcm16, stream_id, last))

    async def _sender(self) -> None:
        while True:
            m = await self.out.get()
            if isinstance(m, bytes):
                await self.ws.send_bytes(m)
            else:
                await self.ws.send_text(m)

    async def set_state(self, st: str, **extra) -> None:
        if st != self.state:
            self.state = st
            await self.send(MsgType.STATE, {"state": st, **extra})

    # ---------------------------------------------------------------- main loop
    async def run(self) -> None:
        self.tasks.append(asyncio.create_task(self._sender()))
        self.tasks.append(asyncio.create_task(self._watchdog()))
        try:
            while True:
                msg = await self.ws.receive()
                if msg["type"] == "websocket.disconnect":
                    break
                if msg.get("bytes") is not None:
                    await self._on_binary(msg["bytes"])
                elif msg.get("text") is not None:
                    await self._on_text(msg["text"])
        finally:
            await self.close()

    async def close(self) -> None:
        if self.closed:
            return
        self.closed = True
        BRIDGE.unregister(self)
        await self._cancel_response("disconnect", notify=False)
        self.store.put(self.sid, self.mem, self.cfg)
        for t in self.tasks:
            t.cancel()

    async def _watchdog(self) -> None:
        while True:
            await asyncio.sleep(self.s.heartbeat_interval_s)
            if time.time() - self.last_heartbeat > self.s.heartbeat_interval_s * 4:
                log.info("session %s heartbeat timeout", self.sid)
                with contextlib.suppress(Exception):
                    await self.ws.close(code=4000, reason="heartbeat timeout")
                return

    # ---------------------------------------------------------------- inbound
    async def _on_text(self, text: str) -> None:
        try:
            m = parse_envelope(text)
        except Exception as e:
            await self.send(MsgType.ERROR, {"code": "bad_message", "message": str(e)})
            return
        t, d = m["type"], m["data"]
        self.last_heartbeat = time.time()
        if t == MsgType.SESSION_INIT.value:
            await self._on_init(d)
        elif t == MsgType.HEARTBEAT.value:
            await self.send(MsgType.HEARTBEAT_ACK, {"client_ts": m.get("ts"), "state": self.state})
        elif t == MsgType.CONFIG.value:
            await self._apply_config(d)
        elif t == MsgType.TEXT_INPUT.value:
            txt = str(d.get("text", "")).strip()[:4000]
            if txt:
                await self._cancel_response("new_input")
                await self._start_response(txt, Stopwatch())
        elif t == MsgType.SAY.value:
            txt = str(d.get("text", "")).strip()[:4000]
            if txt:
                await self._cancel_response("new_input")
                await self._say(txt)
        elif t == MsgType.PTT_START.value:
            await self._cancel_response("ptt")
            self.ptt_active, self.ptt_buf = True, []
            await self.set_state("listening")
        elif t == MsgType.PTT_END.value:
            self.ptt_active = False
            if self.ptt_buf:
                audio = np.concatenate(self.ptt_buf)
                self.ptt_buf = []
                await self._on_utterance(audio, Stopwatch())
        elif t == MsgType.INTERRUPT.value:
            await self._cancel_response("user_stop")
        elif t == MsgType.PLAYBACK_STATUS.value:
            sid = d.get("stream_id")
            if d.get("status") == "finished" and isinstance(sid, int):
                self.playback_done_streams.add(sid)
                if self.response_task is None and self.active_streams <= self.playback_done_streams:
                    await self.set_state("listening" if self.cfg["mic_enabled"] else "idle")
            if "av_offset_ms" in d:
                METRICS.observe("av_sync_offset_ms", abs(float(d["av_offset_ms"])))
        elif t == MsgType.TOOL_RESULT.value:
            log.info("tool result: %s", d)
        else:
            await self.send(MsgType.ERROR, {"code": "unknown_type", "message": t})

    async def _on_init(self, d: dict) -> None:
        resumed = False
        if d.get("resume_session_id"):
            with contextlib.suppress(ValueError):
                old = uuid.UUID(d["resume_session_id"])
                hit = self.store.get(old)
                if hit:
                    self.sid, (self.mem, self.cfg) = old, hit
                    resumed = True
        await self._apply_config(d.get("config", {}), announce=False)
        self.client = str(d.get("client", ""))[:32]
        if self.client == "unreal":
            BRIDGE.register(self)
        await self.send(MsgType.SESSION_READY, {
            "session_id": str(self.sid), "resumed": resumed, "config": self.cfg,
            "input_audio": {"sample_rate": 16000, "format": "pcm_s16le", "channels": 1},
            "providers": self.svc.describe(), "personas": list(PERSONAS),
            "disclosure": "You are talking to an AI-generated character.",
        })
        await self.set_state("listening" if self.cfg["mic_enabled"] else "idle")

    async def _apply_config(self, d: dict, announce: bool = True) -> None:
        for k in ("persona", "mode", "barge_in", "voice_gender", "mic_enabled"):
            if k in d:
                self.cfg[k] = d[k]
        if self.cfg["persona"] not in PERSONAS:
            self.cfg["persona"] = "assistant"
        if announce:
            await self.send(MsgType.SESSION_READY, {"session_id": str(self.sid), "config": self.cfg, "updated": True})

    async def _on_binary(self, buf: bytes) -> None:
        try:
            fr = unpack_binary(buf)
        except ValueError as e:
            await self.send(MsgType.ERROR, {"code": "bad_binary", "message": str(e)})
            return
        if fr.kind == BinaryKind.MIC_AUDIO:
            if not self.cfg["mic_enabled"]:
                return
            pcm = np.frombuffer(fr.payload, dtype=np.int16)
            if self.ptt_active:
                self.ptt_buf.append(pcm.astype(np.float32) / 32768.0)
                return
            if self.cfg["mode"] != "continuous":
                return
            await self._feed_vad(pcm)
        elif fr.kind == BinaryKind.VIDEO_JPEG:
            if self.svc.vision is not None:
                self.svc.vision.submit(self, fr.payload)

    async def _feed_vad(self, pcm: np.ndarray) -> None:
        for ev in self.seg.feed(pcm):
            if ev[0] == "speech_start":
                self.speech_started_at = time.perf_counter()
                await self.send(MsgType.VAD, {"speech": True})
                if self.response_task is not None or self.state == "speaking":
                    if self.cfg["barge_in"]:
                        t0 = time.perf_counter()
                        await self._cancel_response("barge_in")
                        METRICS.observe("interrupt_handling_ms", (time.perf_counter() - t0) * 1000)
                        METRICS.incr("barge_ins")
                await self.set_state("listening")
            elif ev[0] == "speech_end":
                await self.send(MsgType.VAD, {"speech": False})
                sw = Stopwatch()
                asyncio.create_task(self._on_utterance(ev[2], sw))
        # partial transcripts while the user is still speaking
        if self.seg.in_speech and not self.partial_busy and self.response_task is None:
            now = time.perf_counter()
            if (now - self.last_partial_at) * 1000 >= self.s.asr_partial_interval_ms:
                utt = self.seg.current_utterance
                if utt.size > 16000 * 0.8:
                    self.last_partial_at = now
                    self.partial_busy = True
                    asyncio.create_task(self._partial(utt[-int(self.s.asr_partial_window_s * 16000):]))

    async def _partial(self, audio: np.ndarray) -> None:
        try:
            if not self.seg.in_speech:  # utterance already ended: the final decode has priority
                return
            t0 = time.perf_counter()
            seg = self.seg

            def job():  # re-checked on the MLX thread: a final decode queued meanwhile goes first
                return seg.in_speech and self.svc.asr.transcribe(audio, True)
            tr = await self.svc.run_mlx(job)
            if not tr:
                return
            METRICS.observe("asr_partial_ms", (time.perf_counter() - t0) * 1000)
            if tr.text and self.seg.in_speech:
                await self.send(MsgType.TRANSCRIPT_PARTIAL, {"text": tr.text})
        except Exception as e:
            log.warning("partial ASR failed: %s", e)
        finally:
            self.partial_busy = False

    async def _on_utterance(self, audio: np.ndarray, sw: Stopwatch) -> None:
        dur = audio.size / 16000
        if dur < 0.3:
            return
        await self.set_state("processing")
        try:
            tr = await self.svc.run_mlx(self.svc.asr.transcribe, audio, False)
        except Exception as e:
            await self.send(MsgType.ERROR, {"code": "asr_failed", "message": str(e)})
            await self.set_state("listening")
            return
        asr_ms = sw.mark("asr_done")
        METRICS.observe("asr_final_ms", asr_ms)
        if is_probable_hallucination(tr, dur):
            await self.set_state("listening")
            return
        await self.send(MsgType.TRANSCRIPT_FINAL, {"text": tr.text, "audio_s": round(dur, 2),
                                                   "asr_ms": round(asr_ms)})
        await self._cancel_response("new_input")
        await self._start_response(tr.text, sw)

    # ---------------------------------------------------------------- response
    async def _cancel_response(self, reason: str, notify: bool = True) -> None:
        task, evt = self.response_task, self.cancel_evt
        had_audio = bool(self.active_streams - self.playback_done_streams)
        if task is None and not had_audio:
            return
        if evt:
            evt.set()
        if task:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task
        self.response_task = None
        stop = sorted(self.active_streams - self.playback_done_streams)
        self.active_streams.clear()
        self.playback_done_streams.clear()
        if notify:
            await self.send(MsgType.STATE, {"state": "interrupted", "reason": reason, "stop_stream_ids": stop})
            self.state = "interrupted"

    async def _start_response(self, user_text: str, sw: Stopwatch) -> None:
        self.mem.add("user", user_text)
        self.cancel_evt = asyncio.Event()
        self.response_task = asyncio.create_task(self._respond(sw, self.cancel_evt))

    async def _say(self, text: str) -> None:
        """Speak a fixed line (scripted demos, announcements): same TTS + lip-sync path, no LLM."""
        self.mem.add("user", "[scripted line requested]")
        self.cancel_evt = asyncio.Event()
        self.response_task = asyncio.create_task(self._respond(Stopwatch(), self.cancel_evt, script=text))

    async def _respond(self, sw: Stopwatch, cancel: asyncio.Event, script: str | None = None) -> None:
        system = system_prompt(self.cfg["persona"])
        messages = list(self.mem.turns)
        seg = StreamSegmenter()
        tts_q: asyncio.Queue = asyncio.Queue()
        spoken: list[str] = []
        await self.set_state("thinking")
        tts_task = asyncio.create_task(self._tts_worker(tts_q, sw, cancel))
        sw.mark("llm_start")
        shown = ""
        try:
            async def scripted():
                for w in script.split(" "):
                    yield w + " "

            source = scripted() if script is not None else self.svc.llm.stream(messages, system, cancel)
            async for tok in source:
                if "llm_first_token" not in sw.marks and script is None:
                    METRICS.observe("llm_ttft_ms", sw.mark("llm_first_token") - sw.marks["llm_start"])
                for kind, val in seg.feed(tok):
                    if kind == "sentence":
                        spoken.append(val)
                        shown = " ".join(spoken)
                        await tts_q.put(val)
                    elif kind == "expression":
                        await self.send(MsgType.EXPRESSION, {"name": val, "intensity": 0.7, "blend_s": 0.4,
                                                             "source": "llm"})
                    elif kind == "gesture":
                        await self.send(MsgType.BODY_COMMAND, {"action": "PlayGesture", "name": val})
                await self.send(MsgType.LLM_TOKEN, {"text_so_far": (shown + " " + seg.buf).strip()})
            for kind, val in seg.flush():
                if kind == "sentence":
                    spoken.append(val)
                    await tts_q.put(val)
                elif kind == "expression":
                    await self.send(MsgType.EXPRESSION, {"name": val, "intensity": 0.7, "blend_s": 0.4, "source": "llm"})
                elif kind == "gesture":
                    await self.send(MsgType.BODY_COMMAND, {"action": "PlayGesture", "name": val})
            reply = " ".join(spoken)
            sw.mark("llm_done")
            await self.send(MsgType.LLM_DONE, {"text": reply, "llm_ms": round(sw.marks["llm_done"] - sw.marks["llm_start"]),
                                               "provider": "script" if script is not None else self.svc.llm.name,
                                               "model": None if script is not None else self.svc.llm.model})
            await tts_q.put(None)
            await tts_task
            if reply:
                self.mem.add("assistant", reply)
            METRICS.incr("turns_completed")
        except asyncio.CancelledError:
            # keep what was actually said so the context stays truthful
            if spoken:
                self.mem.add("assistant", " ".join(spoken) + " [interrupted by user]")
            tts_task.cancel()
            raise
        except Exception as e:
            log.exception("response failed")
            tts_task.cancel()
            await self.send(MsgType.ERROR, {"code": "llm_failed", "message": str(e)})
        finally:
            if self.response_task is asyncio.current_task():
                self.response_task = None
                if not (self.active_streams - self.playback_done_streams):
                    await self.set_state("listening" if self.cfg["mic_enabled"] else "idle")

    async def _tts_worker(self, q: asyncio.Queue, sw: Stopwatch, cancel: asyncio.Event) -> None:
        first = True
        while True:
            sent = await q.get()
            if sent is None or cancel.is_set():
                return
            prov = self.svc.tts
            t0 = time.perf_counter()
            try:
                chunks = await self.svc.run_tts(lambda: list(prov.synthesize(sent, gender=self.cfg["voice_gender"])))
            except Exception as e:
                await self.send(MsgType.ERROR, {"code": "tts_failed", "message": str(e), "text": sent})
                continue
            METRICS.observe("tts_synth_ms", (time.perf_counter() - t0) * 1000)
            if cancel.is_set():
                return
            for ch in chunks:
                self.stream_id = (self.stream_id + 1) & 0xFFFF
                sid = self.stream_id
                self.active_streams.add(sid)
                visemes, curves = lipsync(ch.audio, ch.sample_rate, ch.phonemes, segments=ch.segments)
                dur = ch.audio.size / ch.sample_rate
                await self.send(MsgType.TTS_START, {"stream_id": sid, "sample_rate": ch.sample_rate, "text": ch.text,
                                                    "provider": prov.name,
                                                    "duration_s": round(dur, 3)})
                await self.send(MsgType.VISEMES, {"stream_id": sid, "visemes": visemes,
                                                  "source": "phonemes" if ch.phonemes else "audio"})
                await self.send(MsgType.FACE_CURVES, {"stream_id": sid, **curves})
                pcm = (np.clip(ch.audio, -1, 1) * 32767).astype("<i2").tobytes()
                step = AUDIO_CHUNK_SAMPLES * 2
                for i in range(0, len(pcm), step):
                    await self.send_audio(pcm[i:i + step], sid, last=i + step >= len(pcm))
                    if first:
                        first = False
                        e2e = sw.mark("first_audio")
                        METRICS.observe("tts_first_audio_ms", e2e - sw.marks.get("llm_first_token", 0))
                        METRICS.observe("e2e_first_audio_ms", e2e)
                        await self.set_state("speaking")
                        await self.send(MsgType.METRICS, {"turn": {k: round(v) for k, v in sw.marks.items()}})
                await self.send(MsgType.TTS_END, {"stream_id": sid})
