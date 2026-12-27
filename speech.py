import re
import subprocess

_SCRIPT = (
    "[Console]::InputEncoding = [System.Text.Encoding]::UTF8; "
    "Add-Type -AssemblyName System.Speech; "
    "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
    "try { $s.SelectVoiceByHints([System.Speech.Synthesis.VoiceGender]::Male) } catch {}; "
    "$s.Rate = 1; "
    "$s.Speak([Console]::In.ReadToEnd())"
)


def _clean(text: str) -> str:
    """Remove things that sound wrong when read aloud."""
    text = re.sub(r"https?://\S+", "", text)       # links
    text = re.sub(r"[*_`#>]+", "", text)            # markdown symbols
    return re.sub(r"\s+", " ", text).strip()


def speak(text: str) -> None:
    """Speak text aloud with the built-in Windows voice (works offline).
    The text goes in through stdin, so quotes or symbols in a reply can
    never be run as part of a command."""
    text = _clean(text)
    if not text:
        return
    try:
        subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", _SCRIPT],
            input=text.encode("utf-8"),
            timeout=60,
            creationflags=0x08000000,   # no console window
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        print(f"[speech] failed: {exc}")