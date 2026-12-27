import io
import json
import os
import re
import time
import urllib.error
import urllib.request
import wave
import winsound
from collections import deque
from pathlib import Path

import numpy as np
import sounddevice as sd
from dotenv import load_dotenv
from openwakeword.model import Model

import notifier
import speech

SAMPLE_RATE = 16000
CHUNK_SIZE = 1280  # ~80 ms per frame at 16 kHz (openWakeWord input window)
WAKE_MODEL = "hey_jarvis"
THRESHOLD = 0.40  # lower toward 0.30 if missed; raise toward 0.55 for false triggers
NEAR_MISS_LOG = 0.25
COOLDOWN_SEC = 2.0
SERVER_URL = "http://127.0.0.1:8000"

load_dotenv(Path(__file__).parent / ".env")
TOKEN = os.getenv("JARVIS_TOKEN", "")

PLAY_CHIME = False
CALIBRATION_CHUNKS = 12  # ~1 second of ambient noise at startup
MIN_START_RMS = 220.0
MIN_STOP_RMS = 140.0
NOISE_MULT_START = 3.0
NOISE_MULT_STOP = 2.0
START_CONFIRM_CHUNKS = 2  # ~160 ms sustained sound so single clicks do not trigger recording

SILENCE_SEC = 1.4
MAX_RECORD_SEC = 10.0
WAIT_FOR_SPEECH_SEC = 6.0

TRANSCRIBE_TIMEOUT_SEC = 90
CHAT_TIMEOUT_SEC = 60

LAST_WAV_PATH = Path(__file__).parent / "logs" / "last_command.wav"
_WAKE_PREFIX = re.compile(r"^(?:hey[\s,]+)?jarvis(?:[\s,.:!?-]+|$)", re.I)

# Phrases Whisper invents when it is given near-silence or room noise.
_NOISE_PHRASES = re.compile(
    r"thanks? (?:you )?for (?:watching|listening)|please subscribe|"
    r"like and subscribe|subtitles by|see you (?:in the )?next (?:video|time)",
    re.I,
)


def _rms(samples: np.ndarray) -> float:
    return float(np.sqrt(np.mean(samples.astype(np.float32) ** 2)))


def _chime() -> None:
    try:
        winsound.Beep(880, 90)
    except RuntimeError:
        pass


def _flush(stream: sd.InputStream) -> None:
    while stream.read_available >= CHUNK_SIZE:
        stream.read(CHUNK_SIZE)


def _calibrate(stream: sd.InputStream) -> tuple[float, float, float]:
    levels = []
    for _ in range(CALIBRATION_CHUNKS):
        indata, overflowed = stream.read(CHUNK_SIZE)
        if overflowed:
            print("[wake] WARNING: audio overflow detected")
        levels.append(_rms(indata[:, 0]))
    noise_rms = float(np.median(levels))
    start_rms = max(noise_rms * NOISE_MULT_START, MIN_START_RMS)
    stop_rms = max(noise_rms * NOISE_MULT_STOP, MIN_STOP_RMS)
    return noise_rms, start_rms, stop_rms


def _frames_to_wav(frames: list[bytes]) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)  # int16
        wf.setframerate(SAMPLE_RATE)
        wf.writeframes(b"".join(frames))
    return buf.getvalue()


def _record_command(
    stream: sd.InputStream,
    start_rms: float,
    stop_rms: float,
) -> tuple[bytes | None, float, float]:
    if PLAY_CHIME:
        _chime()
        time.sleep(0.08)
        _flush(stream)

    pre_roll: deque[bytes] = deque(maxlen=5)  # ~400 ms so the first consonant isn't clipped
    pending_start: list[bytes] = []
    frames: list[bytes] = []
    heard_speech = False
    above_count = 0
    peak_rms = 0.0
    started_at = time.monotonic()
    speech_started_at = started_at
    last_voice_at = started_at

    while True:
        indata, overflowed = stream.read(CHUNK_SIZE)
        if overflowed:
            print("[wake] WARNING: audio overflow detected")
        samples = indata[:, 0]
        raw = samples.tobytes()
        level = _rms(samples)
        if level > peak_rms:
            peak_rms = level
        now = time.monotonic()

        if not heard_speech:
            if level >= start_rms:
                above_count += 1
                pending_start.append(raw)
                if above_count >= START_CONFIRM_CHUNKS:
                    heard_speech = True
                    speech_started_at = now
                    frames.extend(pre_roll)
                    frames.extend(pending_start)
                    pending_start.clear()
                    last_voice_at = now
            else:
                above_count = 0
                if pending_start:
                    pre_roll.extend(pending_start)
                    pending_start.clear()
                pre_roll.append(raw)
                if now - started_at >= WAIT_FOR_SPEECH_SEC:
                    return None, peak_rms, 0.0
        else:
            frames.append(raw)
            if level >= stop_rms:
                last_voice_at = now
            if now - last_voice_at >= SILENCE_SEC or now - speech_started_at >= MAX_RECORD_SEC:
                break

    duration = (len(frames) * CHUNK_SIZE) / SAMPLE_RATE
    wav = _frames_to_wav(frames) if len(frames) >= 4 else None
    return wav, peak_rms, duration


def _send_command(wav_bytes: bytes) -> None:
    try:
        LAST_WAV_PATH.parent.mkdir(parents=True, exist_ok=True)
        LAST_WAV_PATH.write_bytes(wav_bytes)
    except OSError:
        pass

    auth = {"Authorization": f"Bearer {TOKEN}"}
    step = "transcribe"
    try:
        t0 = time.monotonic()
        transcribe_req = urllib.request.Request(
            f"{SERVER_URL}/transcribe",
            data=wav_bytes,
            headers={"Content-Type": "audio/wav", **auth},
            method="POST",
        )
        with urllib.request.urlopen(transcribe_req, timeout=TRANSCRIBE_TIMEOUT_SEC) as resp:
            raw_text = json.loads(resp.read().decode("utf-8")).get("text", "").strip()
        print(f"[wake] transcribe took {time.monotonic() - t0:.1f}s")

        text = _WAKE_PREFIX.sub("", raw_text).strip()
        if not text:
            print(f"[wake] no usable speech transcribed (raw={raw_text!r})")
            return
        if _NOISE_PHRASES.search(text):
            print(f"[wake] ignored likely noise transcription: {text!r}")
            return
        print(f"[wake] heard: {text}")

        step = "chat"
        t0 = time.monotonic()
        chat_req = urllib.request.Request(
            f"{SERVER_URL}/chat",
            data=json.dumps({"message": text}).encode("utf-8"),
            headers={"Content-Type": "application/json", **auth},
            method="POST",
        )
        with urllib.request.urlopen(chat_req, timeout=CHAT_TIMEOUT_SEC) as resp:
            reply = json.loads(resp.read().decode("utf-8")).get("response", "").strip()
        print(f"[wake] chat took {time.monotonic() - t0:.1f}s")

        print(f"[wake] reply: {reply}")
        if reply:
            notifier.notify("J.A.R.V.I.S.", reply)
            speech.speak(reply)
    except urllib.error.HTTPError as exc:
        # must come before URLError: HTTPError is a kind of URLError
        print(f"[wake] server rejected {step}: HTTP {exc.code}")
        if exc.code == 401:
            notifier.notify("J.A.R.V.I.S.", "The server rejected my access token, sir.")
    except urllib.error.URLError as exc:
        print(f"[wake] server unreachable during {step}: {exc}")
        notifier.notify("J.A.R.V.I.S.", "I could not reach the local server on port 8000, sir.")
    except Exception as exc:
        print(f"[wake] command failed during {step}: {exc}")


def main() -> None:
    if not TOKEN:
        print("[wake] WARNING: JARVIS_TOKEN is not set in .env; the server will reject commands")
    dev = sd.query_devices(kind="input")
    print(f"[wake] mic: {dev['name']}")
    print(f"[wake] loading '{WAKE_MODEL}' (ONNX)...")
    model = Model(wakeword_models=[WAKE_MODEL], inference_framework="onnx")
    last_trigger = 0.0
    last_near_log = 0.0

    try:
        with sd.InputStream(
            samplerate=SAMPLE_RATE,
            channels=1,
            dtype="int16",
            blocksize=CHUNK_SIZE,
        ) as stream:
            print("[wake] calibrating room noise (stay quiet for ~1s)...")
            noise_rms, start_rms, stop_rms = _calibrate(stream)
            print(
                f"[wake] noise_rms={noise_rms:.0f}  start_rms={start_rms:.0f}  "
                f"stop_rms={stop_rms:.0f}  threshold={THRESHOLD}"
            )
            print("[wake] listening for 'Hey Jarvis' (Ctrl + C to stop)")

            while True:
                indata, overflowed = stream.read(CHUNK_SIZE)
                if overflowed:
                    print("[wake] WARNING: audio overflow detected")
                scores = model.predict(indata[:, 0])
                score = max(scores.values(), default=0.0)
                now = time.monotonic()

                if NEAR_MISS_LOG <= score < THRESHOLD and (now - last_near_log) >= 0.8:
                    print(f"[wake] near miss (score={score:.2f})")
                    last_near_log = now

                if score >= THRESHOLD and (now - last_trigger) >= COOLDOWN_SEC:
                    print(f"[wake] detected (score={score:.2f})")
                    model.reset()
                    wav_bytes, peak_rms, duration = _record_command(stream, start_rms, stop_rms)
                    if wav_bytes:
                        print(f"[wake] recorded (dur={duration:.1f}s, peak_rms={peak_rms:.0f})")
                        _send_command(wav_bytes)
                    else:
                        print(
                            f"[wake] no command heard "
                            f"(peak_rms={peak_rms:.0f} below start_rms={start_rms:.0f})"
                        )
                    _flush(stream)
                    model.reset()
                    last_trigger = time.monotonic()
    except KeyboardInterrupt:
        print("\n[wake] stopped")


if __name__ == "__main__":
    main()