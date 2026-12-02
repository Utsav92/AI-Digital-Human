"""Minimal Pixel Streaming 2 signalling relay (WebRTC offer/answer/ICE forwarding).

Unreal's PixelStreaming2 plugin connects as the *streamer* to ``/ps/streamer``; browsers connect
as *players* to ``/ps/player``. The server never touches media: it only relays the JSON
signalling messages so the browser and Unreal can open a direct WebRTC peer connection
(video + the avatar's speech audio, which therefore stays in sync with the lip-sync).

Message flow implemented here (mirrors Epic's reference "Wilbur" server, protocol 1.x):
  streamer connects  -> server: config, identify       streamer: endpointId -> server: endpointIdConfirm
  player connects    -> server: config                 player: listStreamers -> server: streamerList
  player: subscribe  -> streamer: playerConnected{playerId, dataChannel, sfu:false}
  streamer: offer/iceCandidate{playerId} -> that player      player: answer/iceCandidate -> streamer (+playerId)
  ping -> pong (both sides); player disconnect -> streamer: playerDisconnected
"""
from __future__ import annotations

import asyncio
import itertools
import json
import logging

from fastapi import WebSocket

log = logging.getLogger("adh.ps")

PROTOCOL_VERSION = "1.0.0"
_CONFIG = {"type": "config", "peerConnectionOptions": {}, "protocolVersion": PROTOCOL_VERSION}
_FROM_PLAYER = {"offer", "answer", "iceCandidate", "dataChannelRequest", "peerDataChannelsReady", "layerPreference"}
_FROM_STREAMER = {"offer", "answer", "iceCandidate"}


class _Peer:
    def __init__(self, ws: WebSocket, pid: str) -> None:
        self.ws = ws
        self.id = pid
        self.lock = asyncio.Lock()

    async def send(self, msg: dict) -> None:
        async with self.lock:
            await self.ws.send_text(json.dumps(msg))


class SignallingHub:
    def __init__(self) -> None:
        self.streamers: dict[str, _Peer] = {}
        self.players: dict[str, _Peer] = {}
        self.subscriptions: dict[str, str] = {}  # player id -> streamer id
        self._ids = itertools.count(1)

    # ------------------------------------------------------------------ streamer side
    async def run_streamer(self, ws: WebSocket) -> None:
        temp_id = f"streamer{next(self._ids)}"
        peer = _Peer(ws, temp_id)
        self.streamers[temp_id] = peer
        log.info("streamer connected (%s)", temp_id)
        try:
            await peer.send(_CONFIG)
            await peer.send({"type": "identify"})
            while True:
                m = json.loads(await ws.receive_text())
                t = m.get("type")
                if t == "endpointId":
                    want = str(m.get("id") or peer.id)
                    if want != peer.id and want not in self.streamers:
                        self.streamers.pop(peer.id, None)
                        for p, s in self.subscriptions.items():
                            if s == peer.id:
                                self.subscriptions[p] = want
                        peer.id = want
                        self.streamers[want] = peer
                    await peer.send({"type": "endpointIdConfirm", "committedId": peer.id})
                    log.info("streamer identified as %s", peer.id)
                elif t == "ping":
                    await peer.send({"type": "pong", "time": m.get("time")})
                elif t in _FROM_STREAMER:
                    pid = str(m.pop("playerId", ""))
                    player = self.players.get(pid)
                    if player and self.subscriptions.get(pid) == peer.id:
                        await player.send(m)
                elif t == "disconnectPlayer":
                    player = self.players.get(str(m.get("playerId", "")))
                    if player:
                        await player.ws.close(code=1011, reason=str(m.get("reason", ""))[:120])
                # other messages (stats, layer info) are ignored
        finally:
            self.streamers.pop(peer.id, None)
            log.info("streamer %s disconnected", peer.id)
            for pid, sid in list(self.subscriptions.items()):
                if sid == peer.id:
                    self.subscriptions.pop(pid, None)
                    player = self.players.get(pid)
                    if player:
                        try:
                            await player.ws.close(code=4100, reason="streamer disconnected")
                        except Exception:
                            pass

    # ------------------------------------------------------------------ player side
    async def run_player(self, ws: WebSocket) -> None:
        pid = str(next(self._ids))
        peer = _Peer(ws, pid)
        self.players[pid] = peer
        try:
            await peer.send(_CONFIG)
            while True:
                m = json.loads(await ws.receive_text())
                t = m.get("type")
                if t == "listStreamers":
                    await peer.send({"type": "streamerList", "ids": list(self.streamers)})
                elif t == "subscribe":
                    await self._subscribe(peer, str(m.get("streamerId") or ""))
                elif t == "unsubscribe":
                    await self._unsubscribe(peer)
                elif t == "ping":
                    await peer.send({"type": "pong", "time": m.get("time")})
                elif t in _FROM_PLAYER:
                    if pid not in self.subscriptions:
                        await self._subscribe(peer, next(iter(self.streamers), ""))
                    streamer = self.streamers.get(self.subscriptions.get(pid, ""))
                    if streamer:
                        m["playerId"] = pid
                        await streamer.send(m)
        finally:
            await self._unsubscribe(peer)
            self.players.pop(pid, None)

    async def _subscribe(self, peer: _Peer, streamer_id: str) -> None:
        streamer = self.streamers.get(streamer_id) or (next(iter(self.streamers.values()), None) if not streamer_id else None)
        if streamer is None:
            await peer.send({"type": "subscribeFailed", "message": f"Streamer {streamer_id or '(any)'} does not exist."})
            return
        await self._unsubscribe(peer)
        self.subscriptions[peer.id] = streamer.id
        log.info("player %s subscribed to %s", peer.id, streamer.id)
        await streamer.send({"type": "playerConnected", "playerId": peer.id, "dataChannel": True, "sfu": False})

    async def _unsubscribe(self, peer: _Peer) -> None:
        sid = self.subscriptions.pop(peer.id, None)
        streamer = self.streamers.get(sid or "")
        if streamer:
            try:
                await streamer.send({"type": "playerDisconnected", "playerId": peer.id})
            except Exception:
                pass

    def describe(self) -> dict:
        return {"streamers": list(self.streamers), "players": len(self.players)}
