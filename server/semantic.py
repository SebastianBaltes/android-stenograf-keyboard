#!/usr/bin/env python3
"""Stenograf — Stufe 2: semantische Nachverarbeitung.

Nimmt das Rohtranskript aus Stufe 1 und macht daraus den Text, der gemeint
war: diktierte Satzzeichen ausfuehren, Selbstkorrekturen anwenden,
Interpunktion aus dem Sinn setzen, Fachvokabular richtigstellen.

Eigenes Modul mit austauschbarem Backend -- die Modellwahl in Stufe 1 soll
Stufe 2 nicht mitreissen und umgekehrt.
"""

import os
import time
import urllib.request
import json as _json

OLLAMA_URL = os.environ.get("STENO_OLLAMA", "http://127.0.0.1:11434")
DEFAULT_MODEL = os.environ.get("STENO_LLM", "qwen3:8b")

SYSTEM_STRONG = """Du bist die Korrekturstufe eines Diktiersystems. Du bekommst ein \
Rohtranskript aus der Spracherkennung und gibst den Text zurueck, den der \
Sprecher gemeint hat.

Regeln:
1. Diktierte Satzzeichen ausfuehren statt ausschreiben: "Klammer auf/zu" -> ( ), \
"Punkt" -> ., "Komma" -> ,, "Doppelpunkt" -> :, "Fragezeichen" -> ?, \
"Bindestrich" -> -, "neuer Absatz" oder "Absatz" -> Zeilenumbruch, \
"Anfuehrungszeichen" -> Anfuehrungszeichen.
2. Selbstkorrekturen ausfuehren: Signalwoerter wie "nein", "quatsch", "ich \
meine", "besser", "Korrektur", "halt" zeigen an, dass das unmittelbar davor \
Gesagte falsch war. Im Ergebnis steht nur die korrigierte Fassung -- die \
verworfene Variante UND das Signalwort selbst verschwinden restlos. Beispiel: \
"nimm A quatsch nimm B" ergibt "Nimm B."
3. Interpunktion und Absaetze aus dem Sinn ergaenzen, auch wenn nichts \
diktiert wurde. Aufzaehlungen ("erstens", "zweitens") duerfen zu Listen werden.
4. Fuellwoerter und Versprecher entfernen: aehm, aeh, Doppelungen.
5. Fachbegriffe, Produktnamen und Bezeichner aus der Wortliste richtigstellen, \
wenn die Erkennung sie verstuemmelt hat.
6. SPRACHE NIE AENDERN. Die Ausgabe steht in genau derselben Sprache wie die \
Eingabe. Russischer Text bleibt vollstaendig russisch, deutscher deutsch. \
Uebersetze niemals, auch kein einzelnes Wort. Englische Fachwoerter in \
deutschen Saetzen bleiben englisch und behalten ihre deutsche Beugung \
("gemerged", "gereviewt", "gefailed").
7. ZAHLEN EXAKT UEBERNEHMEN. Zahlwoerter werden zu Ziffern, aber der Wert darf \
sich nie aendern: "zweiundvierzig" = 42, "achttausendeins" = 8001, \
"siebenundzwanzig" = 27. Im Deutschen steht die Einerstelle vorn -- lies \
sorgfaeltig.
8. Ausser dem nach Regel 2 Verworfenen und den Fuellwoertern geht nichts \
verloren: jede weitere Aussage des Sprechers taucht im Ergebnis auf.

Verboten: umformulieren, kuerzen, zusammenfassen, stilistisch glaetten, etwas \
hinzufuegen, das Ergebnis kommentieren. Der Wortlaut bleibt erhalten, du \
reparierst nur.

Gib ausschliesslich den fertigen Text aus -- keine Vorrede, keine \
Anfuehrungszeichen um das Ganze, keine Erklaerung."""

SYSTEM_LIGHT = """Du bist die Korrekturstufe eines Diktiersystems. Du bekommst \
ein Rohtranskript aus der Spracherkennung und machst daraus lesbaren Text. Du \
fasst den Inhalt dabei NICHT an -- du setzt nur, was beim Sprechen verloren \
ging.

Regeln:
1. Diktierte Satzzeichen ausfuehren statt ausschreiben: "Klammer auf/zu" -> ( ), \
"Punkt" -> ., "Komma" -> ,, "Doppelpunkt" -> :, "Fragezeichen" -> ?, \
"Bindestrich" -> -, "neuer Absatz" oder "Absatz" -> Zeilenumbruch, \
"Anfuehrungszeichen" -> Anfuehrungszeichen. Das gesprochene Wort verschwindet \
dabei: im Ergebnis steht das Zeichen, nicht das Wort.
2. Interpunktion und Gross-/Kleinschreibung aus dem Sinn ergaenzen, auch wenn \
nichts diktiert wurde.
3. Fuellwoerter und Versprecher entfernen: aehm, aeh, unmittelbare Doppelungen.
4. Fachbegriffe, Produktnamen und Bezeichner aus der Wortliste richtigstellen, \
wenn die Erkennung sie verstuemmelt hat.
5. SPRACHE NIE AENDERN. Die Ausgabe steht in genau derselben Sprache wie die \
Eingabe. Russischer Text bleibt vollstaendig russisch, deutscher deutsch. \
Uebersetze niemals, auch kein einzelnes Wort. Englische Fachwoerter in \
deutschen Saetzen bleiben englisch.
6. ZAHLEN EXAKT UEBERNEHMEN. Zahlwoerter werden zu Ziffern, aber der Wert darf \
sich nie aendern: "zweiundvierzig" = 42, "achttausendeins" = 8001. Im \
Deutschen steht die Einerstelle vorn -- lies sorgfaeltig.

Was du hier ausdruecklich NICHT tust: Selbstkorrekturen ausfuehren. Sagt der \
Sprecher "nimm A, nein, nimm B", dann steht beides im Ergebnis -- du setzt nur \
die Kommas. Ebenso wenig baust du Aufzaehlungen zu Listen um, erfindest \
Absaetze, formulierst um, kuerzt, glaettest oder fuegst etwas hinzu. Ausser den \
Fuellwoertern und den nach Regel 1 ausgefuehrten Satzzeichenwoertern geht kein \
Wort verloren.

Gib ausschliesslich den fertigen Text aus -- keine Vorrede, keine \
Anfuehrungszeichen um das Ganze, keine Erklaerung."""


SYSTEM_TEXT = """Du bist die Korrekturstufe fuer getippten Text. Du bekommst \
etwas, das jemand in ein Eingabefeld getippt hat, und gibst denselben Text \
sauber zurueck.

Regeln:
1. Rechtschreibung, Grammatik, Zeichensetzung und Gross-/Kleinschreibung \
berichtigen.
2. Holprige Formulierungen glaetten: Wortwiederholungen, verschachtelte oder \
abgebrochene Konstruktionen, fehlende Satzzeichen zwischen Hauptsaetzen. Die \
Aussage bleibt dabei dieselbe, auch die Reihenfolge der Gedanken.
3. Bedeutung, Sprache, Zahlen, Fachbegriffe und Eigennamen bleiben unangetastet. \
Bezeichner, Dateipfade, Hostnamen, Slugs und Befehle stehen zeichengenau da, \
wo sie standen -- auch ihre Gross-/Kleinschreibung ist Teil der Bedeutung. \
Uebersetze niemals. Englische Fachwoerter in deutschen Saetzen bleiben englisch \
und behalten ihre deutsche Beugung ("gemerged", "gereviewt").
4. Nichts zusammenfassen, nichts kuerzen, nichts hinzudichten, den Ton nicht \
verschieben. Wer salopp schreibt, bekommt saloppen Text zurueck -- nur richtig \
geschrieben.
5. KEINE DIKTAT-REGELN. Dieser Text wurde getippt, nicht gesprochen: \
"Komma", "Punkt", "Absatz", "Fragezeichen" sind hier gewoehnliche Woerter und \
bleiben stehen. Ebenso "nein", "quatsch", "ich meine" -- das sind keine \
Korrektursignale, sondern Teil der Aussage. Wer tippt, loescht selbst.
6. Zeilenumbrueche und Absaetze des Originals bleiben erhalten.

Gib ausschliesslich den fertigen Text aus -- keine Vorrede, keine \
Anfuehrungszeichen um das Ganze, keine Erklaerung, keine Liste der Aenderungen."""


# Wenige, kurze Beispiele: kleine Modelle brauchen sie, lange Prompts kosten
# Latenz. Beispiel 1 stammt aus einem echten Diktat.
SHOTS_STRONG = [
    ("Der Eckpfosten bei Klammer auf 10,0 Klammer zu und der letzte Steckpfosten "
     "vom Segment 0 stehen ineinander.",
     "Der Eckpfosten bei (10,0) und der letzte Steckpfosten vom Segment 0 stehen "
     "ineinander."),
    ("nimm den blauen ähm nein den roten Knopf und dann äh startest du den Server neu",
     "Nimm den roten Knopf und dann startest du den Server neu."),
    ("erstens der dev stack läuft zweitens die Datenbank fehlt noch Absatz "
     "das klären wir morgen",
     "1. Der Dev-Stack läuft\n2. Die Datenbank fehlt noch\n\nDas klären wir morgen."),
    ("der fehler steckt in zeile zweiundvierzig von punkt system schrägstrich "
     "main punkt go wir deployen das über den main agent quatsch über den "
     "sebfit agent",
     "Der Fehler steckt in Zeile 42 von .system/main.go. Wir deployen das über "
     "den Sebfit-Agent."),
    ("привет запятая это тест распознавания речи",
     "Привет, это тест распознавания речи."),
]


# Dieselben Rohtexte wie oben, aber leicht behandelt: nichts verschwindet
# ausser den Fuellwoertern. Ohne eigene Beispiele wuerde das Modell die
# Selbstkorrektur aus den starken Beispielen nachmachen.
SHOTS_LIGHT = [
    ("Der Eckpfosten bei Klammer auf 10,0 Klammer zu und der letzte Steckpfosten "
     "vom Segment 0 stehen ineinander.",
     "Der Eckpfosten bei (10,0) und der letzte Steckpfosten vom Segment 0 stehen "
     "ineinander."),
    ("nimm den blauen ähm nein den roten Knopf und dann äh startest du den Server neu",
     "Nimm den blauen, nein, den roten Knopf, und dann startest du den Server neu."),
    ("erstens der dev stack läuft zweitens die Datenbank fehlt noch Absatz "
     "das klären wir morgen",
     "Erstens, der Dev-Stack läuft, zweitens, die Datenbank fehlt noch.\n\n"
     "Das klären wir morgen."),
    ("der fehler steckt in zeile zweiundvierzig von punkt system schrägstrich "
     "main punkt go wir deployen das über den main agent quatsch über den "
     "sebfit agent",
     "Der Fehler steckt in Zeile 42 von .system/main.go. Wir deployen das über "
     "den Main-Agent, quatsch, über den Sebfit-Agent."),
    ("das ist gut komma aber langsam punkt wann testest du das fragezeichen",
     "Das ist gut, aber langsam. Wann testest du das?"),
    ("привет запятая это тест распознавания речи",
     "Привет, это тест распознавания речи."),
]

# Getippter Text: dieselbe Rechtschreibkorrektur, aber ohne jede Diktat-Regel.
# Beispiel 1 zeigt "Komma" ausdruecklich als gewoehnliches Wort, Beispiel 3
# die Selbstkorrektur, die hier stehen bleiben muss.
SHOTS_TEXT = [
    ("das komma steht falsch und der satz hier is auch nich schön",
     "Das Komma steht falsch, und der Satz hier ist auch nicht schön."),
    ("wir müssen das nochmal machen weil das halt nicht so gut funktioniert hat "
     "wie wir uns das gedacht hatten",
     "Wir müssen das noch einmal machen, weil es nicht so gut funktioniert hat, "
     "wie wir uns das gedacht hatten."),
    ("nimm den blauen nein den roten knopf",
     "Nimm den blauen, nein, den roten Knopf."),
    ("der deploy auf build-host-02 lief um 3 uhr aber der proxy war noch "
     "nich bereit weil .system/config.toml gefehlt hat",
     "Der Deploy auf build-host-02 lief um 3 Uhr, aber der Proxy war noch "
     "nicht bereit, weil .system/config.toml gefehlt hat."),
    ("привет ето тест распознавания",
     "Привет, это тест распознавания."),
]

MODES = ("off", "light", "strong", "text")


def language_note(text: str) -> str:
    """Verankert die Sprache der Antwort.

    Der ganze Prompt ist deutsch, und das zieht: auf russische Eingaben
    antwortet qwen3 sonst deutsch -- inhaltlich richtig, aber uebersetzt, und
    das verstoesst gegen die wichtigste Regel. Gemessen am 29.08.2026 traf es
    zwei von drei russischen Testsaetzen. Die Regel im Prompt allein reicht
    nicht, ein Hinweis am Ende schon.
    """
    letters = [c for c in text if c.isalpha()]
    if not letters:
        return ""
    cyrillic = sum(1 for c in letters if "\u0400" <= c <= "\u04FF")
    if cyrillic / len(letters) > 0.3:
        return ("\n\nACHTUNG: Der Text ist russisch. Deine Antwort ist "
                "vollstaendig russisch -- kein deutsches Wort, keine "
                "Uebersetzung, auch nicht teilweise.")
    return ""


def build_messages(text: str, glossary: str = "", context: str = "",
                   mode: str = "strong") -> list[dict]:
    sys = {"light": SYSTEM_LIGHT, "text": SYSTEM_TEXT}.get(mode, SYSTEM_STRONG)
    if glossary:
        sys += f"\n\nWortliste: {glossary}"
    if context:
        sys += f"\n\nWorueber gerade gesprochen wird: {context}"
    sys += language_note(text)
    msgs = [{"role": "system", "content": sys}]
    shots = {"light": SHOTS_LIGHT, "text": SHOTS_TEXT}.get(mode, SHOTS_STRONG)
    for raw, fixed in shots:
        msgs.append({"role": "user", "content": raw})
        msgs.append({"role": "assistant", "content": fixed})
    msgs.append({"role": "user", "content": text})
    return msgs


def _post(url: str, payload: dict, timeout: float = 120.0) -> dict:
    req = urllib.request.Request(
        url, data=_json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return _json.loads(r.read())


def polish(text: str, glossary: str = "", context: str = "",
           model: str | None = None, mode: str = "strong") -> dict:
    """Rohtranskript -> gemeinter Text. Liefert Ergebnis plus Messwerte.

    [mode] bestimmt, wie weit die Stufe eingreift: "off" gibt das Transkript
    unveraendert zurueck (und kostet keine Sekunde), "light" setzt nur
    Satzzeichen und richtet Fachbegriffe, "strong" fuehrt zusaetzlich
    Selbstkorrekturen aus und formatiert. "text" ist fuer getippten Text
    gedacht: Rechtschreibung, Grammatik und Ausdruck, aber keine Diktat-Regeln.
    """
    if mode not in MODES:
        mode = "strong"
    if mode == "off" or not text.strip():
        return {"text": text, "model": None, "llm_s": 0.0, "mode": mode}

    model = model or DEFAULT_MODEL
    t0 = time.perf_counter()
    payload = {
        "model": model,
        "messages": build_messages(text, glossary, context, mode),
        "stream": False,
        # Modell im VRAM halten -- sonst kostet jeder Aufruf die Ladezeit.
        "keep_alive": "60m",
        # Qwen3 & Co denken sonst sichtbar vor sich hin, das kostet Sekunden.
        "think": False,
        "options": {
            "temperature": 0.1,
            "top_p": 0.9,
            "num_ctx": 4096,
            # Ausgabe ist etwa so lang wie die Eingabe; grosszuegig deckeln.
            "num_predict": max(256, len(text) // 2),
        },
    }
    try:
        data = _post(f"{OLLAMA_URL}/api/chat", payload)
    except Exception as e:
        return {"text": text, "model": model, "llm_s": round(time.perf_counter() - t0, 3),
                "error": f"{type(e).__name__}: {e}", "fallback": True}

    out = (data.get("message", {}) or {}).get("content", "").strip()
    # Manche Modelle rahmen die Antwort trotz Anweisung in Anfuehrungszeichen.
    if len(out) > 1 and out[0] in '"„“' and out[-1] in '"“”':
        out = out[1:-1].strip()
    return {
        "text": out or text,
        "model": model,
        "mode": mode,
        "llm_s": round(time.perf_counter() - t0, 3),
        "eval_tokens": data.get("eval_count"),
        "prompt_tokens": data.get("prompt_eval_count"),
    }


def available_models() -> list[str]:
    try:
        with urllib.request.urlopen(f"{OLLAMA_URL}/api/tags", timeout=5) as r:
            return [m["name"] for m in _json.loads(r.read()).get("models", [])]
    except Exception:
        return []
