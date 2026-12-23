import json
import os
import re
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path

_FILE = Path(__file__).parent / "reminders.json"
_lock = threading.Lock()

_POLITE_PREFIX = re.compile(
    r"^(?:please\s+|(?:can|could|would)\s+you\s+(?:please\s+)?)",
    re.I,
)

_UNIT_SECONDS = {
    "s": 1, "sec": 1, "secs": 1, "second": 1, "seconds": 1,
    "m": 60, "min": 60, "mins": 60, "minute": 60, "minutes": 60,
    "h": 3600, "hr": 3600, "hrs": 3600, "hour": 3600, "hours": 3600,
}

# Require full unit words for 'a'/'an'/'half an' so words like 'am' never match
_DURATION_PART = re.compile(
    r"\b(?:(?P<num>\d+)\s*(?P<unit>hours?|hrs?|h|minutes?|mins?|m|seconds?|secs?|s)"
    r"|(?P<word>half\s+an|an?)\s+(?P<wunit>hours?|hrs?|minutes?|mins?|seconds?|secs?))\b",
    re.I,
)

_CLOCK_TIME = re.compile(
    r"^(?:(?P<day_start>tomorrow|today)\s+)?(?:at\s+)?"
    r"(?P<hour>\d{1,2})(?::(?P<minute>\d{2}))?\s*(?P<ampm>a\.?m\.?|p\.?m\.?)?"
    r"(?:\s+(?P<day_end>tomorrow|today))?$",
    re.I,
)

_CLEAR_ALL_RE = re.compile(
    r"^(?:cancel|clear|delete|remove|stop)\s+"
    r"(?:(?:all\s+(?:of\s+)?(?:my\s+)?(?P<all_kind>reminders?(?:\s+and\s+timers?)?|timers?(?:\s+and\s+reminders?)?))"
    r"|(?:my\s+)?(?P<plural_kind>reminders\s+and\s+timers|timers\s+and\s+reminders|reminders|timers))$",
    re.I,
)

_CANCEL_ONE_RE = re.compile(
    r"^(?:cancel|delete|remove|stop)\s+(?:my\s+|the\s+)?(?P<kind>reminder|timer)"
    r"(?:\s+(?:number|#)?\s*(?P<num>\d+)|\s+(?:to|for|about)\s+(?P<hint>.+))?$",
    re.I,
)

_LIST_RE = re.compile(
    r"^(?:(?:list|show|check|what\s+are|do\s+i\s+have\s+any)\s+)?(?:all\s+)?(?:my\s+)?"
    r"(?:active\s+|pending\s+)?(?P<kind>reminders?(?:\s+and\s+timers?)?|timers?(?:\s+and\s+reminders?)?)$",
    re.I,
)

_TIMER_AFTER_FOR_RE = re.compile(r"^set\s+(?:a\s+|an\s+)?timer\s+for\s+(.+)$", re.I)
_TIMER_BEFORE_RE = re.compile(
    r"^set\s+(?:a\s+|an\s+)?(.+?)\s+timer(?:\s+(?:to|for|called|named)\s+(.+))?$",
    re.I,
)

_REMIND_TIME_FIRST = (
    (re.compile(r"^remind\s+me\s+in\s+(.+?)\s+(?:to|that|about)\s+(.+)$", re.I), "duration"),
    (re.compile(r"^set\s+(?:a\s+)?reminder\s+(?:in|for)\s+(.+?)\s+(?:to|that|about)\s+(.+)$", re.I), "duration"),
    (re.compile(r"^remind\s+me\s+((?:(?:tomorrow|today)\s+)?at\s+.+?)\s+(?:to|that|about)\s+(.+)$", re.I), "clock"),
    (re.compile(r"^set\s+(?:a\s+)?reminder\s+((?:(?:tomorrow|today)\s+)?at\s+.+?)\s+(?:to|that|about)\s+(.+)$", re.I), "clock"),
)

_REMIND_TASK_FIRST = (
    (re.compile(r"^remind\s+me\s+(?:to|about)\s+(.+?)\s+in\s+(.+)$", re.I), "duration"),
    (re.compile(r"^set\s+(?:a\s+)?reminder\s+(?:to|about)\s+(.+?)\s+in\s+(.+)$", re.I), "duration"),
    (re.compile(r"^remind\s+me\s+(?:to|about)\s+(.+?)\s+((?:(?:tomorrow|today)\s+)?at\s+.+)$", re.I), "clock"),
    (re.compile(r"^set\s+(?:a\s+)?reminder\s+(?:to|about)\s+(.+?)\s+((?:(?:tomorrow|today)\s+)?at\s+.+)$", re.I), "clock"),
)


def _load() -> list[dict]:
    if not _FILE.exists():
        return []
    try:
        data = json.loads(_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except (json.JSONDecodeError, OSError):
        return []


def _save(items: list[dict]) -> None:
    tmp = _FILE.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(items, indent=2), encoding="utf-8")
    os.replace(tmp, _FILE)


def _parse_duration(text: str) -> int | None:
    matches = list(_DURATION_PART.finditer(text))
    if not matches:
        return None
    leftover = _DURATION_PART.sub("", text)
    leftover = re.sub(r"\b(?:and|for)\b|,", "", leftover, flags=re.I).strip()
    if leftover:
        return None

    total = 0.0
    for match in matches:
        if match.group("num") is not None:
            value = float(match.group("num"))
            unit_key = match.group("unit").lower()
        else:
            word = re.sub(r"\s+", " ", match.group("word").lower())
            value = 0.5 if word == "half an" else 1.0
            unit_key = match.group("wunit").lower()
        total += value * _UNIT_SECONDS[unit_key]

    seconds = int(round(total))
    return seconds if seconds > 0 else None


def _parse_clock(text: str) -> float | None:
    match = _CLOCK_TIME.match(text.strip())
    if not match:
        return None

    hour = int(match.group("hour"))
    minute = int(match.group("minute") or 0)
    ampm = (match.group("ampm") or "").lower().replace(".", "")
    day_word = (match.group("day_start") or match.group("day_end") or "").lower()

    if minute > 59:
        return None
    if ampm:
        if not (1 <= hour <= 12):
            return None
        hour = (0 if hour == 12 else hour) if ampm == "am" else (12 if hour == 12 else hour + 12)
    elif hour > 23:
        return None

    now = datetime.now()
    target = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if day_word == "tomorrow":
        target += timedelta(days=1)
    elif day_word != "today" and target <= now:
        if not ampm and hour < 12 and (target + timedelta(hours=12)) > now:
            target += timedelta(hours=12)
        else:
            target += timedelta(days=1)
    return target.timestamp()


def _format_duration(seconds: float) -> str:
    secs = max(0, int(round(seconds)))
    hours, rem = divmod(secs, 3600)
    minutes, secs = divmod(rem, 60)
    parts = []
    if hours:
        parts.append(f"{hours} hour{'s' if hours != 1 else ''}")
    if minutes:
        parts.append(f"{minutes} minute{'s' if minutes != 1 else ''}")
    if secs or not parts:
        parts.append(f"{secs} second{'s' if secs != 1 else ''}")
    return " and ".join(parts) if len(parts) == 2 else ", ".join(parts)


def _format_due(ts: float) -> str:
    dt = datetime.fromtimestamp(ts)
    clock = dt.strftime("%I:%M %p").lstrip("0")
    today = datetime.now().date()
    if dt.date() == today:
        return clock
    if dt.date() == today + timedelta(days=1):
        return f"tomorrow at {clock}"
    return f"{dt.strftime('%d %b')} at {clock}"


def _kind_filter(phrase: str) -> str:
    low = phrase.lower()
    has_rem = "reminder" in low
    has_tim = "timer" in low
    if has_rem and has_tim:
        return "all"
    return "timer" if has_tim else "reminder"


def _add_item(text: str, due: float, kind: str) -> None:
    with _lock:
        items = _load()
        items.append({"text": text.strip(), "due": due, "kind": kind})
        items.sort(key=lambda item: item["due"])
        _save(items)


def _list_items(kind: str) -> str:
    now = time.time()
    with _lock:
        items = [i for i in _load() if i["due"] > now]
    if kind != "all":
        items = [i for i in items if i.get("kind", "reminder") == kind]
    items.sort(key=lambda item: item["due"])

    label = "reminders or timers" if kind == "all" else f"{kind}s"
    if not items:
        return f"You have no active {label}, sir."

    lines = []
    for idx, item in enumerate(items, start=1):
        remaining = _format_duration(item["due"] - now)
        if item.get("kind") == "timer":
            name = item.get("text", "Timer")
            title = "Timer" if name.lower() == "timer" else f"Timer ({name})"
            lines.append(f"{idx}. {title} — {remaining} left")
        else:
            lines.append(f"{idx}. {item.get('text', '')} — {_format_due(item['due'])} (in {remaining})")
    return "Here is what is queued, sir:\n" + "\n".join(lines)


def _clear_all(kind: str) -> str:
    with _lock:
        items = _load()
        if kind == "all":
            removed = len(items)
            remaining = []
        else:
            remaining = [i for i in items if i.get("kind", "reminder") != kind]
            removed = len(items) - len(remaining)
        _save(remaining)
    target = "reminders and timers" if kind == "all" else f"{kind}s"
    if removed == 0:
        return f"There were no active {target} to clear, sir."
    return f"Cleared {removed} {target}, sir."


def _cancel_one(kind: str, num: str | None, hint: str | None) -> str:
    with _lock:
        items = _load()
        matching = sorted(
            [i for i in items if i.get("kind", "reminder") == kind],
            key=lambda item: item["due"],
        )
        if not matching:
            return f"You have no active {kind}s to cancel, sir."

        target = None
        if num is not None:
            idx = int(num)
            if not (1 <= idx <= len(matching)):
                return f"I only have {len(matching)} active {kind}(s), sir."
            target = matching[idx - 1]
        elif hint:
            needle = hint.strip().lower()
            hits = [i for i in matching if needle in i.get("text", "").lower()]
            if not hits:
                return f"I could not find a {kind} matching '{hint.strip()}', sir."
            target = hits[0]
        elif len(matching) == 1:
            target = matching[0]
        else:
            return f"You have {len(matching)} active {kind}s, sir. Say which number to cancel."

        items.remove(target)
        _save(items)

    label = target.get("text", kind)
    if kind == "timer" and label.lower() == "timer":
        return "Timer cancelled, sir."
    return f"Cancelled your {kind} for {label}, sir."


def _parse_when(raw: str, mode: str) -> tuple[float | None, int | None]:
    if mode == "duration":
        seconds = _parse_duration(raw)
        return (time.time() + seconds, seconds) if seconds is not None else (None, None)
    ts = _parse_clock(raw)
    return (ts, None) if ts is not None else (None, None)


def command(query: str) -> str | None:
    """Handle timer and reminder commands without calling an LLM."""
    text = _POLITE_PREFIX.sub("", query.strip()).rstrip("?.!").strip()
    if not text:
        return None

    if match := _CLEAR_ALL_RE.match(text):
        phrase = match.group("all_kind") or match.group("plural_kind")
        return _clear_all(_kind_filter(phrase))

    if match := _CANCEL_ONE_RE.match(text):
        return _cancel_one(match.group("kind").lower(), match.group("num"), match.group("hint"))

    if match := _LIST_RE.match(text):
        return _list_items(_kind_filter(match.group("kind")))

    if match := _TIMER_AFTER_FOR_RE.match(text):
        raw = match.group(1).strip()
        parts = re.split(r"\s+(?:to|for|called|named)\s+", raw, maxsplit=1, flags=re.I)
        dur_str = parts[0]
        label = parts[1].strip() if len(parts) == 2 else "Timer"
        seconds = _parse_duration(dur_str)
        if seconds is not None:
            _add_item(label, time.time() + seconds, "timer")
            suffix = "" if label.lower() == "timer" else f" ({label})"
            return f"Timer set for {_format_duration(seconds)}{suffix}, sir."

    if match := _TIMER_BEFORE_RE.match(text):
        seconds = _parse_duration(match.group(1).strip())
        if seconds is not None:
            label = (match.group(2) or "Timer").strip()
            _add_item(label, time.time() + seconds, "timer")
            suffix = "" if label.lower() == "timer" else f" ({label})"
            return f"Timer set for {_format_duration(seconds)}{suffix}, sir."

    for pattern, mode in _REMIND_TIME_FIRST:
        if match := pattern.match(text):
            due, seconds = _parse_when(match.group(1), mode)
            if due is not None:
                task = match.group(2).strip()
                _add_item(task, due, "reminder")
                when = f"in {_format_duration(seconds)}" if seconds is not None else f"for {_format_due(due)}"
                return f"Reminder set {when} to {task}, sir."

    for pattern, mode in _REMIND_TASK_FIRST:
        if match := pattern.match(text):
            due, seconds = _parse_when(match.group(2), mode)
            if due is not None:
                task = match.group(1).strip()
                _add_item(task, due, "reminder")
                when = f"in {_format_duration(seconds)}" if seconds is not None else f"for {_format_due(due)}"
                return f"Reminder set {when} to {task}, sir."

    return None


def pop_due() -> list[str]:
    """Remove and return alert messages for any due timers or reminders."""
    now = time.time()
    with _lock:
        items = _load()
        due = [i for i in items if i["due"] <= now]
        if not due:
            return []
        remaining = [i for i in items if i["due"] > now]
        _save(remaining)

    due.sort(key=lambda item: item["due"])
    messages = []
    for item in due:
        if item.get("kind") == "timer":
            label = item.get("text", "Timer")
            if label.lower() == "timer":
                messages.append("Your timer is up, sir.")
            else:
                messages.append(f"Your timer for {label} is up, sir.")
        else:
            messages.append(f"Reminder, sir: {item.get('text', '')}.")
    return messages