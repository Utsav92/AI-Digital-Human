"""Wire protocol shared by the backend, the web debug client and the Unreal plugin.

Text frames are JSON envelopes::

    {"type": "...", "session_id": "...", "seq": 12, "ts": 1733112000123, "data": {...}}

Binary frames carry audio (and later JPEG video frames) with a fixed 36-byte header,
little-endian::

    offset size field
    0      4    magic  b"ADH1"
    4      1    kind   (BinaryKind)
    5      1    flags  bit0 = last chunk of a stream
    6      2    stream id (u16)  e.g. TTS utterance index, so stale audio can be dropped
    8      4    seq    (u32)
    12     8    ts_ms  (u64) sender wall clock
    20     16   session uuid bytes
    36     ...  payload

Audio payloads are PCM int16 mono. Mic input is 16 kHz; TTS output sample rate is announced
in the preceding ``tts_start`` JSON message.
See docs/PROTOCOL.md for every message type.
"""
from __future__ import annotations

import enum
import json
import struct
import time
import uuid
from dataclasses import dataclass
from typing import Any

MAGIC = b"ADH1"
HEADER = struct.Struct("<4sBBHIQ16s")
HEADER_SIZE = HEADER.size  # 36


class BinaryKind(enum.IntEnum):
    MIC_AUDIO = 1  # client -> server, int16 16 kHz mono
    TTS_AUDIO = 2  # server -> client, int16, rate from tts_start
    VIDEO_JPEG = 3  # client -> server, one JPEG frame


class MsgType(str, enum.Enum):
    # client -> server
    SESSION_INIT = "session_init"
    CONFIG = "config"  # change language / persona / mode at runtime
    TEXT_INPUT = "text_input"  # typed message instead of speech
    SAY = "say"  # speak this exact line (scripted demo / announcement), bypassing the LLM
    PTT_START = "ptt_start"
    PTT_END = "ptt_end"
    INTERRUPT = "interrupt"  # explicit stop button
    PLAYBACK_STATUS = "playback_status"  # client reports audio playback position
    TOOL_RESULT = "tool_result"  # Unreal reports the outcome of an avatar command
    HEARTBEAT = "heartbeat"
    # server -> client
    SESSION_READY = "session_ready"
    STATE = "state"  # idle | listening | processing | thinking | speaking | interrupted
    VAD = "vad"
    TRANSCRIPT_PARTIAL = "transcript_partial"
    TRANSCRIPT_FINAL = "transcript_final"
    LLM_TOKEN = "llm_token"
    LLM_DONE = "llm_done"
    TTS_START = "tts_start"
    TTS_END = "tts_end"
    VISEMES = "visemes"
    FACE_CURVES = "face_curves"
    EXPRESSION = "expression"
    BODY_COMMAND = "body_command"
    OBJECTS = "objects"
    MEMORY = "memory"
    METRICS = "metrics"
    ERROR = "error"
    HEARTBEAT_ACK = "heartbeat_ack"


def now_ms() -> int:
    return int(time.time() * 1000)


@dataclass
class BinaryFrame:
    kind: BinaryKind
    flags: int
    stream_id: int
    seq: int
    ts_ms: int
    session_id: uuid.UUID
    payload: bytes

    @property
    def last(self) -> bool:
        return bool(self.flags & 1)


def pack_binary(kind: BinaryKind, session_id: uuid.UUID, seq: int, payload: bytes,
                stream_id: int = 0, last: bool = False, ts_ms: int | None = None) -> bytes:
    return HEADER.pack(MAGIC, int(kind), 1 if last else 0, stream_id & 0xFFFF, seq & 0xFFFFFFFF,
                       ts_ms if ts_ms is not None else now_ms(), session_id.bytes) + payload


def unpack_binary(buf: bytes) -> BinaryFrame:
    if len(buf) < HEADER_SIZE:
        raise ValueError(f"binary frame too short: {len(buf)} bytes")
    magic, kind, flags, stream_id, seq, ts, sid = HEADER.unpack_from(buf)
    if magic != MAGIC:
        raise ValueError("bad magic")
    return BinaryFrame(BinaryKind(kind), flags, stream_id, seq, ts, uuid.UUID(bytes=sid), buf[HEADER_SIZE:])


def envelope(msg_type: MsgType | str, session_id: uuid.UUID | str, seq: int, data: dict[str, Any] | None = None) -> str:
    return json.dumps({
        "type": msg_type.value if isinstance(msg_type, MsgType) else msg_type,
        "session_id": str(session_id),
        "seq": seq,
        "ts": now_ms(),
        "data": data or {},
    }, ensure_ascii=False, separators=(",", ":"))


def parse_envelope(text: str) -> dict[str, Any]:
    msg = json.loads(text)
    if not isinstance(msg, dict) or "type" not in msg:
        raise ValueError("message must be an object with a 'type'")
    msg.setdefault("data", {})
    if not isinstance(msg["data"], dict):
        raise ValueError("'data' must be an object")
    return msg
