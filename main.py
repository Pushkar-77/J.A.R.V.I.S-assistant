import logging
from pathlib import Path

from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from pydantic import BaseModel
from starlette.concurrency import iterate_in_threadpool

from brain import get_response, reset_history, stream_response

app = FastAPI(title="JARVIS")

STATIC_DIR = Path(__file__).parent / "static"


class ChatRequest(BaseModel):
    message: str


class ChatResponse(BaseModel):
    response: str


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