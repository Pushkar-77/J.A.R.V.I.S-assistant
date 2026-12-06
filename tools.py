import datetime
import re
import subprocess
import webbrowser

import psutil

MAX_TOOL_WORDS = 8  # long messages are conversation, not commands

# Only these names can ever be launched. Never run text the user or model invents.
APPS = {
    "notepad": "notepad",
    "calculator": "calc",
    "chrome": "chrome",
    "file explorer": "explorer",
    "explorer": "explorer",
    "task manager": "taskmgr",
    "paint": "mspaint",
    "command prompt": "cmd",
}

SITES = {
    "youtube": "https://www.youtube.com",
    "github": "https://github.com",
    "gmail": "https://mail.google.com",
    "google": "https://www.google.com",
}


def _time() -> str:
    now = datetime.datetime.now().strftime("%I:%M %p").lstrip("0")
    return f"It is {now}, sir."


def _date() -> str:
    today = datetime.datetime.now().strftime("%A, %d %B %Y")
    return f"Today is {today}, sir."


def _battery() -> str:
    battery = psutil.sensors_battery()
    if battery is None:
        return "I can't read a battery on this machine, sir."
    state = "charging" if battery.power_plugged else "on battery"
    return f"Battery is at {round(battery.percent)} percent and {state}, sir."


def _system() -> str:
    cpu = psutil.cpu_percent(interval=0.5)
    ram = psutil.virtual_memory().percent
    return f"CPU is at {round(cpu)} percent and memory at {round(ram)} percent, sir."


def live_context() -> str:
    """Real readings from this machine, given to the model on every request."""
    now = datetime.datetime.now().strftime("%A, %d %B %Y, %I:%M %p")
    lines = [f"Current date and time: {now}"]
    battery = psutil.sensors_battery()
    if battery is not None:
        state = "charging" if battery.power_plugged else "on battery"
        lines.append(f"Laptop battery: {round(battery.percent)} percent ({state})")
    lines.append(f"Memory in use: {round(psutil.virtual_memory().percent)} percent")
    return "\n".join(lines)


def _open(name: str) -> str:
    name = re.sub(r"^(the|my)\s+", "", name.strip())
    name = re.sub(r"\s+(app|application|website|site)$", "", name)
    if name in APPS:
        subprocess.Popen(f'start "" {APPS[name]}', shell=True)  # value from whitelist
        return f"Opening {name}, sir."
    if name in SITES:
        webbrowser.open(SITES[name])
        return f"Opening {name}, sir."
    return f"I don't know how to open {name}, sir."


def try_tool(query: str) -> str | None:
    """Return a reply if the query is a known command, otherwise None."""
    text = query.lower().strip().rstrip("?.!")
    if len(text.split()) > MAX_TOOL_WORDS:
        return None

    # "open x", "please open x", "can you open x", "could you please launch x"
    match = re.match(
        r"^(?:(?:can|could|would) you\s+)?(?:please\s+)?(?:open|launch|start)\s+(.+)$",
        text,
    )
    if match:
        return _open(match.group(1))
    if re.search(r"\b(what time is it|what'?s the time|what is the time|current time)\b", text):
        return _time()
    if re.search(r"\b(today'?s date|what'?s the date|what is the date|what day is it|what'?s today)\b", text):
        return _date()
    if re.search(
        r"\b(my battery|battery (level|status|percent|percentage|left|life)|how much battery)\b|^battery$",
        text,
    ):
        return _battery()
    if re.search(
        r"\b(system status|(cpu|ram|memory) (usage|load|status)|my (cpu|ram))\b", text
    ):
        return _system()
    return None


_battery_warned = False


def greeting() -> str:
    """Time-of-day greeting with a status line."""
    hour = datetime.datetime.now().hour
    part = "morning" if hour < 12 else "afternoon" if hour < 18 else "evening"
    text = f"Good {part}, sir. All systems are online."
    battery = psutil.sensors_battery()
    if battery is not None:
        text += f" Battery is at {round(battery.percent)} percent."
    return text


def check_alerts() -> list[str]:
    """Return new alerts. Each low-battery episode warns only once."""
    global _battery_warned
    alerts = []
    battery = psutil.sensors_battery()
    if battery is not None:
        low = battery.percent <= 20 and not battery.power_plugged
        if low and not _battery_warned:
            alerts.append(
                f"Battery is down to {round(battery.percent)} percent, sir. "
                "I suggest plugging in."
            )
            _battery_warned = True
        elif not low:
            _battery_warned = False
    return alerts
