import io
import re
import tempfile
from pathlib import Path

_whisper = None


def load_model(model_size="tiny"):
    global _whisper
    if _whisper is None:
        from faster_whisper import WhisperModel
        print("[voice] Loading Whisper model (first time only)...")
        _whisper = WhisperModel(
            model_size,
            device="cpu",
            compute_type="int8",
            download_root=str(Path.home() / ".cache" / "kairos-whisper"),
        )
        print("[voice] Whisper ready.")
    return _whisper


def transcribe(model, audio_bytes, language="en"):
    if not audio_bytes or model is None:
        return ""
    bio = io.BytesIO(audio_bytes)
    bio.name = "audio.wav"
    segments, _ = model.transcribe(
        bio,
        beam_size=1,
        language=language,
        vad_filter=False,
        condition_on_previous_text=False,
    )
    return " ".join(s.text.strip() for s in segments).strip()


def strip_markdown(text):
    if not text:
        return ""
    t = re.sub(r"```.*?```", " code block omitted ", text, flags=re.DOTALL)
    t = re.sub(r"`([^`]*)`", r"\1", t)
    t = re.sub(r"\*\*([^*]*)\*\*", r"\1", t)
    t = re.sub(r"\*([^*]*)\*", r"\1", t)
    t = re.sub(r"^#+\s*", "", t, flags=re.MULTILINE)
    t = re.sub(r"\[([^\]]*)\]\([^\)]*\)", r"\1", t)
    t = re.sub(r"^[-*+]\s+", "", t, flags=re.MULTILINE)
    t = re.sub(r"[ \t]+", " ", t)
    return t.strip()


DEFAULT_VOICE = "en-US-AriaNeural"
MAX_TTS_CHARS = 8000


def speak_to_file(text, voice=None, out_path=None):
    text = (text or "").strip()
    if not text:
        return None
    if len(text) > MAX_TTS_CHARS:
        text = text[:MAX_TTS_CHARS] + "..."

    chosen_voice = (voice or DEFAULT_VOICE).strip() or DEFAULT_VOICE

    try:
        import asyncio
        import edge_tts
        from pathlib import Path as _P

        out = _P(tempfile.gettempdir()) / "kairos_tts.mp3"
        if out.exists():
            try:
                out.unlink()
            except Exception:
                pass

        async def _run():
            comm = edge_tts.Communicate(text, chosen_voice)
            await comm.save(str(out))

        loop = asyncio.new_event_loop()
        try:
            asyncio.set_event_loop(loop)
            loop.run_until_complete(_run())
        finally:
            try:
                loop.close()
            except Exception:
                pass

        if out.exists() and out.stat().st_size > 500:
            return str(out)
        print("[voice] edge-tts produced empty file")
        return None
    except Exception as e:
        print(f"[voice] edge-tts failed: {e}")
        return None