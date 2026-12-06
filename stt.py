import io
from pathlib import Path

from faster_whisper import WhisperModel

_model = None


def _get_model() -> WhisperModel:
    """Load Whisper on first use, so the server starts fast."""
    global _model
    if _model is None:
        _model = WhisperModel("small.en", device="cpu", compute_type="int8")
    return _model


VOCAB_FILE = Path(__file__).parent / "vocab.txt"


def _prompt() -> str:
    """Hint text that biases Whisper toward names you use. Read on every call,
    so edits to vocab.txt apply immediately."""
    text = "A conversation with Jarvis, an AI assistant."
    try:
        lines = VOCAB_FILE.read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        lines = []
    words = [line.strip() for line in lines if line.strip()]
    if words:
        text += " Names and terms that may come up: " + ", ".join(words) + "."
    return text


def transcribe_audio(data: bytes) -> str:
    """Turn recorded audio bytes into text."""
    segments, _ = _get_model().transcribe(
        io.BytesIO(data),
        language="en",
        beam_size=5,
        vad_filter=True,
        initial_prompt=_prompt(),
    )
    return " ".join(segment.text.strip() for segment in segments).strip()
