import asyncio
import json
import logging
import os
import secrets
import threading
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel
from starlette.concurrency import iterate_in_threadpool, run_in_threadpool

import notifier
import stt
from brain import get_response, is_offline, reset_history, set_offline, stream_response
from stt import transcribe_audio
from tools import check_alerts, greeting


@asynccontextmanager
async def lifespan(app: FastAPI):
    notifier.start_watcher()
    # load the speech model in the background so the first command isn't slow
    threading.Thread(target=stt._get_model, daemon=True).start()
    try:
        yield
    finally:
        notifier.stop_watcher()


app = FastAPI(title="JARVIS", lifespan=lifespan)

STATIC_DIR = Path(__file__).parent / "static"

OPEN_PATHS = {"/", "/health", "/favicon.ico"}


def _expected_token() -> str | None:
    return os.getenv("JARVIS_TOKEN") or None


def _token_ok(supplied: str | None) -> bool:
    expected = _expected_token()
    if not expected or not supplied:
        return False
    return secrets.compare_digest(supplied.encode(), expected.encode())


@app.middleware("http")
async def require_token(request: Request, call_next):
    """Default-deny: every HTTP route needs the token except OPEN_PATHS."""
    if request.url.path in OPEN_PATHS:
        return await call_next(request)
    if _expected_token() is None:
        return JSONResponse(
            {"detail": "JARVIS_TOKEN is not set on the server"}, status_code=503
        )
    header = request.headers.get("authorization", "")
    supplied = header[7:] if header.lower().startswith("bearer ") else None
    if not _token_ok(supplied):
        return JSONResponse({"detail": "Invalid or missing token"}, status_code=401)
    return await call_next(request)


class ChatRequest(BaseModel):
    message: str


class ChatResponse(BaseModel):
    response: str


class ModeRequest(BaseModel):
    offline: bool


@app.get("/")
def index():
    """Serve the JARVIS web interface."""
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/health")
def health():
    """Return a simple liveness response."""
    return {"status": "ok"}


@app.post("/chat", response_model=ChatResponse)
def chat(request: ChatRequest):
    """Route a user message through JARVIS and return the model reply."""
    if not request.message.strip():
        raise HTTPException(status_code=400, detail="Message cannot be empty")
    try:
        reply = get_response(request.message)
    except ValueError as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    except Exception:
        logging.exception("Model request failed")
        raise HTTPException(status_code=502, detail="Model request failed")
    return ChatResponse(response=reply)


@app.post("/reset")
def reset():
    """Clear the conversation memory."""
    reset_history()
    return {"status": "memory cleared"}


@app.websocket("/ws/chat")
async def ws_chat(websocket: WebSocket):
    """Stream replies token by token over one persistent connection.
    The first message must be {"auth": "<token>"}."""
    await websocket.accept()
    try:
        first = await asyncio.wait_for(websocket.receive_text(), timeout=5)
        supplied = json.loads(first).get("auth")
    except (asyncio.TimeoutError, ValueError, AttributeError, WebSocketDisconnect):
        await websocket.close(code=4401)
        return
    if not _token_ok(supplied):
        await websocket.close(code=4401)
        return
    try:
        while True:
            message = (await websocket.receive_text()).strip()
            if not message:
                continue
            try:
                async for piece in iterate_in_threadpool(stream_response(message)):
                    await websocket.send_json({"type": "token", "text": piece})
                await websocket.send_json({"type": "done"})
            except Exception:
                logging.exception("Streaming failed")
                await websocket.send_json(
                    {"type": "error", "detail": "Model request failed"}
                )
    except WebSocketDisconnect:
        pass


@app.post("/transcribe")
async def transcribe(request: Request):
    """Convert recorded speech to text with the local Whisper model."""
    audio = await request.body()
    if not audio:
        raise HTTPException(status_code=400, detail="No audio received")
    try:
        text = await run_in_threadpool(transcribe_audio, audio)
    except Exception:
        logging.exception("Transcription failed")
        raise HTTPException(status_code=500, detail="Transcription failed")
    return {"text": text}


@app.get("/greeting")
def get_greeting():
    return {"text": greeting()}


@app.get("/alerts")
def get_alerts():
    return {"alerts": check_alerts() + notifier.drain_alerts()}


@app.get("/mode")
def get_mode():
    return {"offline": is_offline()}


@app.post("/mode")
def set_mode(request: ModeRequest):
    set_offline(request.offline)
    return {"offline": is_offline()}