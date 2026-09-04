# Stenograf

Eine Android-Tastatur, die Diktate nicht nur hört, sondern versteht.
Spracherkennung und ein Sprachmodell laufen auf dem eigenen Rechner im
eigenen Netz — kein Cloud-Dienst, kein Konto, keine Audiodaten bei Dritten.

> **In short (English):** Stenograf is a self-hosted Android keyboard (IME)
> for semantic dictation. Speech recognition (faster-whisper) and a local LLM
> (ollama) run on your own machine; the phone talks to it over your private
> network. Audio never leaves your infrastructure. Code comments and docs are
> in German — the system is built for German dictation with English technical
> vocabulary mixed in, plus a Russian layout.

## Das Problem

Gängige Diktierfunktionen hören Laute und schreiben Wörter, aber sie
verstehen nicht, was gemeint ist:

* „nimm den blauen — nein, den roten Knopf" landet wörtlich im Text, statt
  dass die Korrektur ausgeführt wird.
* Satzzeichen muss man diktieren, sonst fehlen sie. Absätze entstehen nie.
* Fachbegriffe, Produktnamen, Dateipfade und Bezeichner werden zu
  Lautmalerei.
* Deutsch mit englischen Fachwörtern — der Normalfall — ist genau der Fall,
  an dem die Erkennung scheitert.

Gutes Diktat braucht **zwei Stufen**: akustische Erkennung *und* ein
Sprachmodell, das das Rohergebnis versteht, korrigiert, formatiert und
Korrekturanweisungen ausführt. Stufe zwei fehlt in den üblichen Lösungen.
Genau dort liegt der Hebel dieses Projekts.

## Aufbau

Android-Tastatur ──HTTPS (eigenes Netz)──> Dienst auf dem ASR-Rechner
├─ Stufe 1: faster-whisper
│            large-v3-turbo, CUDA
└─ Stufe 2: ollama, qwen3:8b

Beide Stufen sind getrennte, austauschbare Teile: die Modellwahl in Stufe 1
zieht Stufe 2 nicht mit. Stufe 2 lässt sich über `/polish` auch ohne Mikrofon
testen, Stufe 1 über `/transcribe` ohne Sprachmodell.

android/   Die Tastatur (Kotlin, InputMethodService)
server/    Der Dienst (Python, FastAPI)
client/    Aufnahme-Oberfläche im Browser, zum Ausprobieren ohne App
docs/      Entwicklungsstand, Messwerte, gelöste Fallstricke

## Voraussetzungen

**Rechner:** Linux, NVIDIA-GPU mit CUDA 12 (getestet: RTX 4070, Python 3.12).
CPU-Betrieb geht über `STENO_DEVICE=cpu`, ist aber deutlich langsamer — ein
Raspberry Pi 4 brauchte für 11 s Audio 6,7 s mit `tiny` und 15,2 s mit
`base`, damit ist Diktat unbrauchbar.

**Handy:** Android 10 oder neuer (`minSdk 29`).

**Netz:** Die App spricht **HTTPS** — Android blockiert unverschlüsseltes
HTTP seit Android 9. Der Dienst selbst hört auf Klartext-HTTP; die
Verschlüsselung übernimmt ein Reverse-Proxy. Mit Tailscale genügt eine Zeile:

tailscale serve --bg --https\=8443 [http://127.0.0.1:8760](http://127.0.0.1:8760)

Damit ist der Dienst unter `https://<rechner>.<tailnet>.ts.net:8443` nur
innerhalb des eigenen Tailnets erreichbar. Jeder andere HTTPS-Proxy
(Caddy, nginx) tut es genauso.

## Dienst einrichten

cd server
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
openssl rand -hex 16 > .token        # gemeinsames Geheimnis mit der App
./run.sh                             # oder run-fg.sh unter systemd

Sprachmodell für Stufe 2:

ollama pull qwen3:8b

Prüfen:

curl -H "Authorization: Bearer $(cat server/.token)"&#x20;
[http://127.0.0.1:8760/health](http://127.0.0.1:8760/health)

Als Dienst dauerhaft laufen lassen (ohne root, per systemd `--user`):

cp server/stenograf.service server/ollama.service \~/.config/systemd/user/
loginctl enable-linger "$USER"       # startet auch ohne Anmeldung
systemctl --user enable --now ollama stenograf

Die Units erwarten den Dienst in `~/stenograf` und ollama in `~/ollama`;
sonst die Pfade darin anpassen.

### Einstellknöpfe

Alles über Umgebungsvariablen, Vorgabewerte in Klammern:

| Variable                                              | Wirkung                                              |
| ----------------------------------------------------- | ---------------------------------------------------- |
| `STENO_MODEL` (`large-v3-turbo`)                      | Whisper-Modell                                       |
| `STENO_DEVICE` (`cuda`) / `STENO_COMPUTE` (`float16`) | Rechenwerk und Genauigkeit                           |
| `STENO_LLM` (`qwen3:8b`)                              | Modell für Stufe 2                                   |
| `STENO_OLLAMA` (`http://127.0.0.1:11434`)             | Adresse von ollama                                   |
| `STENO_TOKEN`                                         | Bearer-Token; leer heißt **keine** Authentifizierung |
| `STENO_TOKENS` (`server/tokens.txt`)                  | ein Token je Konsument, siehe unten |
| `STENO_GLOSSARY` (`server/glossary.txt`)              | Fachvokabular, siehe unten                           |
| `STENO_RECORDINGS` (`server/recordings/`)             | Ablage für gespeicherte Diktate                      |
| `STENO_HOST` / `STENO_PORT` (`0.0.0.0` / `8760`)      | Adresse des Dienstes                                 |
| `STENO_APK`                                           | Pfad zur APK, die `GET /app` ausliefert              |

**Fachvokabular:** `server/glossary.txt` ist eine kurze, kommagetrennte Liste
eigener Begriffe — Produktnamen, Rechnernamen, Bezeichner. Sie geht als
`initial_prompt` in die Erkennung und außerdem in Stufe 2. Whisper deckelt
bei 224 Tokens, die Datei bleibt deshalb kurz; sie wird bei jedem Request neu
gelesen, Nachtragen wirkt also ohne Neustart.

## Mehrere Projekte am selben Dienst

Der Dienst ist auf mehrere Nutzer ausgelegt: die Routen laufen in einem
Threadpool, und nur die eigentliche Rechenarbeit ist serialisiert. Ein langes
Diktat blockiert also nicht den ganzen Dienst, sondern nur die nächste
Erkennung — und wie lange die gewartet hat, steht als `queue_s` in der
Antwort.

    Drei Transkriptionen gleichzeitig, dieselbe Aufnahme (7,9 s Audio):
      Lauf 1: Schlange 0,000 s, ASR 0,441 s
      Lauf 2: Schlange 0,441 s, ASR 0,296 s
      Lauf 3: Schlange 0,737 s, ASR 0,295 s
      /health nebenher: 0,001 s

Jeder Konsument bekommt ein eigenes Token in `server/tokens.txt`
(`name:token` je Zeile, Vorlage in `tokens.txt.example`). Das hat zwei
Vorteile gegenüber einem geteilten Geheimnis: im Log steht, wer aufgerufen hat
(`[newpulous] polish mode=off …`), und ein einzelner Zugang lässt sich
streichen, ohne alle anderen anzufassen. Die Datei wird bei jedem Request neu
gelesen — Eintragen und Streichen wirken ohne Neustart.

`STENO_TOKEN` bleibt daneben gültig und heißt im Log `default`, damit
bestehende Clients beim Umstieg nicht abreißen.

### Wer zuerst drankommt

Die Wartenden stehen nicht in der Reihenfolge ihrer Ankunft, sondern nach
Dringlichkeit. Es gibt zwei Stufen: `interactive` (jemand wartet mit der Hand
über der Tastatur, Voreinstellung) und `batch` (darf auch eine Transkription
später fertig sein). Angemeldet wird sie entweder pro Aufruf im Feld
`priority` oder fest am Token — dann als dritte Spalte in `tokens.txt`:

    stapelknecht:5a1c…:batch

Das Token setzt dabei die **Obergrenze**: ein Konsument darf sich selbst
zurückstellen, aber nicht vordrängeln. Wer im Stapel arbeitet, ist damit nicht
auf die Höflichkeit des Aufrufers angewiesen.

Laufende Arbeit wird nie unterbrochen. Ein Diktat wartet deshalb höchstens
eine Transkription lang, egal wie voll die Schlange ist:

    10 Stapeljobs laufen, das Diktat kommt 0,5 s später dazu (/transcribe):
      alle gleichrangig:      wartet 2,72 s, gesamt 3,02 s
      Stapel als batch:       wartet 0,11 s, gesamt 0,41 s

    8 Stapeljobs, beide Stufen (/dictate):
      alle gleichrangig:      wartet 7,08 s, gesamt 8,87 s
      Stapel als batch:       wartet 0,84 s, gesamt 2,89 s

Die 0,84 s sind kein Ausreißer: läuft nebenher das Sprachmodell auf derselben
Karte, dauert eine Transkription 1,03 s statt 0,31 s — der Daumen wartet also
genau eine laufende Erkennung ab, nicht länger.

Damit ein Stapel unter einem stetigen Strom von Diktaten nicht ewig hinten
steht, zählt Wartezeit gegen die Prioritätsstufe: nach 60 s ist ein Wartender
eine Stufe aufgerückt. Beide Stufen haben eine eigene Schlange, weil sie
unabhängig voneinander laufen — ollama arbeitet seine Anfragen zwar ohnehin
nacheinander ab (einzeln 0,47 s, drei gleichzeitig 0,32/0,64/0,95 s), aber
strikt nach Ankunft und für uns unsichtbar.

    python3 server/test_priority.py   # prüft Reihenfolge, FIFO, Alterung

## Tastatur bauen und installieren

cd android
./gradlew assembleDebug

Adresse und Token trägt man einmalig in den Einstellungen der App ein. Wer
sie lieber fest einbaut, legt vor dem Bauen `android/local.properties` an
(nicht eingecheckt):

steno.url\=https://rechner.tailnet.ts.net:8443
steno.token\=\<Inhalt von server/.token>

Aufs Handy kommt die APK per Kabel (`adb install -r app-debug.apk`) oder
über den Browser: der Dienst liefert sie unter `GET /app` aus, wenn
`STENO_APK` auf die gebaute Datei zeigt.

Danach in der App: **Mikrofon erlauben**, **Tastatur aktivieren**,
**Tastatur umschalten**. Die App zeigt Version und Zustand oben an, damit
sich „Update nicht angekommen" von „Tastatur nicht ausgewählt" unterscheiden
lässt.

## Bedienung

| Geste             | Wirkung                                                       |
| ----------------- | ------------------------------------------------------------- |
| Mikrofon antippen | Aufnahme starten, erneut antippen beendet und schickt sie los |
| Mikrofon halten   | Auswahl für Korrekturstufe und Sprache                        |
| Buchstabe halten  | Zweitbelegung (`a`→`ä`, `s`→`ß`, `e`→`€`, `ь`→`ъ`)            |
| Leertaste halten  | zu einer anderen Tastatur wechseln                            |
| Umschalt doppelt  | Feststelltaste                                                |
| `?123` → `=\<`   | zweite Symbolebene; dort liegen `<` und `>` neben der Leertaste |
| Löschen halten    | wiederholt löschen                                            |

Zeichen erscheinen beim **Aufsetzen** des Fingers, nicht beim Loslassen —
sonst gehen beim schnellen Tippen Anschläge verloren, sobald sich zwei
Finger überlappen. Getroffen wird die *nächstgelegene* Taste, damit zwischen
den Tasten keine toten Zonen liegen.

In den Einstellungen: Tastengröße 70–150 % (mit lebender Vorschau),
Vibration an/aus, Korrekturstufe.

## Korrekturstufen

Die Stufe steckt im Formularfeld `mode` und ist auf der Tastatur umschaltbar:

| `mode`   | Was passiert                                                                                                                        | Stufe 2     |
| -------- | ----------------------------------------------------------------------------------------------------------------------------------- | ----------- |
| `off`    | Rohtranskript, Stufe 2 wird übersprungen                                                                                            | 0 s         |
| `light`  | Satzzeichen (diktiert und aus dem Sinn), Groß-/Kleinschreibung, Fachbegriffe, Füllwörter raus. Selbstkorrekturen bleiben **stehen** | 0,18–0,45 s |
| `strong` | zusätzlich Selbstkorrekturen ausführen, Absätze und Listen                                                                          | 0,6–2,0 s   |
| `text`   | **getippter** Text: Rechtschreibung, Grammatik, Ausdruck. Keine Diktat-Regeln — „Komma" und „nein" sind hier gewöhnliche Wörter     | 0,2–1,0 s   |

Am selben Satz („nimm den blauen nein den roten knopf punkt"):

* `light` → „Nimm den blauen, nein, den roten Knopf."
* `strong` → „Nimm den roten Knopf."

Jede Stufe hat einen **eigenen Prompt und eigene Beispiele**. Das ist kein
Zufall: mit den starken Beispielen macht das Modell die Selbstkorrektur nach,
auch wenn der Prompt sie verbietet — Beispiele schlagen Regeln.

## Endpunkte

Alle POST-Routen nehmen `multipart/form-data` und brauchen den Header
`Authorization: Bearer <token>`.

| Route              | Zweck                                                     |
| ------------------ | --------------------------------------------------------- |
| `GET /health`      | Modellstatus, Sprachmodelle, Länge der Schlangen          |
| `POST /transcribe` | Stufe 1 allein (Rohtranskript)                            |
| `POST /polish`     | Stufe 2 allein (Text rein, Text raus)                     |
| `POST /dictate`    | beide Stufen: Audio rein, gemeinter Text raus             |
| `POST /correct`    | getippten Text korrigieren (\= `/polish` mit `mode=text`) |
| `GET /`            | Aufnahme-Oberfläche im Browser                            |
| `GET /app`         | die Tastatur als APK                                      |

Felder: `audio`, `language`, `prompt`, `context`, `model`, `mode`, `save`,
`note`, `priority`. `context` gibt dem Modell mit, worüber gerade gesprochen wird —
das löst Homophone auf und kostet rund 0,03 s.

Mit `save=1` landet das Diktat als Audio plus JSON in `recordings/` und
wächst so zur Testmenge; `server/evaluate.py` fährt diese Menge gegen
mehrere Sprachmodelle und stellt vorher/nachher samt Latenz gegenüber.

## Messwerte

| Aufbau                     | Audio | Stufe 1 | Stufe 2 | gesamt     |
| -------------------------- | ----- | ------- | ------- | ---------- |
| RTX 4070, `large-v3-turbo` | 11 s  | 0,22 s  | —       | —          |
| RTX 4070, beide Stufen     | 34 s  | 0,67 s  | 1,47 s  | **2,14 s** |
| Raspberry Pi 4, `tiny`     | 11 s  | 6,7 s   | —       | —          |
| Raspberry Pi 4, `base`     | 11 s  | 15,2 s  | —       | —          |

Stufe 2 skaliert mit der Textlänge; kurze Diktate liegen bei 0,2–0,5 s. Nach
einer Stunde Pause kostet der Kaltstart etwa 5 s Modell-Ladezeit.

`gemma3:4b` war mit 0,8 s schneller, aber inhaltlich unzuverlässig:
verschluckte Satzteile bei Selbstkorrekturen, Zahlendreher (42 → 24),
übersetzte russische Wörter. Deshalb `qwen3:8b`.

## Stand und Grenzen

Das ist ein Pilot, kein fertiges Produkt. Was noch fehlt oder klemmt:

* **Russische Grammatik wird nicht repariert.** „возьми синий нет красный
  кнопка" ergibt „Возьми красный кнопка." — die Selbstkorrektur greift, der
  falsche Kasus bleibt.
* **Kein Streaming.** Verarbeitet wird erst nach dem Loslassen.
* **Keine Wortvorschläge, keine Autokorrektur** beim Tippen.
* **TalkBack liest die Tasten nicht vor**, seit sie eigene Berührungen
  verwalten statt anklickbare Views zu sein.
* **Die Testmenge ist dünn** — zu wenige echte Aufnahmen für belastbare
  Aussagen, und noch kein Vergleich gegen Gboard auf identischem Material.
* Diktierte Satzzeichen greifen breit (auch Ausrufezeichen, Semikolon,
  Gedankenstrich), „Prozentzeichen" jedoch nicht.

Mehr dazu, samt gelöster Android-Fallstricke, in [docs/STAND.md](docs/STAND.md).

## Datenschutz

Audio und Text gehen ausschließlich an den eigenen Dienst; beteiligt sind
weder ein Cloud-Anbieter noch ein Konto. Die Routen sind über Bearer-Tokens
geschützt — sind weder `STENO_TOKEN` noch `tokens.txt` gesetzt, ist der Dienst
**offen**, wer ihn ins offene Netz stellt, sollte das bedenken. `GET /health`
antwortet bewusst ohne Token, damit Monitoring ohne Geheimnis auskommt; es
verrät die Modellnamen, sonst nichts. Mit `save=1` gespeicherte Diktate
bleiben als Audiodateien auf dem Rechner liegen; `recordings/` ist bewusst
nicht eingecheckt.

## Lizenz

MIT, siehe [LICENSE](LICENSE).