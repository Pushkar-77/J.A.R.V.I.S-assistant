import logging
import threading
from collections import deque

import reminders

APP_NAME = "J.A.R.V.I.S."
DASHBOARD_URL = "http://127.0.0.1:8000"

_pending_alerts: deque[str] = deque(maxlen=50)
_alerts_lock = threading.Lock()
_watcher_lock = threading.Lock()
_stop_event = threading.Event()
_watcher_thread: threading.Thread | None = None
_toaster = None


def _get_toaster():
    global _toaster
    if _toaster is None:
        from windows_toasts import WindowsToaster

        _toaster = WindowsToaster(APP_NAME)
    return _toaster


def notify(title: str, message: str) -> None:
    """Display a native Windows toast notification (fails softly if unavailable)."""
    try:
        from windows_toasts import AudioSource, Toast, ToastAudio
        from windows_toasts.wrappers import ToastDuration

        toast = Toast(
            text_fields=[title, message],
            audio=ToastAudio(AudioSource.Default),
            duration=ToastDuration.Long,
            launch_action=DASHBOARD_URL,
        )
        _get_toaster().show_toast(toast)
    except Exception as exc:
        logging.warning("Desktop notification failed: %s", exc)


def _check_once() -> None:
    due = reminders.pop_due()
    if not due:
        return
    with _alerts_lock:
        _pending_alerts.extend(due)
    for message in due:
        title = "J.A.R.V.I.S. Timer" if message.startswith("Your timer") else "J.A.R.V.I.S. Reminder"
        notify(title, message)


def _watch_loop(interval: float) -> None:
    while not _stop_event.is_set():
        try:
            _check_once()
        except Exception as exc:
            logging.warning("Reminder watcher error: %s", exc)
        _stop_event.wait(interval)


def start_watcher(interval: float = 1.0) -> None:
    """Start the background reminder watcher once."""
    global _watcher_thread
    with _watcher_lock:
        if _watcher_thread is not None and _watcher_thread.is_alive():
            return
        _stop_event.clear()
        _watcher_thread = threading.Thread(
            target=_watch_loop,
            args=(interval,),
            name="jarvis-reminder-watcher",
            daemon=True,
        )
        _watcher_thread.start()


def stop_watcher() -> None:
    """Stop the background reminder watcher cleanly on shutdown/reload."""
    global _watcher_thread
    with _watcher_lock:
        _stop_event.set()
        thread = _watcher_thread
        _watcher_thread = None
    if thread is not None and thread.is_alive():
        thread.join(timeout=2.0)


def drain_alerts() -> list[str]:
    """Return and clear alerts caught by the watcher for the chat UI."""
    with _alerts_lock:
        items = list(_pending_alerts)
        _pending_alerts.clear()
        return items