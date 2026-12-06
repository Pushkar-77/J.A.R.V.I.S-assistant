import io

from faster_whisper import WhisperModel

_model = None


def _get_model() -> WhisperModel:
    """Load Whisper on first use, so the server starts fast."""
    global _model
    if _model is None:
        _model = WhisperModel("base.en", device="cpu", compute_type="int8")
    return _model


def transcribe_audio(data: bytes) -> str:
    """Turn recorded audio bytes into text."""
    segments, _ = _get_model().transcribe(
        io.BytesIO(data), language="en", beam_size=1, vad_filter=True
    )
    return " ".join(segment.text.strip() for segment in segments).strip()
