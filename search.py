import logging
import os
import re
from tavily import TavilyClient

log = logging.getLogger("uvicorn.error")

EXPLICIT_SEARCH = re.compile(
    r"^(?:please\s+)?(?:search(?:\s+the\s+web)?\s+for|look\s+up|google)\s+(.+)$",
    re.I,
)

LIVE_KEYWORDS = (
    "latest", "today", "news", "weather", "price", "score",
    "current", "right now", "who won", "release date",
)

_client: TavilyClient | None = None


def _get_client() -> TavilyClient | None:
    global _client
    if _client is None:
        api_key = os.getenv("TAVILY_API_KEY")
        if not api_key:
            return None
        _client = TavilyClient(api_key=api_key)
    return _client


def extract_explicit_query(query: str) -> str | None:
    """Return the search term if the user explicitly asked to search."""
    match = EXPLICIT_SEARCH.match(query.strip().rstrip("?.!"))
    return match.group(1).strip() if match else None


def needs_search(query: str) -> bool:
    """True if the query explicitly asks to search or needs current info."""
    if extract_explicit_query(query):
        return True
    lowered = query.lower()
    return any(keyword in lowered for keyword in LIVE_KEYWORDS)


def web_search(query: str, max_results: int = 3) -> str:
    """Fetch clean web snippets from Tavily for the LLM."""
    client = _get_client()
    if client is None:
        logging.warning("TAVILY_API_KEY is not set; skipping web search.")
        return ""

    search_term = extract_explicit_query(query) or query
    try:
        log.info("-> Tavily search: %s", search_term)
        response = client.search(search_term, max_results=max_results)
        results = response.get("results", [])
    except Exception as exc:
        logging.warning("Tavily search failed: %s", exc)
        return ""

    if not results:
        return ""

    lines = []
    for item in results:
        title = item.get("title", "")
        content = item.get("content", "")
        url = item.get("url", "")
        lines.append(f"- {title}: {content} ({url})")
    return "\n".join(lines)