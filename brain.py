import os

import ollama
from dotenv import load_dotenv
from google import genai
from google.genai import types

import memory
from tools import live_context, try_tool

load_dotenv()

LOCAL_MODEL = os.getenv("LOCAL_MODEL") or "qwen2.5:3b"
GEMINI_MODEL = os.getenv("GEMINI_MODEL") or "gemini-3.5-flash-lite"

MAX_LOCAL_WORDS = 12
COMPLEX_KEYWORDS = (
    "explain",
    "compare",
    "analyze",
    "design",
    "debug",
    "summarize",
    "write code",
)

SYSTEM_PROMPT = (
    "You are J.A.R.V.I.S., a personal AI assistant. "
    "Address the user as 'sir'. Be dry, witty, loyal and concise: "
    "one to three sentences unless asked for detail. "
    "Respond to what the user says like a person would, not like a search engine. "
    "Never claim to have done something you cannot do, such as opening apps "
    "or sending messages. If you cannot do it, say so briefly. "
    "Use the live status below for any question about the time, date, battery "
    "or memory. Never invent readings that are not listed there."
)


MAX_HISTORY = 10  # messages kept (5 user + 5 assistant)
_history = memory.history   # loaded from disk, saved after every exchange

_gemini_client = None


def _get_gemini_client():
    """Create and cache the Gemini client only when needed."""
    global _gemini_client
    if _gemini_client is None:
        api_key = os.getenv("GEMINI_API_KEY")
        if not api_key:
            raise ValueError("GEMINI_API_KEY is not set in .env")
        _gemini_client = genai.Client(api_key=api_key)
    return _gemini_client


def _is_simple(query: str) -> bool:
    """Return True for short, straightforward queries suited for the local model."""
    words = query.strip().split()
    if len(words) > MAX_LOCAL_WORDS:
        return False
    lowered = query.lower()
    return not any(keyword in lowered for keyword in COMPLEX_KEYWORDS)


def _ask_local(query: str) -> str:
    """Send the persona, recent history and the new query to Ollama."""
    messages = (
        [{"role": "system", "content": _system_prompt()}]
        + _history
        + [{"role": "user", "content": query}]
    )
    response = ollama.chat(model=LOCAL_MODEL, messages=messages)
    content = response.message.content
    if not content:
        raise ValueError("Empty response from local model")
    return content.strip()


def _ask_gemini(query: str) -> str:
    """Send the persona, recent history and the new query to Gemini."""
    client = _get_gemini_client()
    contents = [
        types.Content(
            role="model" if m["role"] == "assistant" else "user",
            parts=[types.Part(text=m["content"])],
        )
        for m in _history
    ]
    contents.append(types.Content(role="user", parts=[types.Part(text=query)]))
    response = client.models.generate_content(
        model=GEMINI_MODEL,
        contents=contents,
        config=types.GenerateContentConfig(system_instruction=_system_prompt()),
    )
    if not response.text:
        raise ValueError("Empty response from Gemini")
    return response.text.strip()


def _system_prompt() -> str:
    prompt = SYSTEM_PROMPT + "\n\nLive status:\n" + live_context()
    if memory.facts:
        prompt += (
            "\n\nThe user asked you to remember these, in their own words "
            "(so 'my' means the user):\n"
            + "\n".join(f"- {fact}" for fact in memory.facts)
        )
    return prompt


def _remember(query: str, reply: str) -> None:
    """Store the exchange, keep only the most recent messages, save to disk."""
    _history.append({"role": "user", "content": query})
    _history.append({"role": "assistant", "content": reply})
    del _history[:-MAX_HISTORY]
    memory.persist()


def reset_history() -> None:
    """Forget the conversation (remembered facts are kept)."""
    _history.clear()
    memory.persist()


def get_response(query: str) -> str:
    """Route simple queries to Ollama with Gemini fallback, and others to Gemini."""
    tool_reply = memory.command(query) or try_tool(query)
    if tool_reply is not None:
        _remember(query, tool_reply)
        return tool_reply
    if _is_simple(query):
        try:
            reply = _ask_local(query)
        except Exception:
            reply = _ask_gemini(query)
    else:
        reply = _ask_gemini(query)
    _remember(query, reply)
    return reply

def _local_messages(query: str) -> list[dict]:
    return (
        [{"role": "system", "content": _system_prompt()}]
        + _history
        + [{"role": "user", "content": query}]
    )


def _gemini_contents(query: str) -> list:
    contents = [
        types.Content(
            role="model" if m["role"] == "assistant" else "user",
            parts=[types.Part(text=m["content"])],
        )
        for m in _history
    ]
    contents.append(types.Content(role="user", parts=[types.Part(text=query)]))
    return contents


def _stream_local(query: str):
    """Yield text pieces from Ollama as they are generated."""
    for part in ollama.chat(
        model=LOCAL_MODEL, messages=_local_messages(query), stream=True
    ):
        text = part.message.content
        if text:
            yield text


def _stream_gemini(query: str):
    """Yield text pieces from Gemini as they are generated."""
    client = _get_gemini_client()
    for chunk in client.models.generate_content_stream(
        model=GEMINI_MODEL,
        contents=_gemini_contents(query),
        config=types.GenerateContentConfig(system_instruction=_system_prompt()),
    ):
        if chunk.text:
            yield chunk.text


def stream_response(query: str):
    """Yield the reply piece by piece, then save the full exchange to memory."""
    tool_reply = memory.command(query) or try_tool(query)
    if tool_reply is not None:
        yield tool_reply
        _remember(query, tool_reply)
        return
    parts: list[str] = []
    if _is_simple(query):
        try:
            for piece in _stream_local(query):
                parts.append(piece)
                yield piece
        except Exception:
            if parts:  # text already sent, so switching models would garble it
                raise
            for piece in _stream_gemini(query):
                parts.append(piece)
                yield piece
    else:
        for piece in _stream_gemini(query):
            parts.append(piece)
            yield piece
    _remember(query, "".join(parts))