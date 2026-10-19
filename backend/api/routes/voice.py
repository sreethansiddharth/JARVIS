from fastapi import APIRouter, HTTPException, Request
from fastapi.concurrency import run_in_threadpool

from ...core.llm import LLMError
from ...voice.stt import (MAX_AUDIO_BYTES, MAX_SECONDS, AudioRejected, clean_transcript, normalise_mime,
                          validate_audio)

router = APIRouter()


@router.get("/voice/status")
def voice_status(request: Request):
    wake = request.app.state.wake
    return {
        "server_stt": request.app.state.transcriber is not None,
        "max_seconds": MAX_SECONDS,
        "wake_word": wake.status() if wake else {"enabled": False, "running": False, "error": None},
    }


@router.post("/voice/transcribe")
async def transcribe(request: Request):
    """Body = the raw audio bytes (Content-Type = the audio type). Returns the transcript as text only."""
    app = request.app
    if not app.state.voice_limiter.check():
        app.state.logger.log("rate_limited", "Voice transcription rate limit hit")
        raise HTTPException(429, "Too many voice requests. Wait a minute and try again.")
    transcriber = app.state.transcriber
    if transcriber is None:
        raise HTTPException(503, f"Server-side transcription needs an AI model: set {app.state.settings.llm_env_hint}.")
    try:
        mime = normalise_mime(request.headers.get("content-type"))
        declared = request.headers.get("content-length")
        if declared and declared.isdigit() and int(declared) > MAX_AUDIO_BYTES:
            raise AudioRejected("Audio is too large.", 413)
        data = bytearray()
        async for chunk in request.stream():  # stop reading as soon as the limit is passed
            data += chunk
            if len(data) > MAX_AUDIO_BYTES:
                raise AudioRejected("Audio is too large.", 413)
        validate_audio(bytes(data), mime)
    except AudioRejected as e:
        raise HTTPException(e.status, str(e)) from None
    try:
        text = clean_transcript(await run_in_threadpool(transcriber.transcribe, bytes(data), mime))
    except LLMError as e:
        app.state.logger.log("llm_error", f"Transcription failed: {e}", status=e.status)
        raise HTTPException(e.status, str(e)) from None
    except Exception as e:  # noqa: BLE001
        app.state.logger.log("voice_error", "Transcription failed unexpectedly", error=type(e).__name__)
        raise HTTPException(500, "Transcription failed. Check the activity log.") from None
    app.state.logger.log("voice_transcribed", "Voice message transcribed", bytes=len(data), mime=mime, chars=len(text))
    return {"text": text, "empty": not text}
