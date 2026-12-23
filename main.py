import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from pydantic import BaseModel
from starlette.concurrency import iterate_in_threadpool, run_in_threadpool

import notifier
from brain import get_response, is_offline, reset_history, set_offline, stream_response
from stt import transcribe_audio
from tools import check_alerts, greeting


@asynccontextmanager
async def lifespan(app: FastAPI):
    notifier.start_watcher()
    try:
        yield
    finally:
        notifier.stop_watcher()


app = FastAPI(title="JARVIS", lifespan=lifespan)

STATIC_DIR = Path(__file__).parent / "static"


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
    """Stream replies token by token over one persistent connection."""
    await websocket.accept()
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