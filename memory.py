import json
import re
from pathlib import Path

MEMORY_FILE = Path(__file__).parent / "memory.json"
MAX_FACTS = 50


def _load() -> dict:
    try:
        data = json.loads(MEMORY_FILE.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        data = {}
    return {"history": data.get("history", []), "facts": data.get("facts", [])}


_data = _load()
history: list = _data["history"]   # recent messages, changed in place
facts: list = _data["facts"]       # things you asked Jarvis to remember


def persist() -> None:
    """Write memory to disk. Writing to a temp file first means a crash
    can never leave a half-written memory.json."""
    tmp = MEMORY_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(_data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(MEMORY_FILE)


def command(query: str) -> str | None:
    """Handle remember / recall / forget commands. Return None if it isn't one."""
    text = query.strip()

    match = re.match(r"^(?:please\s+)?remember(?:\s+that)?\s+(.+)$", text, re.I)
    if match:
        if len(facts) >= MAX_FACTS:
            return "My memory is full, sir. Ask me to forget something first."
        facts.append(match.group(1).strip().rstrip(".!"))
        persist()
        return "Noted, sir."

    if re.match(r"^what do you (?:know|remember) about me\??$", text, re.I):
        if not facts:
            return "Nothing yet, sir."
        return "Here is what I know, sir: " + "; ".join(facts) + "."

    if re.match(r"^(?:please\s+)?forget (?:everything|all)\b|^clear (?:your )?memory", text, re.I):
        facts.clear()
        persist()
        return "Done, sir. I have forgotten everything you asked me to remember."

    return None
