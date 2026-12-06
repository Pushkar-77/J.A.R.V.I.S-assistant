import os

import ollama
from dotenv import load_dotenv
from google import genai

load_dotenv()

LOCAL_MODEL = os.getenv("LOCAL_MODEL") or "qwen2.5:3b"
GEMINI_MODEL = os.getenv("GEMINI_MODEL") or "gemini-2.5-flash"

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
    """Send the query to the local Ollama model."""
    response = ollama.chat(
        model=LOCAL_MODEL,
        messages=[{"role": "user", "content": query}],
    )
    content = response.message.content
    if not content:
        raise ValueError("Empty response from local model")
    return content.strip()


def _ask_gemini(query: str) -> str:
    """Send the query to the cloud Gemini model."""
    client = _get_gemini_client()
    response = client.models.generate_content(
        model=GEMINI_MODEL,
        contents=query,
    )
    if not response.text:
        raise ValueError("Empty response from Gemini")
    return response.text.strip()


def get_response(query: str) -> str:
    """Route simple queries to Ollama with Gemini fallback, and others to Gemini."""
    if _is_simple(query):
        try:
            return _ask_local(query)
        except Exception:
            return _ask_gemini(query)
    return _ask_gemini(query)
