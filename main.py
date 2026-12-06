import logging
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel

from brain import get_response, reset_history

app = FastAPI(title="JARVIS")


class ChatRequest(BaseModel):
    message: str


class ChatResponse(BaseModel):
    response: str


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