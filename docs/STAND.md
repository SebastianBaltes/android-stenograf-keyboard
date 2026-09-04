# Stenograf — Stand

## Architektur

    Handy / Browser --HTTPS über Tailscale--> ASR-Rechner (NVIDIA-GPU)
                                              ├─ Stufe 1: faster-whisper large-v3-turbo (CUDA)
                                              └─ Stufe 2: ollama qwen3:8b

Audio verlässt das Tailnet nicht. Kein Cloud-Dienst beteiligt.

## Endpunkte

Dienst auf dem ASR-Rechner, Port 8760, Token in `server/.token`.
Von aussen über den Tailscale-Namen dieses Rechners (HTTPS, Port 8443).

| Route | Zweck |
|---|---|
| `GET /health` | Modellstatus, verfügbare LLMs |
| `POST /transcribe` | Stufe 1 allein (Rohtranskript) |
| `POST /polish` | Stufe 2 allein (Text rein/raus) |
| `POST /dictate` | beide Stufen |
| `POST /correct` | getippten Text korrigieren (= `/polish` mit `mode=text`) |
| `GET /` | Aufnahme-Oberfläche |
| `GET /app` | Android-Tastatur als APK |

Formularfelder: `audio`, `language`, `prompt`, `context`, `model`, `save`, `note`,
`mode`.
Bei `save=1` landet das Diktat in `~/stenograf/recordings/` als Audio + JSON.

## Betrieb

    systemctl --user status stenograf ollama
    systemctl --user restart stenograf
    journalctl --user -u stenograf -n 50

Zwei **user**-Units (kein root, `Linger=yes` ist für den Nutzer gesetzt, also
starten sie beim Hochfahren ohne Anmeldung): `server/stenograf.service` und
`server/ollama.service`, Ziel `~/.config/systemd/user/`. `Restart=always`,
`RestartSec=5` — nach `kill -9` war der Dienst nach 22 s wieder gesund
(5 s Wartezeit + Modellladen). Wer vorher `@reboot`-cron-Einträge benutzt hat,
entfernt sie -- sonst startet beim Booten alles doppelt.

`run.sh` startet weiter von Hand im Hintergrund, `run-fg.sh` ist die
Vordergrund-Fassung für systemd. ollama liegt als entpacktes Binary in
`~/ollama`.

## Messwerte (26.08.2026)

| | Audio | ASR | Stufe 2 | gesamt |
|---|---|---|---|---|
| Pi 4, whisper tiny | 11 s | 6,7 s | — | — |
| Pi 4, whisper base | 11 s | 15,2 s | — | — |
| XPS, large-v3-turbo | 11 s | 0,22 s | — | — |
| XPS, beide Stufen | 34 s | 0,67 s | 1,47 s | **2,14 s** |

Stufe-2-Latenz skaliert mit der Textlänge: kurze Diktate 0,2–0,5 s.
Kaltstart nach 60 min Pause: ~5 s Modell-Ladezeit (`keep_alive: 60m`).

## Mehrere Konsumenten (04.09.2026)

Vorher hing der ganze Dienst an einem Request: die Routen waren `async def`,
riefen darin aber blockierend `model.transcribe()` bzw. `urllib` auf, womit
der Event-Loop stand. Gemessen: `/health` allein 0,058 s, während eines
`/polish` **2,19 s**.

Jetzt sind alle Routen `def` -- FastAPI führt sie damit im Threadpool aus --
und nur die GPU-Arbeit liegt hinter `threading.Semaphore(1)`. Der Generator
aus `transcribe()` wird noch innerhalb des Semaphors geleert, sonst läuft die
eigentliche Rechnung ausserhalb davon. Nachher: `/health` während `/polish`
0,056 s; drei parallele Transkriptionen warten 0,000 / 0,441 / 0,737 s in der
Schlange, was genau den ASR-Zeiten der Vorgänger entspricht. Die Wartezeit
steht als `queue_s` in der Antwort.

`tokens.txt` (`name:token` je Zeile) gibt jedem Projekt ein eigenes Token;
`check_token()` liefert den Namen zurück, der im Log vor jeder Zeile steht.
Vergleich über `hmac.compare_digest`. `STENO_TOKEN` bleibt als `default`
gültig. `/health` prüft weiterhin nichts -- das war schon vorher so und ist
für Monitoring gewollt.

## Prioritätsschlange (04.09.2026)

Der Semaphor gab den Platz an der GPU in Ankunftsreihenfolge weiter -- ein
Diktat stand damit hinter jedem Stapeljob, der zufällig vorher da war.
`PriorityLock` ersetzt ihn: Wartende hängen in einer Liste, beim Freiwerden
bekommt der dringendste den Platz direkt zugereicht (`_busy` bleibt dabei
`True`, sonst schiebt sich ein Neuankömmling dazwischen). Zwei Stufen,
`interactive` (0, Vorgabe) und `batch` (1), pro Aufruf im Feld `priority` oder
fest als dritte Spalte in `tokens.txt`. `resolve_prio()` nimmt das Maximum
beider Werte -- das Token ist die Obergrenze, ein Aufrufer kann sich also
zurückstellen, aber nicht vordrängeln.

Gegen Verhungern zählt Wartezeit gegen die Stufe: der Schlüssel ist
`prio - wartezeit / 60 s`, nach einer Minute ist ein Wartender eine Stufe
aufgerückt. Bei Gleichstand entscheidet die Ankunft (FIFO bleibt erhalten).
Laufende Arbeit wird nie unterbrochen.

Gemessen (10 Stapeljobs laufen, Diktat kommt 0,5 s später):

| Route | Stapel gleichrangig | Stapel als `batch` |
|---|---|---|
| `/transcribe` | wartet 2,72 s, gesamt 3,02 s | wartet 0,11 s, gesamt 0,41 s |
| `/dictate` (8 Jobs) | wartet 7,08 s, gesamt 8,87 s | wartet 0,84 s, gesamt 2,89 s |

Die 0,84 s erklären sich aus der GPU-Konkurrenz: läuft ollama nebenher, dauert
eine Transkription 1,03 s statt 0,31 s. Der Daumen wartet also exakt eine
laufende Erkennung ab.

Stufe 2 hat eine eigene Schlange (`_llm`), weil beide Stufen unabhängig
voneinander laufen können. Ollama serialisiert selbst (einzeln 0,47 s, drei
parallel 0,32/0,64/0,95 s), aber strikt nach Ankunft -- ohne eigene Schlange
stünde ein Diktat unsichtbar hinter einem Stapel. Kostet damit keinen
Durchsatz, nur Ordnung.

`server/test_priority.py` schneidet die Klasse per `ast` aus dem Server heraus
und prüft sie ohne GPU und ohne Modell: Überholen, FIFO bei Gleichstand,
Alterung, 200 Zugriffe ohne verlorenen Platz.

## Korrekturstufen (`mode`, seit 29.08.2026)

`/dictate` und `/polish` nehmen `mode` entgegen, Vorgabe `strong`:

| mode | was passiert | Stufe 2 |
|---|---|---|
| `off` | Rohtranskript, Stufe 2 wird übersprungen | 0 s |
| `light` | Satzzeichen (diktiert und aus dem Sinn), Groß-/Kleinschreibung, Fachbegriffe, Füllwörter raus. Selbstkorrekturen bleiben **stehen**, nichts wird umgebaut | 0,18–0,45 s |
| `strong` | zusätzlich Selbstkorrekturen ausführen, Absätze und Listen | 0,6–2,0 s |
| `text` | **getippter** Text: Rechtschreibung, Grammatik, Ausdruck glätten. Keine Diktat-Regeln — "Komma" und "nein" sind hier gewöhnliche Wörter | 0,2–1,0 s |

`text` ist für einen Korrektur-Knopf im Editor gedacht, nicht fürs Diktat.
Eigener Prompt `SYSTEM_TEXT` mit eigenen
Beispielen; Bezeichner, Pfade und Hostnamen bleiben zeichengenau
("der deploy auf build-host-02" bleibt klein geschrieben).

Eigener Prompt **und** eigene Beispiele je Stufe (`SYSTEM_LIGHT`/`SHOTS_LIGHT`):
mit den starken Beispielen macht das Modell die Selbstkorrektur nach, auch wenn
der Prompt sie verbietet. Umgekehrt war die erste Fassung von `SYSTEM_LIGHT`
widersprüchlich — "ausser den Fuellwoertern geht kein Wort verloren" schlug
Regel 1, und "das ist gut komma aber langsam punkt" wurde zu
"Das ist gut, komma, aber langsam. Punkt." Erst der Zusatz "das gesprochene
Wort verschwindet dabei" plus ein passendes Beispiel hat es gedreht.

Gegenprobe an einem Satz mit Selbstkorrektur
("nimm den blauen nein den roten knopf punkt"):

* `light` -> "Nimm den blauen, nein, den roten Knopf."
* `strong` -> "Nimm den roten Knopf."

## Sprachanker (behoben 29.08.2026)

Stufe 2 bekommt die Sprache nicht als Parameter — `semantic.polish()` hat
keinen. Der Prompt ist durchgehend deutsch, und das zog: von drei russischen
Testsätzen kamen zwei auf Deutsch zurück, inhaltlich richtig, aber übersetzt.
Regel "SPRACHE NIE AENDERN" im Prompt reichte nicht.

`language_note()` erkennt jetzt am Zeichensatz (>30 % Kyrillisch), dass der Text
russisch ist, und hängt einen ausdrücklichen Hinweis ans Prompt-Ende. Danach
alle Testfälle richtig, ohne dass der Aufrufer etwas mitschicken muss — das ist
der Grund für die Erkennung am Text statt eines Parameters: bei getipptem Text
weiß der Aufrufer die Sprache nicht.

    "сколько это стоит вопросительный знак" -> "Сколько это стоит?"
    "первое кофе новый абзац второе чай точка" -> "Первое — кофе.\nВторое — чай."

## Modellwahl Stufe 2

`gemma3:4b` verworfen — schneller (0,8 s), aber inhaltlich unzuverlässig:
verschluckte Satzteile bei Selbstkorrekturen, Zahlendreher (42 -> 24),
übersetzte russische Wörter.

`qwen3:8b` gewählt. Nach Prompt-Härtung (Regeln 6–8 in `semantic.py`:
Sprache nie ändern, Zahlen exakt, nichts weglassen ausser Verworfenem)
alle sieben Testfälle korrekt.

## Offen

* Russisch wird nicht mehr übersetzt (behoben 29.08.2026, siehe unten), aber
  **Grammatik wird nicht repariert**: "возьми синий нет красный кнопка точка"
  ergibt "Возьми красный кнопка." — die Selbstkorrektur greift, der falsche
  Kasus bleibt. Für Diktat regelkonform (nicht umformulieren), für den
  Nutzer trotzdem unschön.
* Deutsche Satzzeichen greifen auch über die im Prompt genannten hinaus
  (geprüft: Ausrufezeichen, Semikolon, Gedankenstrich). "Prozentzeichen"
  scheitert: "es gilt Prozentzeichen dreissig" -> "Es gilt %. Dreissig." 
* Testmenge ist mit zwei echten Aufnahmen zu dünn für belastbare Aussagen.
* Kein Gboard-Vergleich auf identischem Material — die Messlatte für den
  Piloten steht noch aus.
* Streaming währenddes Sprechens nicht umgesetzt; aktuell wird erst
  nach dem Loslassen verarbeitet.

## Android-Tastatur

Quelle in `android/`, Build auf dem XPS in `~/stenograf-android`:

    echo "sdk.dir=$HOME/Android/Sdk" > local.properties   # sonst "SDK location not found"
    export JAVA_HOME=$HOME/.local/jdk17     # das System-JDK 21 hat keinen javac
    $(ls ~/.gradle/wrapper/dists/gradle-8.11.1-bin/*/gradle-8.11.1/bin/gradle) \
        --no-daemon assembleDebug

Ergebnis: `app/build/outputs/apk/debug/app-debug.apk` (9,6 MB), ausgeliefert
unter `/app`.

Aufbau: `VoiceImeService` (InputMethodService) nimmt per MediaRecorder in
OGG/Opus bei 16 kHz und 24 kbit/s auf — ein 30-Sekunden-Diktat sind rund
90 kB, damit auch über Mobilfunk zügig. Der Text vor dem Cursor (300 Zeichen)
geht als `context` an Stufe 2. `SettingsActivity` holt die
Mikrofon-Berechtigung, die ein IME selbst nicht anfordern darf.

Vollwertiges Tastenfeld (`Keys.kt` als Datentabellen, `KeypadView.kt` baut
daraus die Reihen), nach Gboards dunklem Thema: Zahlenreihe oben,
eingerückte Mittelreihe, hellere Funktionstasten, Pillenform bei `?123`
und `⏎`. QWERTZ mit Umlauten und ß per langem Druck, deutsche
Umschalt-Belegung auf der Zahlenreihe (1→!, 2→" …), zwei Symbolebenen,
Umschalttaste mit Feststeller per Doppeltipp, Löschen mit Wiederholung beim
Halten, Großschreibung am Satzanfang aus `getCursorCapsMode`.

Keine Dauerleiste über den Tasten — der Platz gehört den Tasten. Das
Mikrofon sitzt dort, wo Gboard die Emoji-Taste hat. Langer Druck darauf
wechselt die Sprache (stellt Erkennung **und** Layout um: ЙЦУКЕН bei RU,
QWERTY bei EN), langer Druck auf die Leertaste öffnet die
Tastaturauswahl. Rückmeldungen (Sprache, „nimmt auf", Laufzeit, Fehler)
blenden sich als Zeile über den Tasten ein und nach 2,5 s wieder aus.

Eine fremde Tastatur um eine Taste zu erweitern ist unter Android nicht
möglich — es gibt keine Plugin-Schnittstelle für IMEs. Deshalb Buchstaben
und Mikrofon in derselben Tastatur statt eines Icons in Gboard.

Was fehlt gegenüber Gboard: Wortvorschläge, Autokorrektur, Wischen.

Token und Adresse kommen aus `local.properties` (siehe README), in der App
überschreibbar.

### Spitze Klammern (0.9)

`<` und `>` fehlten ganz. Sie sitzen jetzt in der zweiten Symbolebene links
und rechts der Leertaste, wo Gboard sie auch hat -- dort, wo in den anderen
Ebenen Komma und Punkt stehen. `bottom()` nimmt die beiden Tasten neben der
Leertaste dafuer als Parameter; langer Druck gibt `≤` und `≥`.
Im Emulator geprueft: Ebene zeigt beide Tasten, beide schreiben.

Die Vorschau in den Einstellungen taugt fuer solche Tests nicht -- dort ist
`onKey` null, also wechselt sie die Ebene nicht. Es braucht ein echtes Feld.

### Anschlagverhalten (0.8)

Beim schnellen Tippen gingen Buchstaben verloren: „n" halten, „e" tippen — das
„e" erschien, das „n" nicht. Ursache waren `OnClickListener` je Taste. Ein
Klick entsteht erst beim **Loslassen**, und wer schnell tippt, setzt den
nächsten Finger auf, bevor der vorige oben ist; verlässt der Finger die Taste
vor dem Loslassen, verwirft Android den Klick ganz. Dazu kamen 6 dp tote Zone
zwischen den Tasten (je 3 dp Rand), in der ein Anschlag ersatzlos verpuffte.

Jetzt verwaltet `KeypadView.onTouchEvent` alle Finger selbst:

* **Zeichen beim Aufsetzen** (`ACTION_DOWN`/`ACTION_POINTER_DOWN`), nicht beim
  Loslassen. Damit kann kein Anschlag mehr verlorengehen, egal wie sich die
  Finger überlappen.
* **Keine toten Zonen**: getroffen wird die *nächstgelegene* Taste, nicht die,
  deren Rechteck den Punkt enthält.
* Mikrofon bleibt beim Loslassen (eine Aufnahme startet man nicht im
  Vorbeiwischen), Löschen wiederholt beim Halten wie bisher.
* Zweitbelegung (ä, ö, ü, ß, €) ersetzt jetzt: das Grundzeichen steht beim
  langen Druck schon da, `handleAltKey` löscht es und schreibt das Zeichen.
  Dasselbe gilt für die Leertaste, deren langer Druck die Tastaturliste öffnet.

Im Emulator nachgewiesen (`input motionevent`): Anschlag auf „n", Finger auf
(200,1000) weggezogen, dort losgelassen -> „n" steht im Feld (mit
Klick-Listenern wäre nichts angekommen). Tipp genau auf die Fuge zwischen „n"
und „m" -> Zeichen erscheint. Langer Druck auf „a" -> genau ein „ä", kein
„aä". Vier schnelle Anschläge -> vier Zeichen.

Preis: die Tasten sind keine `clickable` Views mehr, TalkBack kündigt sie
darum nicht mehr von selbst an. Echte Mehrfinger-Ereignisse ließen sich im
Emulator nicht einspielen (`sendevent` auf die `virtio_input_multi_touch`-
Geräte kam nicht an), der Rollover-Fall ist also aus den Einzelteilen belegt,
nicht als Ganzes.

### Auswahl über den Tasten (0.7)

Langer Druck aufs Mikrofon öffnet zwei Chip-Reihen — **Korrektur**
(aus/leicht/stark) und **Sprache** (DE/RU/EN/AUTO). Sie bleiben nach der Wahl
offen, weil man oft beides nacheinander umstellt, und blenden sich nach 15 s
oder beim nächsten Tastendruck aus. Das ersetzt das blinde Durchtippen der
Sprache per Langdruck: sichtbar statt geraten, und die Korrekturstufe gehört an
den Ort des Diktierens, nicht in die Einstellungen. Dort steht sie zusätzlich,
als Vorgabe.

### Einstellbar seit 0.5

* **Tastengröße** 70–150 % in 5er-Schritten (`Prefs.scale`). Skaliert
  Reihenhöhe, Abstände und Schriftgrad gemeinsam; der Eckenradius bleibt
  fest, sonst werden die schmalen, hohen Tasten bei 150 % zu Ovalen. Die
  Statuszeile misst sich über `KeypadView.topRowHeightPx()` mit.
* **Icons statt Glyphen** (0.6) für Umschalten, Feststeller, Löschen und
  Zeilenschaltung: `res/drawable/ic_*.xml`, gefüllte Vektorformen. Die
  Systemschrift stellt ⇧ ⇪ ⌫ ⏎ nur als dünne Umrisse dar, die neben den
  Buchstaben wie ausgegraut wirken. Diese Tasten sind jetzt `ImageView`
  statt `TextView`, eingefärbt über `setColorFilter` (weiß, blau bei aktivem
  Shift). Das Icon skaliert über sein Padding mit der Tastengröße.
* **Vibration beim Tippen** (`Prefs.haptics`), ausgelöst beim Anschlag, nicht
  beim Loslassen. `FLAG_IGNORE_GLOBAL_SETTING` — der Schalter in der App hat
  für diese Tastatur das letzte Wort.

Beides wirkt sofort: `onStartInputView` liest die Werte neu, die Tastatur wird
nur bei tatsächlicher Änderung neu aufgebaut. In den Einstellungen steht eine
lebende Vorschau des Tastenfelds unter dem Regler — dieselbe `KeypadView`, nur
ohne `onKey`.

### Bedienung und Fallstricke

Eine Tastatur in den Systemeinstellungen zu **aktivieren** macht sie nur
verfügbar, nicht benutzt — der Wechsel geschieht über das Tastatursymbol in
der Navigationsleiste oder den Knopf „Tastatur jetzt umschalten" in der App.
Das hat zweimal wie ein fehlgeschlagenes Update ausgesehen. Deshalb zeigt die
App seit 0.3 eine Zeile `Version … · aktiviert · ausgewählt`, mit der sich
Installations-, Aktivierungs- und Auswahlproblem unterscheiden lassen.

### Zwei Fallen mit Android 15

`targetSdk 35` erzwingt randloses Zeichnen nicht nur für das Tastaturfenster,
sondern auch für `SettingsActivity` — dort lag der Kopf unter der Statusleiste,
zusätzlich zur doppelten Titelzeile der ActionBar. Behoben mit
`supportActionBar?.hide()` und `systemBars`+`displayCutout`-Insets als Padding
auf die ScrollView.

Eine `TextView` führt **zwei** Mindesthöhen: die der `View`
(`setMinimumHeight`) und ihre eigene (`setMinHeight`, aus `android:minHeight`).
Es gewinnt die größere. Das `android:minHeight="56dp"` im Layout ließ sich
darum vom Code nicht unterbieten und verdeckte bei 70 % Tastengröße 9 dp der
Buchstabenreihe. Der Wert steht jetzt nur noch im Code, dort werden beide
Minima gesetzt.

### Testen ohne Handy

Auf dem XPS liegt ein Emulator (`system-images;android-35;google_apis;x86_64`,
AVD `steno`, `/dev/kvm` ist per ACL für den Nutzer freigegeben):

    export ANDROID_HOME=$HOME/Android/Sdk
    export PATH=$ANDROID_HOME/emulator:$ANDROID_HOME/platform-tools:$PATH
    emulator -avd steno -no-window -no-audio -gpu swiftshader_indirect &
    adb install -r ~/stenograf-android/app/build/outputs/apk/debug/app-debug.apk
    adb exec-out screencap -p > /tmp/schirm.png

Damit lassen sich Layout und Abstürze prüfen, bevor eine APK auf das echte
Gerät geht.

### Stand

Auf dem Pixel 7 erprobt (28.08.2026): Aufnahme, Erkennung und Einfuegen
laufen, gemessen 2,7 s fuer ein kurzes Diktat (ASR 0,27 s + LLM 1,97 s).

Gemessen im Emulator (Dichte 2,625): bei 100 % deckt die Statuszeile
1652–1797 px, die Zahlenreihe endet bei 1793 px, die Buchstabenreihe beginnt
bei 1809 px — sie sitzt also im Zwischenraum. Bei 70 % dasselbe Bild mit
102 px Höhe.

Behoben: unter `targetSdk 35` zeichnet Android 15 auch das Tastaturfenster
randlos, wodurch die untere Tastenreihe hinter der System-Navigationsleiste
lag und dort nicht treffbar war. `applyNavBarPadding()` legt jetzt das
`navigationBars`+`displayCutout`-Inset als unteres Padding auf die Wurzel-View
und fordert die Insets bei jedem `onStartInputView` neu an, weil die Hoehe von
der App darunter abhaengt (Gesten- vs. Drei-Tasten-Navigation).
