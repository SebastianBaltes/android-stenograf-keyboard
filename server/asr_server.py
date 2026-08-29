#!/usr/bin/env python3
"""Stenograf — Stufe 1: akustische Erkennung.

Laeuft auf dem XPS (RTX 4070), nimmt Audio ueber HTTP entgegen und liefert das
Rohtranskript. Bewusst duenn gehalten: hier wird nichts interpretiert, nichts
formatiert, nichts korrigiert. Das ist Stufe 2 und bleibt austauschbar.

Konfiguration ueber Umgebungsvariablen (STENO_*), siehe unten.
"""

import io
import json
import os
import time
import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, UploadFile, File, Form, HTTPException, Header
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from faster_whisper import WhisperModel

import semantic

MODEL_NAME = os.environ.get("STENO_MODEL", "large-v3-turbo")
DEVICE = os.environ.get("STENO_DEVICE", "cuda")
COMPUTE = os.environ.get("STENO_COMPUTE", "float16")
TOKEN = os.environ.get("STENO_TOKEN", "")
GLOSSARY_PATH = Path(os.environ.get("STENO_GLOSSARY", Path(__file__).parent / "glossary.txt"))
STATIC_DIR = Path(__file__).parent / "static"
# Testmenge: jedes Diktat landet hier als Audio + JSON. Bleibt auf dem XPS.
RECORD_DIR = Path(os.environ.get("STENO_RECORDINGS", Path(__file__).parent / "recordings"))

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("stenograf")

state: dict = {"model": None, "glossary": ""}


def load_glossary() -> str:
    """Fachvokabular als initial_prompt. Whisper deckelt bei 224 Tokens --
    die Datei bleibt deshalb kurz und wird bei jedem Request frisch gelesen,
    damit Nachtragen ohne Neustart wirkt."""
    try:
        return " ".join(GLOSSARY_PATH.read_text(encoding="utf-8").split())
    except FileNotFoundError:
        return ""


@asynccontextmanager
async def lifespan(app: FastAPI):
    t0 = time.perf_counter()
    log.info("lade %s auf %s (%s)", MODEL_NAME, DEVICE, COMPUTE)
    state["model"] = WhisperModel(MODEL_NAME, device=DEVICE, compute_type=COMPUTE)
    log.info("modell geladen in %.1f s", time.perf_counter() - t0)
    # Erster Lauf ist wegen CUDA-Kontext und Kernel-Autotuning traege.
    # Einmal leer durchheizen, damit der erste echte Request schnell ist.
    warm = io.BytesIO(_silence_wav(1.0))
    list(state["model"].transcribe(warm, language="de")[0])
    log.info("warmgelaufen nach %.1f s", time.perf_counter() - t0)
    yield
    state["model"] = None


def _silence_wav(seconds: float, rate: int = 16000) -> bytes:
    """Minimaler WAV-Header plus Stille -- nur zum Warmlaufen."""
    import struct
    n = int(seconds * rate)
    data = b"\x00\x00" * n
    hdr = b"RIFF" + struct.pack("<I", 36 + len(data)) + b"WAVEfmt "
    hdr += struct.pack("<IHHIIHH", 16, 1, 1, rate, rate * 2, 2, 16)
    hdr += b"data" + struct.pack("<I", len(data))
    return hdr + data


app = FastAPI(title="Stenograf ASR", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"]
)


def check_token(auth: str | None):
    if TOKEN and auth != f"Bearer {TOKEN}":
        raise HTTPException(status_code=401, detail="ungueltiges Token")


@app.get("/health")
def health():
    return {
        "ok": state["model"] is not None,
        "model": MODEL_NAME,
        "device": DEVICE,
        "compute": COMPUTE,
        "glossary_chars": len(load_glossary()),
        "llm_models": semantic.available_models(),
        "llm_default": semantic.DEFAULT_MODEL,
    }


@app.post("/transcribe")
async def transcribe(
    audio: UploadFile = File(...),
    language: str | None = Form(None),
    prompt: str | None = Form(None),
    save: str | None = Form(None),
    note: str | None = Form(None),
    authorization: str | None = Header(None),
):
    check_token(authorization)
    if state["model"] is None:
        raise HTTPException(status_code=503, detail="Modell nicht geladen")

    t_recv = time.perf_counter()
    raw = await audio.read()
    if not raw:
        raise HTTPException(status_code=400, detail="leeres Audio")

    # faster-whisper dekodiert per PyAV direkt aus dem Puffer -- WebM/Opus,
    # M4A, WAV. Kein ffmpeg-Subprozess, das spart einen Prozessstart Latenz.
    t_start = time.perf_counter()
    initial_prompt = prompt if prompt is not None else load_glossary()
    segments, info = state["model"].transcribe(
        io.BytesIO(raw),
        language=language or None,
        initial_prompt=initial_prompt or None,
        beam_size=5,
        vad_filter=True,
        vad_parameters={"min_silence_duration_ms": 300},
        condition_on_previous_text=False,
    )
    parts = [
        {"start": round(s.start, 2), "end": round(s.end, 2), "text": s.text.strip()}
        for s in segments
    ]
    t_done = time.perf_counter()

    text = " ".join(p["text"] for p in parts).strip()
    audio_s = info.duration or 0.0
    asr_s = t_done - t_start
    result = {
        "text": text,
        "segments": parts,
        "language": info.language,
        "language_probability": round(info.language_probability, 3),
        "timing": {
            "audio_s": round(audio_s, 2),
            "upload_s": round(t_start - t_recv, 3),
            "asr_s": round(asr_s, 3),
            "rtf": round(asr_s / audio_s, 3) if audio_s else None,
        },
        "bytes": len(raw),
    }
    if save and save.lower() not in ("0", "false", ""):
        RECORD_DIR.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y%m%d-%H%M%S")
        ext = (audio.filename or "a.webm").rsplit(".", 1)[-1][:5] or "webm"
        (RECORD_DIR / f"{stamp}.{ext}").write_bytes(raw)
        meta = dict(result, note=note or "", file=f"{stamp}.{ext}")
        (RECORD_DIR / f"{stamp}.json").write_text(
            json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
        result["saved"] = stamp

    log.info(
        "%.1fs audio -> %.2fs asr (rtf %.3f) | %s",
        audio_s, asr_s, asr_s / audio_s if audio_s else 0, text[:80],
    )
    return result


@app.post("/polish")
async def polish_only(
    text: str = Form(...),
    context: str = Form(""),
    model: str | None = Form(None),
    mode: str = Form("strong"),
    authorization: str | None = Header(None),
):
    """Stufe 2 isoliert -- damit sich die semantische Schicht ohne Mikrofon
    gegen die Testmenge messen laesst."""
    check_token(authorization)
    return semantic.polish(text, glossary=load_glossary(), context=context,
                           model=model, mode=mode)


@app.post("/correct")
async def correct(
    text: str = Form(...),
    context: str = Form(""),
    model: str | None = Form(None),
    authorization: str | None = Header(None),
):
    """Getippten Text korrigieren: Rechtschreibung, Grammatik, Ausdruck.

    Fuer einen Korrektur-Knopf im Editor. Gleiche Antwort wie
    /polish, nur ohne die Diktat-Sonderregeln -- "Komma" und "nein" sind hier
    gewoehnliche Woerter. Identisch zu /polish mit mode=text.
    """
    check_token(authorization)
    return semantic.polish(text, glossary=load_glossary(), context=context,
                           model=model, mode="text")


@app.post("/dictate")
async def dictate(
    audio: UploadFile = File(...),
    language: str | None = Form(None),
    prompt: str | None = Form(None),
    save: str | None = Form(None),
    note: str | None = Form(None),
    context: str = Form(""),
    model: str | None = Form(None),
    mode: str = Form("strong"),
    authorization: str | None = Header(None),
):
    """Beide Stufen: Audio rein, gemeinter Text raus.

    [mode] "off" ueberspringt Stufe 2 vollstaendig -- dann kostet das Diktat
    nur die Erkennung, und der Text kommt so, wie er gesprochen wurde.
    """
    asr = await transcribe(audio=audio, language=language, prompt=prompt,
                           save=save, note=note, authorization=authorization)
    sem = semantic.polish(asr["text"], glossary=load_glossary(),
                          context=context, model=model, mode=mode)
    asr["raw_text"] = asr["text"]
    asr["text"] = sem["text"]
    asr["timing"]["llm_s"] = sem["llm_s"]
    asr["timing"]["total_s"] = round(asr["timing"]["asr_s"] + sem["llm_s"], 3)
    asr["llm"] = {k: v for k, v in sem.items() if k != "text"}
    return asr


@app.get("/app")
def apk():
    """Liefert die gebaute Tastatur-App aus -- Installation per Browser auf
    dem Handy, ohne Kabel und ohne adb."""
    path = Path(os.environ.get(
        "STENO_APK",
        Path.home() / "stenograf-android/app/build/outputs/apk/debug/app-debug.apk"))
    if not path.exists():
        raise HTTPException(status_code=404, detail="noch keine APK gebaut")
    return FileResponse(path, media_type="application/vnd.android.package-archive",
                        filename="stenograf.apk")


@app.get("/")
def index():
    return FileResponse(STATIC_DIR / "index.html")


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(
        app,
        host=os.environ.get("STENO_HOST", "0.0.0.0"),
        port=int(os.environ.get("STENO_PORT", "8760")),
        log_level="warning",
    )
