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
import hmac
import logging
import threading
from contextlib import asynccontextmanager, contextmanager
from pathlib import Path
from typing import NamedTuple

from fastapi import FastAPI, UploadFile, File, Form, HTTPException, Header
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from faster_whisper import WhisperModel

import semantic

MODEL_NAME = os.environ.get("STENO_MODEL", "large-v3-turbo")
DEVICE = os.environ.get("STENO_DEVICE", "cuda")
COMPUTE = os.environ.get("STENO_COMPUTE", "float16")
TOKEN = os.environ.get("STENO_TOKEN", "")
# Ein Token je Konsument, damit sich Zugriffe zuordnen und einzeln
# widerrufen lassen. Format je Zeile: name:token
TOKENS_PATH = Path(os.environ.get("STENO_TOKENS", Path(__file__).parent / "tokens.txt"))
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


# Kleiner heisst dringender. INTERACTIVE ist, wo jemand auf den Text wartet
# und die Hand ueber der Tastatur haelt; BATCH ist Arbeit, die auch eine
# Transkription spaeter fertig sein darf.
INTERACTIVE = 0
BATCH = 1
PRIOS = {"interactive": INTERACTIVE, "batch": BATCH}


def parse_prio(value: str | None) -> int | None:
    """Name oder Zahl zu einer Prioritaet. None, wenn nicht zu deuten."""
    v = (value or "").strip().lower()
    if v in PRIOS:
        return PRIOS[v]
    return int(v) if v.isdigit() else None


def prio_name(prio: int) -> str:
    return next((n for n, v in PRIOS.items() if v == prio), str(prio))


class Caller(NamedTuple):
    """Wer anruft und wie dringend es beim Token hinterlegt ist."""
    name: str
    prio: int = INTERACTIVE


def load_tokens() -> dict[str, Caller]:
    """token -> Konsument. Bei jedem Request frisch gelesen, damit ein neues
    Projekt ohne Neustart dazukommt oder verschwindet.

    Eine Zeile ist `name:token` oder `name:token:prioritaet`; das Token selbst
    darf deshalb keinen Doppelpunkt enthalten.
    """
    known: dict[str, Caller] = {}
    if TOKEN:
        known[TOKEN] = Caller("default")
    try:
        for line in TOKENS_PATH.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or ":" not in line:
                continue
            fields = [f.strip() for f in line.split(":")]
            name, tok = fields[0], fields[1]
            if not tok:
                continue
            prio = parse_prio(fields[2]) if len(fields) > 2 and fields[2] else INTERACTIVE
            if prio is None:
                log.warning("tokens.txt: unbekannte Prioritaet fuer %s, nehme interactive", name)
                prio = INTERACTIVE
            known[tok] = Caller(name or "?", prio)
    except FileNotFoundError:
        pass
    return known


def check_token(auth: str | None) -> Caller:
    """Liefert den Aufrufer. Ohne jedes Token ist der Dienst offen -- das ist
    eine bewusste Entscheidung des Betreibers, keine Panne."""
    known = load_tokens()
    if not known:
        return Caller("offen")
    got = (auth or "").removeprefix("Bearer ").strip()
    for tok, caller in known.items():
        # Zeitkonstanter Vergleich: ein Dict-Lookup verraet ueber die Laufzeit,
        # wie viele Zeichen stimmen.
        if hmac.compare_digest(got, tok):
            return caller
    raise HTTPException(status_code=401, detail="ungueltiges Token")


def resolve_prio(caller: Caller, requested: str | None) -> int:
    """Prioritaet dieses Aufrufs. Das Token setzt die Obergrenze: ein Konsument
    darf sich selbst zurueckstellen, aber nicht vordraengeln."""
    if not requested:
        return caller.prio
    want = parse_prio(requested)
    if want is None:
        raise HTTPException(
            status_code=400,
            detail=f"unbekannte Prioritaet {requested!r}, erlaubt: "
                   + ", ".join(PRIOS))
    return max(caller.prio, want)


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
        "queue_depth": _gpu.depth(),
        "llm_queue_depth": _llm.depth(),
    }


class PriorityLock:
    """Ein Platz an der GPU, vergeben nach Dringlichkeit statt nach Ankunft.

    Zwei gleichzeitige Laeufe auf derselben Karte machen beide langsamer, statt
    einen frueher fertigzustellen -- wer wartet, wartet also in dieser Schlange
    und nicht im Event-Loop. Wird ein Platz frei, bekommt ihn der dringendste
    Wartende. Laufende Arbeit wird nie unterbrochen: ein Diktat wartet damit
    hoechstens eine Transkription lang, egal wie voll die Schlange ist.

    Gegen das Verhungern von Stapelarbeit unter einem Strom von Diktaten zaehlt
    Wartezeit gegen die Prioritaet -- nach [aging_s] Sekunden ist ein Wartender
    eine Stufe aufgerueckt.
    """

    def __init__(self, aging_s: float = 60.0):
        self._m = threading.Lock()
        self._busy = False
        self._waiting: list[tuple[int, int, float, threading.Event]] = []
        self._seq = 0
        self._aging_s = aging_s

    def acquire(self, prio: int = INTERACTIVE) -> None:
        with self._m:
            if not self._busy:
                self._busy = True
                return
            self._seq += 1
            entry = (prio, self._seq, time.monotonic(), threading.Event())
            self._waiting.append(entry)
        entry[3].wait()

    def release(self) -> None:
        with self._m:
            if not self._waiting:
                self._busy = False
                return
            now = time.monotonic()
            # Wartezeit rechnet gegen die Prioritaet, bei Gleichstand gewinnt,
            # wer laenger da ist.
            nxt = min(self._waiting,
                      key=lambda w: (w[0] - (now - w[2]) / self._aging_s, w[1]))
            self._waiting.remove(nxt)
            # _busy bleibt True: der Platz wandert direkt weiter, damit sich
            # kein Dritter dazwischenschiebt.
            nxt[3].set()

    @contextmanager
    def slot(self, prio: int = INTERACTIVE):
        self.acquire(prio)
        try:
            yield
        finally:
            self.release()

    def depth(self) -> int:
        with self._m:
            return len(self._waiting)


# Zwei getrennte Schlangen, weil beide Stufen unabhaengig voneinander laufen
# koennen: Stufe 1 auf der Karte, Stufe 2 in ollama. Ollama arbeitet seine
# Anfragen selbst nacheinander ab (gemessen: einzeln 0,47 s, drei parallel
# 0,32/0,64/0,95 s), aber der Reihe nach -- ein Diktat kaeme sonst hinter einem
# Stapel zu stehen, ohne dass wir es sehen oder aendern koennen.
_gpu = PriorityLock()
_llm = PriorityLock()


def run_polish(prio: int, **kw) -> dict:
    """Stufe 2 durch die Schlange. Ergaenzt Wartezeit und Prioritaet."""
    t_queue = time.perf_counter()
    with _llm.slot(prio):
        t_start = time.perf_counter()
        out = semantic.polish(**kw)
    out["queue_s"] = round(t_start - t_queue, 3)
    out["priority"] = prio_name(prio)
    return out


def run_transcribe(raw: bytes, filename: str = "a.webm", language: str | None = None,
                   prompt: str | None = None, save: str | None = None,
                   note: str | None = None, who: str = "?",
                   prio: int = INTERACTIVE, t_recv: float | None = None) -> dict:
    """Stufe 1 ohne HTTP-Beiwerk.

    Blockiert waehrend der Erkennung -- gehoert deshalb in einen Worker-Thread
    und nicht in eine async-Route. FastAPI erledigt das von selbst, solange die
    aufrufende Route mit `def` und nicht mit `async def` deklariert ist.
    """
    if state["model"] is None:
        raise HTTPException(status_code=503, detail="Modell nicht geladen")
    if not raw:
        raise HTTPException(status_code=400, detail="leeres Audio")

    t_recv = time.perf_counter() if t_recv is None else t_recv
    t_queue = time.perf_counter()
    initial_prompt = prompt if prompt is not None else load_glossary()
    with _gpu.slot(prio):
        t_start = time.perf_counter()
        # faster-whisper dekodiert per PyAV direkt aus dem Puffer -- WebM/Opus,
        # M4A, WAV. Kein ffmpeg-Subprozess, das spart einen Prozessstart Latenz.
        segments, info = state["model"].transcribe(
            io.BytesIO(raw),
            language=language or None,
            initial_prompt=initial_prompt or None,
            beam_size=5,
            vad_filter=True,
            vad_parameters={"min_silence_duration_ms": 300},
            condition_on_previous_text=False,
        )
        # Gerechnet wird erst beim Iterieren, nicht beim Aufruf: der Generator
        # muss deshalb noch innerhalb des Semaphors geleert werden.
        parts = [
            {"start": round(seg.start, 2), "end": round(seg.end, 2),
             "text": seg.text.strip()}
            for seg in segments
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
            "upload_s": round(t_queue - t_recv, 3),
            "queue_s": round(t_start - t_queue, 3),
            "priority": prio_name(prio),
            "asr_s": round(asr_s, 3),
            "rtf": round(asr_s / audio_s, 3) if audio_s else None,
        },
        "bytes": len(raw),
    }
    if save and save.lower() not in ("0", "false", ""):
        RECORD_DIR.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y%m%d-%H%M%S")
        ext = (filename or "a.webm").rsplit(".", 1)[-1][:5] or "webm"
        (RECORD_DIR / f"{stamp}.{ext}").write_bytes(raw)
        meta = dict(result, note=note or "", file=f"{stamp}.{ext}")
        (RECORD_DIR / f"{stamp}.json").write_text(
            json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
        result["saved"] = stamp

    log.info(
        "[%s] %.1fs audio -> %.2fs asr (rtf %.3f, wartete %.2fs als %s) | %s",
        who, audio_s, asr_s, asr_s / audio_s if audio_s else 0,
        result["timing"]["queue_s"], prio_name(prio), text[:80],
    )
    return result


@app.post("/transcribe")
def transcribe(
    audio: UploadFile = File(...),
    language: str | None = Form(None),
    prompt: str | None = Form(None),
    save: str | None = Form(None),
    note: str | None = Form(None),
    priority: str | None = Form(None),
    authorization: str | None = Header(None),
):
    caller = check_token(authorization)
    t_recv = time.perf_counter()
    return run_transcribe(audio.file.read(), filename=audio.filename or "a.webm",
                          language=language, prompt=prompt, save=save, note=note,
                          who=caller.name, prio=resolve_prio(caller, priority),
                          t_recv=t_recv)


@app.post("/polish")
def polish_only(
    text: str = Form(...),
    context: str = Form(""),
    model: str | None = Form(None),
    mode: str = Form("strong"),
    priority: str | None = Form(None),
    authorization: str | None = Header(None),
):
    """Stufe 2 isoliert -- damit sich die semantische Schicht ohne Mikrofon
    gegen die Testmenge messen laesst."""
    caller = check_token(authorization)
    out = run_polish(resolve_prio(caller, priority), text=text,
                     glossary=load_glossary(), context=context,
                     model=model, mode=mode)
    log.info("[%s] polish mode=%s %d Zeichen -> %.2fs (wartete %.2fs als %s)",
             caller.name, mode, len(text), out["llm_s"], out["queue_s"],
             out["priority"])
    return out


@app.post("/correct")
def correct(
    text: str = Form(...),
    context: str = Form(""),
    model: str | None = Form(None),
    priority: str | None = Form(None),
    authorization: str | None = Header(None),
):
    """Getippten Text korrigieren: Rechtschreibung, Grammatik, Ausdruck.

    Fuer einen Korrektur-Knopf im Editor. Gleiche Antwort wie
    /polish, nur ohne die Diktat-Sonderregeln -- "Komma" und "nein" sind hier
    gewoehnliche Woerter. Identisch zu /polish mit mode=text.
    """
    caller = check_token(authorization)
    out = run_polish(resolve_prio(caller, priority), text=text,
                     glossary=load_glossary(), context=context,
                     model=model, mode="text")
    log.info("[%s] correct %d Zeichen -> %.2fs (wartete %.2fs als %s)",
             caller.name, len(text), out["llm_s"], out["queue_s"],
             out["priority"])
    return out


@app.post("/dictate")
def dictate(
    audio: UploadFile = File(...),
    language: str | None = Form(None),
    prompt: str | None = Form(None),
    save: str | None = Form(None),
    note: str | None = Form(None),
    context: str = Form(""),
    model: str | None = Form(None),
    mode: str = Form("strong"),
    priority: str | None = Form(None),
    authorization: str | None = Header(None),
):
    """Beide Stufen: Audio rein, gemeinter Text raus.

    [mode] "off" ueberspringt Stufe 2 vollstaendig -- dann kostet das Diktat
    nur die Erkennung, und der Text kommt so, wie er gesprochen wurde.
    """
    caller = check_token(authorization)
    prio = resolve_prio(caller, priority)
    t_recv = time.perf_counter()
    asr = run_transcribe(audio.file.read(), filename=audio.filename or "a.webm",
                         language=language, prompt=prompt, save=save, note=note,
                         who=caller.name, prio=prio, t_recv=t_recv)
    sem = run_polish(prio, text=asr["text"], glossary=load_glossary(),
                     context=context, model=model, mode=mode)
    asr["raw_text"] = asr["text"]
    asr["text"] = sem["text"]
    asr["timing"]["llm_s"] = sem["llm_s"]
    asr["timing"]["llm_queue_s"] = sem["queue_s"]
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
