"""Lets a browser "attach" to the Unreal avatar's conversation session.

The browser watches the Unreal render through Pixel Streaming. Its mic audio and typed text go
into the *Unreal* session through this bridge, so the vampire hears and answers the browser.
The browser also receives a copy of that session's JSON events (state, transcripts, subtitles).
TTS audio is not mirrored: Unreal plays it, and it reaches the browser inside the WebRTC stream,
already in sync with the face.
"""
from __future__ import annotations

import asyncio
import json
import logging

from fastapi import WebSocket

from backend.agents.personas import PERSONAS
from backend.websocket.protocol import MsgType, envelope, now_ms

log = logging.getLogger("adh.bridge")


class AvatarBridge:
    def __init__(self) -> None:
        self.avatar = None  # the live Unreal Session, if any
        self.viewers: set[asyncio.Queue] = set()

    # called by Session
    def register(self, session) -> None:
        self.avatar = session
        log.info("avatar session %s registered", session.sid)

    def unregister(self, session) -> None:
        if self.avatar is session:
            self.avatar = None

    def mirror(self, msg: str) -> None:
        for q in list(self.viewers):
            if q.full():
                continue  # slow viewer: drop rather than stall the avatar
            q.put_nowait(msg)

    # the /ws?attach=avatar endpoint
    async def run_viewer(self, ws: WebSocket) -> None:
        q: asyncio.Queue = asyncio.Queue(maxsize=256)
        self.viewers.add(q)

        async def pump():
            while True:
                await ws.send_text(await q.get())

        pump_task = asyncio.create_task(pump())
        try:
            while True:
                msg = await ws.receive()
                if msg["type"] == "websocket.disconnect":
                    break
                av = self.avatar
                if msg.get("bytes") is not None:
                    if av is not None and not av.closed:
                        await av._on_binary(msg["bytes"])
                    continue
                text = msg.get("text")
                if text is None:
                    continue
                try:
                    t = json.loads(text).get("type")
                except Exception:
                    continue
                if t in (MsgType.SESSION_INIT.value, MsgType.HEARTBEAT.value):
                    await ws.send_text(self._status(av, t))
                elif t == MsgType.PLAYBACK_STATUS.value:
                    continue  # Unreal reports its own playback
                elif av is not None and not av.closed:
                    await av._on_text(text)
                else:
                    await ws.send_text(json.dumps({"type": "error", "ts": now_ms(),
                                                   "data": {"code": "avatar_offline", "message": "The Unreal avatar is not running."}}))
        finally:
            self.viewers.discard(q)
            pump_task.cancel()

    def _status(self, av, t: str) -> str:
        import uuid
        sid = av.sid if av is not None else uuid.UUID(int=0)
        if t == MsgType.HEARTBEAT.value:
            return envelope(MsgType.HEARTBEAT_ACK, sid, 0, {"state": av.state if av else "offline", "avatar_online": av is not None})
        return envelope(MsgType.SESSION_READY, sid, 0, {
            "session_id": str(sid), "attached": True, "avatar_online": av is not None,
            "config": av.cfg if av else {}, "personas": list(PERSONAS),
            "providers": av.svc.describe() if av else None, "state": av.state if av else "offline",
            "disclosure": "You are talking to an AI-generated character.",
        })


BRIDGE = AvatarBridge()
