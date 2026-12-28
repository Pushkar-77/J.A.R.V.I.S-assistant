import logging
import os
import re
from pathlib import Path

import ollama
from dotenv import load_dotenv
from google import genai
from google.genai import types
from groq import Groq

import memory
import reminders
import search
from tools import live_context, try_tool

load_dotenv(Path(__file__).parent / ".env")
log = logging.getLogger("uvicorn.error")

LOCAL_MODEL = os.getenv("LOCAL_MODEL") or "qwen2.5:3b"
GEMINI_MODEL = os.getenv("GEMINI_MODEL") or "gemini-3.5-flash-lite"
GROQ_MODEL = os.getenv("GROQ_MODEL") or "openai/gpt-oss-120b"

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
    "or memory. Never invent readings that are not listed there. "
    "If you do not know something, say so plainly instead of guessing, "
    "and never invent facts about real people."
)

LOCAL_NOTE = (
    "\n\nYou are running on a small offline model. For facts about people, "
    "dates, history or numbers, answer only if you are certain. Otherwise say "
    "briefly that you cannot verify it offline, sir."
)

MAX_HISTORY = 20  # messages kept (10 user + 10 assistant)
_history = memory.history  # loaded from disk, saved after every exchange

_offline = False  # when True, cloud models are never called (not saved across restarts)


def set_offline(value: bool) -> None:
    global _offline
    _offline = value


def is_offline() -> bool:
    return _offline


_gemini_client = None
_groq_client = None


def _get_gemini_client():
    """Create and cache the Gemini client only when needed."""
    global _gemini_client
    if _gemini_client is None:
        api_key = os.getenv("GEMINI_API_KEY")
        if not api_key:
            raise ValueError("GEMINI_API_KEY is not set in .env")
        _gemini_client = genai.Client(api_key=api_key)
    return _gemini_client


def _get_groq_client():
    """Create and cache the Groq client only when needed."""
    global _groq_client
    if _groq_client is None:
        api_key = os.getenv("GROQ_API_KEY")
        if not api_key:
            raise ValueError("GROQ_API_KEY is not set in .env")
        _groq_client = Groq(api_key=api_key)
    return _groq_client


def _groq_extra_body() -> dict | None:
    """Keep reasoning fast and out of the visible text on supported models."""
    if GROQ_MODEL.startswith("openai/gpt-oss"):
        return {"reasoning_effort": "low", "include_reasoning": False}
    return None


QUESTION_STARTS = (
    "who", "what", "when", "where", "which", "why", "how",
    "tell me about", "do you know", "can you tell", "is there", "are there",
)


def _is_simple(query: str) -> bool:
    """True for small talk the local model can handle. Knowledge questions
    and web searches need a bigger model, so they never count as simple."""
    if search.needs_search(query):
        return False
    words = query.strip().split()
    if not words or len(words) > MAX_LOCAL_WORDS:
        return False
    lowered = query.lower().strip()
    if any(keyword in lowered for keyword in COMPLEX_KEYWORDS):
        return False
    return not lowered.startswith(QUESTION_STARTS)


def _tiers(query: str) -> tuple:
    """Order to try the models. Offline mode allows only the local one."""
    if _offline:
        return ("local",)
    return ("local", "gemini", "groq") if _is_simple(query) else ("gemini", "groq", "local")


def _system_prompt() -> str:
    prompt = SYSTEM_PROMPT + "\n\nLive status:\n" + live_context()
    if memory.facts:
        prompt += (
            "\n\nThe user asked you to remember these, in their own words "
            "(so 'my' means the user):\n"
            + "\n".join(f"- {fact}" for fact in memory.facts)
        )
    return prompt


def _enrich_query(query: str) -> str:
    """Attach live Tavily results once when online and relevant."""
    if _offline or not search.needs_search(query):
        return query
    results = search.web_search(query)
    if not results:
        return query
    return (
        f"{query}\n\n"
        "Use these live web search results retrieved for this turn to answer "
        "accurately and concisely in the user's language (do not claim you lack "
        "real-time access). Mention the source briefly if helpful:\n"
        f"{results}"
    )


def _chat_messages(query: str, system_content: str) -> list[dict]:
    """OpenAI-style message list shared by Ollama and Groq."""
    return (
        [{"role": "system", "content": system_content}]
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


def _gemini_config() -> types.GenerateContentConfig:
    return types.GenerateContentConfig(system_instruction=_system_prompt())


def _ask_local(query: str) -> str:
    response = ollama.chat(
        model=LOCAL_MODEL,
        messages=_chat_messages(query, _system_prompt() + LOCAL_NOTE),
        options={"temperature": 0.2},
    )
    content = response.message.content
    if not content:
        raise ValueError("Empty response from local model")
    return content.strip()


def _ask_gemini(query: str) -> str:
    client = _get_gemini_client()
    response = client.models.generate_content(
        model=GEMINI_MODEL,
        contents=_gemini_contents(query),
        config=_gemini_config(),
    )
    if not response.text:
        raise ValueError("Empty response from Gemini")
    return response.text.strip()


def _ask_groq(query: str) -> str:
    client = _get_groq_client()
    response = client.chat.completions.create(
        model=GROQ_MODEL,
        messages=_chat_messages(query, _system_prompt()),
        temperature=0.4,
        max_completion_tokens=2048,
        extra_body=_groq_extra_body(),
    )
    content = response.choices[0].message.content if response.choices else None
    if not content:
        raise ValueError("Empty response from Groq")
    return content.strip()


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


def _mode_command(query: str) -> str | None:
    """Voice commands: 'go offline' / 'go online'."""
    text = query.lower().strip().rstrip("?.!")
    if re.match(r"^(?:please\s+)?(?:go|switch|enter)\s+(?:to\s+)?offline(?:\s+mode)?$", text):
        set_offline(True)
        return "Offline mode, sir. Nothing leaves this machine."
    if re.match(r"^(?:please\s+)?(?:go|switch|come|get)\s+(?:back\s+)?(?:to\s+)?online(?:\s+mode)?$", text):
        set_offline(False)
        return "Back online, sir."
    return None


def _command(query: str) -> str | None:
    """Everything Python can answer without a model."""
    if _offline and search.extract_explicit_query(query):
        return "I cannot search the web while in offline mode, sir."
    return (
        _mode_command(query)
        or reminders.command(query)
        or memory.command(query)
        or try_tool(query)
    )


def get_response(query: str) -> str:
    """Try each tier in order; later tiers act as fallbacks."""
    tool_reply = _command(query)
    if tool_reply is not None:
        _remember(query, tool_reply)
        return tool_reply

    prompt_query = _enrich_query(query)
    ask_map = {
        "local": _ask_local,
        "gemini": _ask_gemini,
        "groq": _ask_groq,
    }

    last_error = None
    for tier in _tiers(query):
        try:
            reply = ask_map[tier](prompt_query)
        except Exception as exc:
            logging.warning("%s tier failed: %s", tier, exc)
            last_error = exc
            continue
        _remember(query, reply)
        return reply
    raise last_error or RuntimeError("All model tiers failed")


def _stream_local(query: str):
    log.info("-> local model")
    for part in ollama.chat(
        model=LOCAL_MODEL,
        messages=_chat_messages(query, _system_prompt() + LOCAL_NOTE),
        stream=True,
        options={"temperature": 0.2},
    ):
        text = part.message.content
        if text:
            yield text


def _stream_gemini(query: str):
    log.info("-> gemini")
    client = _get_gemini_client()
    for chunk in client.models.generate_content_stream(
        model=GEMINI_MODEL,
        contents=_gemini_contents(query),
        config=_gemini_config(),
    ):
        if chunk.text:
            yield chunk.text


def _stream_groq(query: str):
    log.info("-> groq")
    client = _get_groq_client()
    stream = client.chat.completions.create(
        model=GROQ_MODEL,
        messages=_chat_messages(query, _system_prompt()),
        temperature=0.4,
        max_completion_tokens=2048,
        stream=True,
        extra_body=_groq_extra_body(),
    )
    for chunk in stream:
        if not chunk.choices:
            continue
        text = chunk.choices[0].delta.content
        if text:
            yield text


def stream_response(query: str):
    """Yield the reply piece by piece, then save the full exchange to memory."""
    tool_reply = _command(query)
    if tool_reply is not None:
        yield tool_reply
        _remember(query, tool_reply)
        return

    prompt_query = _enrich_query(query)
    stream_map = {
        "local": _stream_local,
        "gemini": _stream_gemini,
        "groq": _stream_groq,
    }

    parts: list[str] = []
    for tier in _tiers(query):
        try:
            for piece in stream_map[tier](prompt_query):
                parts.append(piece)
                yield piece
        except Exception as exc:
            if parts:  # text already sent, so switching would garble it
                raise
            logging.warning("%s tier failed: %s", tier, exc)
            continue
        if parts:
            break  # got an answer, no fallback needed

    if not parts:
        apology = "My apologies, sir. I could not come up with an answer just now."
        parts.append(apology)
        yield apology
    _remember(query, "".join(parts))