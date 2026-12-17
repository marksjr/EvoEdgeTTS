"""
Evo Edge TTS API.
Usage: python api.py
API: http://127.0.0.1:8890
Docs: http://127.0.0.1:8890/docs
"""

import hashlib
import io
import re
import time
from pathlib import Path

import edge_tts
import uvicorn
from fastapi import FastAPI, Form, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from pydub import AudioSegment

HOST = "127.0.0.1"
PORT = 8890
APP_DIR = Path(__file__).resolve().parent
ROOT_DIR = APP_DIR.parent
OUTPUT_DIR = ROOT_DIR / "output"
OUTPUT_DIR.mkdir(exist_ok=True)

BIN_DIR = ROOT_DIR / "bin"
if (BIN_DIR / "ffmpeg.exe").exists():
    AudioSegment.converter = str(BIN_DIR / "ffmpeg.exe")

VOICE_PROFILES = {
    "default": {
        "label": "Natural",
        "speed": "+0%",
        "pitch": "+0Hz",
        "volume": "+0%",
    },
    "clear_female": {
        "label": "Clear Female",
        "speed": "-5%",
        "pitch": "+0Hz",
        "volume": "+0%",
    },
    "clear_male": {
        "label": "Clear Male",
        "speed": "-3%",
        "pitch": "+0Hz",
        "volume": "+0%",
    },
    "girl_child": {
        "label": "Child Girl",
        "speed": "+18%",
        "pitch": "+12Hz",
        "volume": "+3%",
    },
    "boy_child": {
        "label": "Child Boy",
        "speed": "+10%",
        "pitch": "+8Hz",
        "volume": "+2%",
    },
}

SUPPORTED_FORMATS = {"mp3", "wav"}

MAX_TEXT_LENGTH = 5000
RATE_PATTERN = re.compile(r"^[+-]\d+%$")
PITCH_PATTERN = re.compile(r"^[+-]\d+Hz$")


class HealthResponse(BaseModel):
    status: str = Field(description="Current API status.")
    service: str = Field(description="Service display name.")
    version: str = Field(description="API version.")
    engine: str = Field(description="Speech engine used by the service.")
    host: str = Field(description="Host address used by the local API.")
    port: int = Field(description="Port used by the local API.")


app = FastAPI(
    title="Evo Edge TTS API",
    version="3.1.0",
    summary="Portable local text-to-speech API powered by Edge TTS.",
    description=(
        "Evo Edge TTS exposes a local FastAPI server for text-to-speech generation. "
        "It provides a browser interface, a simple health endpoint, a list of supported voices, "
        "ready-to-use voice profiles, and audio generation in MP3 or WAV format."
    ),
    contact={"name": "Evo Edge TTS"},
)

app.add_middleware(
    CORSMiddleware,
    # "null" keeps the file:// fallback (ui/index.html opened directly) working.
    # The recommended UI is served same-origin at /ui and needs no CORS at all.
    allow_origins=["null"],
    allow_methods=["GET", "POST"],
    allow_headers=["Content-Type"],
)


@app.middleware("http")
async def block_cross_site_requests(request: Request, call_next):
    """Reject requests a browser marks as coming from another website.

    Browsers send Sec-Fetch-Site: cross-site on drive-by requests against
    localhost APIs. Same-origin requests and non-browser clients (curl,
    scripts, tests) are unaffected because they do not send the header.
    """
    if request.headers.get("sec-fetch-site", "").lower() == "cross-site":
        return JSONResponse(
            status_code=403,
            content={"detail": "Cross-site requests to the local API are blocked."},
        )
    return await call_next(request)


async def list_edge_voices():
    fallback = [
        {"name": "en-US-AriaNeural", "gender": "Female", "locale": "en-US"},
        {"name": "en-US-GuyNeural", "gender": "Male", "locale": "en-US"},
        {"name": "pt-BR-AntonioNeural", "gender": "Male", "locale": "pt-BR"},
        {"name": "pt-BR-FranciscaNeural", "gender": "Female", "locale": "pt-BR"},
        {"name": "pt-BR-ThalitaNeural", "gender": "Female", "locale": "pt-BR"},
        {"name": "es-ES-AlvaroNeural", "gender": "Male", "locale": "es-ES"},
        {"name": "es-ES-ElviraNeural", "gender": "Female", "locale": "es-ES"},
        {"name": "fr-FR-DeniseNeural", "gender": "Female", "locale": "fr-FR"},
        {"name": "fr-FR-HenriNeural", "gender": "Male", "locale": "fr-FR"},
        {"name": "de-DE-KatjaNeural", "gender": "Female", "locale": "de-DE"},
        {"name": "de-DE-ConradNeural", "gender": "Male", "locale": "de-DE"},
        {"name": "ja-JP-NanamiNeural", "gender": "Female", "locale": "ja-JP"},
        {"name": "ja-JP-KeitaNeural", "gender": "Male", "locale": "ja-JP"},
        {"name": "no-NO-FinnNeural", "gender": "Male", "locale": "no-NO"},
        {"name": "no-NO-PernilleNeural", "gender": "Female", "locale": "no-NO"},
        {"name": "sv-SE-MattiasNeural", "gender": "Male", "locale": "sv-SE"},
        {"name": "sv-SE-SofieNeural", "gender": "Female", "locale": "sv-SE"},
        {"name": "da-DK-ChristelNeural", "gender": "Female", "locale": "da-DK"},
        {"name": "da-DK-JeppeNeural", "gender": "Male", "locale": "da-DK"},
        {"name": "nl-NL-ColetteNeural", "gender": "Female", "locale": "nl-NL"},
        {"name": "nl-NL-MaartenNeural", "gender": "Male", "locale": "nl-NL"},
        {"name": "ar-SA-HamedNeural", "gender": "Male", "locale": "ar-SA"},
        {"name": "ar-SA-ZariyahNeural", "gender": "Female", "locale": "ar-SA"},
    ]

    try:
        voices = await edge_tts.list_voices()
    except Exception:
        return fallback

    supported_langs = ("en-", "de-", "fr-", "ja-", "es-", "pt-", "no-", "sv-", "da-", "nl-", "ar-")
    target_voices = []
    seen_names = set()
    for voice in voices:
        short_name = voice.get("ShortName", "")
        locale = voice.get("Locale", "")
        if (
            (locale.startswith(supported_langs) or short_name.startswith(supported_langs))
            and short_name
            and short_name not in seen_names
        ):
            seen_names.add(short_name)
            target_voices.append(
                {
                    "name": short_name,
                    "gender": voice.get("Gender", ""),
                    "locale": locale,
                }
            )

    return sorted(target_voices, key=lambda item: item["name"]) or fallback


async def synthesize_edge_audio(text: str, voice: str, speed: str, pitch: str, volume: str):
    communicate = edge_tts.Communicate(
        text=text,
        voice=voice,
        rate=speed,
        pitch=pitch,
        volume=volume,
    )

    mp3_buf = io.BytesIO()
    try:
        async for chunk in communicate.stream():
            if chunk["type"] == "audio":
                mp3_buf.write(chunk["data"])
    except Exception as exc:
        raise HTTPException(
            status_code=503,
            detail=f"Failed to connect to the Edge-TTS service: {exc}",
        ) from exc

    if mp3_buf.tell() == 0:
        raise HTTPException(status_code=500, detail="Edge-TTS did not return audio.")

    mp3_buf.seek(0)
    return mp3_buf


def convert_mp3_to_wav(mp3_buf: io.BytesIO) -> io.BytesIO:
    try:
        audio_segment = AudioSegment.from_mp3(mp3_buf)
    except Exception as exc:
        raise HTTPException(
            status_code=500,
            detail=f"Failed to convert Edge-TTS MP3 to WAV: {exc}",
        ) from exc

    wav_buf = io.BytesIO()
    audio_segment.export(wav_buf, format="wav")
    wav_buf.seek(0)
    return wav_buf


def save_output(audio_bytes: bytes, text: str, output_format: str) -> str:
    text_hash = hashlib.md5(text.encode("utf-8")).hexdigest()[:8]
    output_filename = f"edge_{text_hash}_{int(time.time())}.{output_format}"
    output_path = OUTPUT_DIR / output_filename
    output_path.write_bytes(audio_bytes)
    return output_filename


@app.get(
    "/",
    tags=["System"],
    summary="Get API overview",
    description="Returns a small summary of the local service, available endpoints, and documentation URL.",
)
def root():
    return JSONResponse(
        {
            "service": "Evo Edge TTS API",
            "status": "online",
            "version": app.version,
            "engine": "edge-tts",
            "ui_url": f"http://{HOST}:{PORT}/ui/",
            "docs_url": f"http://{HOST}:{PORT}/docs",
            "endpoints": {
                "GET /health": "Quick status",
                "GET /ui/": "Browser interface (same-origin)",
                "GET /edge-tts/voices": "List Edge-TTS voices",
                "GET /edge-tts/profiles": "List ready-to-use profiles",
                "POST /edge-tts": "Generate audio via multipart form",
            },
        }
    )


@app.get(
    "/health",
    response_model=HealthResponse,
    tags=["System"],
    summary="Check API health",
    description="Returns the current status, version, engine, host, and port of the local API.",
)
def health():
    return HealthResponse(
        status="ok",
        service="Evo Edge TTS API",
        version=app.version,
        engine="edge-tts",
        host=HOST,
        port=PORT,
    )


@app.get(
    "/models",
    tags=["Legacy"],
    summary="Legacy placeholder for model listing",
    description="Reserved endpoint kept for compatibility. It currently returns an empty list.",
)
def list_models():
    return []


@app.get(
    "/references",
    tags=["Legacy"],
    summary="Legacy placeholder for reference listing",
    description="Reserved endpoint kept for compatibility. It currently returns an empty list.",
)
def list_references():
    return []


@app.post(
    "/tts",
    tags=["Legacy"],
    summary="Legacy TTS endpoint",
    description="Deprecated endpoint kept for compatibility. Use POST /edge-tts instead.",
)
async def text_to_speech_disabled():
    raise HTTPException(status_code=410, detail="Legacy F5-TTS support was removed. Use /edge-tts.")


@app.post(
    "/tts/json",
    tags=["Legacy"],
    summary="Legacy JSON TTS endpoint",
    description="Deprecated endpoint kept for compatibility. Use POST /edge-tts instead.",
)
async def text_to_speech_json_disabled():
    raise HTTPException(status_code=410, detail="Legacy F5-TTS support was removed. Use /edge-tts.")


@app.post(
    "/upload-reference",
    tags=["Legacy"],
    summary="Legacy reference upload endpoint",
    description="Deprecated endpoint kept for compatibility. Reference upload is no longer supported.",
)
async def upload_reference_disabled():
    raise HTTPException(status_code=410, detail="Reference upload was removed with F5-TTS.")


@app.get(
    "/edge-tts/voices",
    tags=["Voices"],
    summary="List available voices",
    description="Returns the filtered Edge TTS voices supported by this portable app.",
)
async def edge_tts_voices():
    return await list_edge_voices()


@app.get(
    "/edge-tts/profiles",
    tags=["Voices"],
    summary="List voice profiles",
    description="Returns the ready-to-use voice profiles that adjust speed, pitch, and volume.",
)
def edge_tts_profiles():
    return [{"id": key, **value} for key, value in VOICE_PROFILES.items()]


@app.post(
    "/edge-tts",
    tags=["Generation"],
    summary="Generate speech audio",
    description=(
        "Generates speech using the selected Edge TTS voice and returns the audio stream. "
        "The generated file is also saved locally in the output folder."
    ),
)
async def edge_tts_generate(
    text: str = Form(..., description="Text to convert into speech."),
    voice: str = Form(default="pt-BR-FranciscaNeural", description="Edge TTS voice ID to use for synthesis."),
    speed: str = Form(default="+0%", description="Speech rate adjustment, for example +0%, -10%, or +25%."),
    pitch: str = Form(default="+0Hz", description="Pitch adjustment, for example +0Hz, -5Hz, or +10Hz."),
    volume: str = Form(default="+0%", description="Volume adjustment, for example +0%, -10%, or +10%."),
    profile: str = Form(default="default", description="Optional profile ID that overrides speed, pitch, and volume."),
    output_format: str = Form(default="mp3", description="Output audio format. Supported values: mp3, wav."),
):
    clean_text = text.strip()
    if not clean_text:
        raise HTTPException(status_code=400, detail="Text cannot be empty.")

    if len(clean_text) > MAX_TEXT_LENGTH:
        raise HTTPException(
            status_code=400,
            detail=f"Text is too long. Maximum is {MAX_TEXT_LENGTH} characters.",
        )

    if output_format not in SUPPORTED_FORMATS:
        raise HTTPException(status_code=400, detail="Invalid format. Use mp3 or wav.")

    profile_cfg = VOICE_PROFILES.get(profile)
    if profile_cfg is None:
        raise HTTPException(
            status_code=400,
            detail=f"Unknown profile. Use one of: {', '.join(VOICE_PROFILES)}",
        )

    if not RATE_PATTERN.match(speed) or not RATE_PATTERN.match(volume):
        raise HTTPException(
            status_code=400,
            detail="Invalid speed or volume. Use values like +0% or -10%.",
        )
    if not PITCH_PATTERN.match(pitch):
        raise HTTPException(status_code=400, detail="Invalid pitch. Use values like +0Hz or -5Hz.")

    if profile != "default":
        speed = profile_cfg["speed"]
        pitch = profile_cfg["pitch"]
        volume = profile_cfg["volume"]

    t0 = time.time()
    mp3_buf = await synthesize_edge_audio(
        text=clean_text,
        voice=voice,
        speed=speed,
        pitch=pitch,
        volume=volume,
    )

    if output_format == "wav":
        audio_buf = convert_mp3_to_wav(mp3_buf)
        media_type = "audio/wav"
    else:
        audio_buf = mp3_buf
        media_type = "audio/mpeg"

    audio_bytes = audio_buf.getvalue()
    output_filename = save_output(audio_bytes, clean_text, output_format)
    elapsed = time.time() - t0

    return StreamingResponse(
        io.BytesIO(audio_bytes),
        media_type=media_type,
        headers={
            "X-Generation-Time": f"{elapsed:.2f}s",
            "X-Voice": voice,
            "X-Engine": "edge-tts",
            "X-Profile": profile,
            "X-Speed": speed,
            "X-Pitch": pitch,
            "X-Volume": volume,
            "X-Output-Format": output_format,
            "X-Output-File": output_filename,
            "Content-Disposition": f'inline; filename="{output_filename}"',
        },
    )


UI_DIR = ROOT_DIR / "ui"
if UI_DIR.exists():
    # Served same-origin so the browser UI does not need CORS at all.
    # Registered last so API routes keep precedence over the static mount.
    app.mount("/ui", StaticFiles(directory=str(UI_DIR), html=True), name="ui")


if __name__ == "__main__":
    print(f"\n{'=' * 56}")
    print("  Evo Edge TTS API")
    print(f"  API:  http://{HOST}:{PORT}")
    print(f"  Docs: http://{HOST}:{PORT}/docs")
    print(f"  UI:   {ROOT_DIR / 'ui' / 'index.html'}")
    print(f"{'=' * 56}\n")
    uvicorn.run(app, host=HOST, port=PORT)
