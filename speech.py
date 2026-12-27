import io
import re
import subprocess
import threading
import wave
import winsound
from pathlib import Path

VOICE_PATH = Path(__file__).parent / "voices" / "en_US-ryan-high.onnx"

_voice = None
_voice_failed = False
_lock = threading.Lock()

_URL = re.compile(r"https?://\S+")
_MARKUP = re.compile(r"[*_`#>~|]")
_SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+")


def _clean(text: str) -> str:
    text = _URL.sub("", text)
    text = _MARKUP.sub("", text)
    return re.sub(r"\s+", " ", text).strip()


def _load_voice():
    global _voice, _voice_failed
    if _voice is not None or _voice_failed:
        return _voice
    try:
        from piper import PiperVoice

        _voice = PiperVoice.load(str(VOICE_PATH))
    except Exception as exc:
        print(f"[speech] Piper unavailable, using Windows voice: {exc}")
        _voice_failed = True
    return _voice


def _speak_piper(sentence: str) -> None:
    voice = _load_voice()
    if voice is None:
        raise RuntimeError("Piper not loaded")
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        if hasattr(voice, "synthesize_wav"):
            voice.synthesize_wav(sentence, wf)
        else:
            voice.synthesize(sentence, wf)
    winsound.PlaySound(buf.getvalue(), winsound.SND_MEMORY)  # blocks until done


def _speak_sapi(text: str) -> None:
    script = (
        "Add-Type -AssemblyName System.Speech; "
        "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
        "try { $s.SelectVoiceByHints('Male') } catch {}; "
        "$s.Speak([Console]::In.ReadToEnd())"
    )
    subprocess.run(
        ["powershell", "-NoProfile", "-Command", script],
        input=text,
        text=True,
        creationflags=subprocess.CREATE_NO_WINDOW,
        check=False,
    )


def speak(text: str) -> None:
    text = _clean(text)
    if not text:
        return
    with _lock:
        try:
            for sentence in _SENTENCE_SPLIT.split(text):
                if sentence.strip():
                    _speak_piper(sentence)
        except Exception as exc:
            print(f"[speech] Piper failed ({exc}); falling back to Windows voice")
            _speak_sapi(text)


if __name__ == "__main__":
    speak("Good evening, sir. All systems are online.")