import threading
import time
import wave
import tempfile

import pyaudio

SAMPLE_RATE = 16000
CHUNK = 1024
CHUNK_SECONDS = 2.0

_running = False
_thread = None
_whisper = None


def _load_whisper():
    global _whisper
    if _whisper is None:
        from core import voice
        _whisper = voice.load_model("tiny")
    return _whisper


def _record(stream, seconds):
    frames = []
    total = int(SAMPLE_RATE / CHUNK * seconds)
    for _ in range(total):
        try:
            frames.append(stream.read(CHUNK, exception_on_overflow=False))
        except Exception:
            break
    return b"".join(frames)


def _wav_bytes(frames):
    f = tempfile.NamedTemporaryFile(delete=False, suffix=".wav")
    with wave.open(f.name, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(SAMPLE_RATE)
        wf.writeframes(frames)
    with open(f.name, "rb") as fp:
        return fp.read()


def _loop(callback):
    from core import voice
    model = _load_whisper()
    p = pyaudio.PyAudio()
    stream = p.open(format=pyaudio.paInt16, channels=1, rate=SAMPLE_RATE,
                    input=True, frames_per_buffer=CHUNK)

    try:
        while _running:
            chunk = _record(stream, CHUNK_SECONDS)
            if not chunk:
                continue
            try:
                text = voice.transcribe(model, _wav_bytes(chunk)).lower().strip()
            except Exception:
                continue

            if not text:
                continue

            if "kairos" in text:
                collected = []
                deadline = time.time() + 15
                silence = 0
                while time.time() < deadline and _running:
                    more = _record(stream, CHUNK_SECONDS)
                    if not more:
                        break
                    collected.append(more)
                    try:
                        sub = voice.transcribe(model, _wav_bytes(more)).lower().strip()
                    except Exception:
                        sub = ""
                    if "end" in sub.split():
                        break
                    if not sub:
                        silence += 1
                        if silence >= 2:
                            break
                    else:
                        silence = 0

                if collected:
                    whole = b"".join(collected)
                    try:
                        final = voice.transcribe(model, _wav_bytes(whole)).strip()
                        for kw in ("Hey Kairos", "hey kairos", "Hi Kairos", "hi Kairos", "Kairos", "kairos"):
                            if final.startswith(kw):
                                final = final[len(kw):].strip()
                        if final.lower().endswith("end"):
                            final = final[:-3].strip()
                        if final:
                            callback(final)
                    except Exception as e:
                        print(f"[wake] final transcribe failed: {e}")
    finally:
        try:
            stream.stop_stream(); stream.close()
        except Exception:
            pass
        try:
            p.terminate()
        except Exception:
            pass


def start(callback):
    global _running, _thread
    if _running:
        return
    _running = True
    _thread = threading.Thread(target=_loop, args=(callback,), daemon=True)
    _thread.start()
    print("[wake] passive listener started")


def stop():
    global _running
    _running = False
    print("[wake] passive listener stopping")