"""FastAPI entry point.

    .venv/bin/python -m backend.main            # serve on ADH_HOST:ADH_PORT (default 127.0.0.1:8765)

Endpoints:
  GET  /health        liveness + provider description
  GET  /metrics       measured latency percentiles (p50/p95/p99)
  GET  /              browser debug client (mic + subtitles + 2D mouth preview)
  WS   /ws            the conversation protocol (docs/PROTOCOL.md)
"""
from __future__ import annotations

import asyncio
import hmac
import logging
import os
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, WebSocket
from fastapi.responses import FileResponse, JSONResponse

from backend.config.settings import get_settings
from backend.monitoring.metrics import METRICS
from backend.websocket.session import Session, SessionStore

logging.basicConfig(level=os.environ.get("ADH_LOG_LEVEL", "INFO"), format="%(asctime)s %(name)s %(levelname)s %(message)s")
log = logging.getLogger("adh")
WEB = Path(__file__).parent / "web"


@asynccontextmanager
async def lifespan(app: FastAPI):
    from backend.services import Services
    s = get_settings()
    app.state.settings = s
    app.state.store = SessionStore()
    app.state.services = Services(s)
    if os.environ.get("ADH_SKIP_WARMUP") != "1":
        app.state.services.warmup()
    lag_task = asyncio.create_task(_loop_lag_probe())
    yield
    lag_task.cancel()


async def _loop_lag_probe(period: float = 0.02) -> None:
    """Records how late the event loop wakes up. Large values mean mic frames wait in line."""
    loop = asyncio.get_running_loop()
    while True:
        t = loop.time()
        await asyncio.sleep(period)
        METRICS.observe("event_loop_lag_ms", (loop.time() - t - period) * 1000)


app = FastAPI(title="AI Digital Human backend", lifespan=lifespan)


@app.get("/health")
async def health():
    return {"ok": True, "providers": app.state.services.describe()}


@app.get("/metrics")
async def metrics():
    return JSONResponse(METRICS.summary())


@app.get("/")
async def index():
    return FileResponse(WEB / "index.html")


def _authorized(ws: WebSocket) -> bool:
    s = app.state.settings
    host = ws.client.host if ws.client else ""
    if host in ("127.0.0.1", "::1", "localhost", "testclient"):
        return True
    token = ws.query_params.get("token") or ws.headers.get("authorization", "").removeprefix("Bearer ")
    return bool(s.auth_token) and hmac.compare_digest(token, s.auth_token)


@app.websocket("/ws")
async def ws_endpoint(ws: WebSocket):
    if not _authorized(ws):
        await ws.close(code=4401, reason="unauthorized")
        return
    await ws.accept()
    sess = Session(ws, app.state.services, app.state.settings, app.state.store)
    log.info("session %s connected from %s", sess.sid, ws.client)
    try:
        await sess.run()
    except Exception as e:  # connection drops surface here
        log.info("session %s ended: %s", sess.sid, e)


def main() -> None:
    import uvicorn
    s = get_settings()
    if s.host not in ("127.0.0.1", "localhost") and not s.auth_token:
        raise SystemExit("Refusing to listen on a non-loopback address without ADH_AUTH_TOKEN (use TLS via a reverse proxy).")
    uvicorn.run(app, host=s.host, port=s.port, ws_max_size=8 * 1024 * 1024, log_level="info")


if __name__ == "__main__":
    main()
