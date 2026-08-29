package net.stenograf.ime

import android.Manifest
import android.content.pm.PackageManager
import android.inputmethodservice.InputMethodService
import android.media.MediaRecorder
import android.os.Build
import android.graphics.drawable.GradientDrawable
import android.os.Handler
import android.os.Looper
import android.util.TypedValue
import android.view.Gravity
import android.view.View
import android.view.inputmethod.EditorInfo
import android.view.inputmethod.InputMethodManager
import android.widget.FrameLayout
import android.widget.LinearLayout
import android.widget.TextView
import android.widget.Toast
import androidx.core.content.ContextCompat
import androidx.core.view.ViewCompat
import androidx.core.view.WindowInsetsCompat
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.MultipartBody
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.asRequestBody
import org.json.JSONObject
import java.io.File
import java.util.concurrent.TimeUnit

/**
 * Diktier-Tastatur. Nimmt auf, schickt das Audio an den Stenograf-Dienst und
 * schreibt den fertigen Text ins Eingabefeld.
 *
 * Vollwertige Tastatur: Buchstaben, Zahlen- und Symbolebene und die
 * Mikrofontaste in derselben unteren Reihe -- Diktieren und Tippen ohne
 * Tastaturwechsel.
 */
class VoiceImeService : InputMethodService() {

    private var recorder: MediaRecorder? = null
    private var audioFile: File? = null
    private var recording = false

    private lateinit var keypad: KeypadView
    private lateinit var statusView: TextView
    private lateinit var panel: LinearLayout
    private val statusHandler = Handler(Looper.getMainLooper())
    private val hideStatus = Runnable { statusView.visibility = View.GONE }
    private val panelHandler = Handler(Looper.getMainLooper())
    private val hidePanelRunnable = Runnable { panel.visibility = View.GONE }

    private val scope = CoroutineScope(Dispatchers.Main + SupervisorJob())
    private val http = OkHttpClient.Builder()
        .connectTimeout(10, TimeUnit.SECONDS)
        .writeTimeout(60, TimeUnit.SECONDS)
        .readTimeout(120, TimeUnit.SECONDS)
        .build()

    private val languages = listOf("de" to "DE", "ru" to "RU", "en" to "EN", "" to "AUTO")
    private var langIndex = 0

    /** Wie weit Stufe 2 eingreifen darf. Reihenfolge = Reihenfolge im Panel. */
    private val modes = listOf("off", "light", "strong")
    private val modeNames = listOf("aus", "leicht", "stark")
    private var modeIndex = 2

    override fun onCreateInputView(): View {
        val view = layoutInflater.inflate(R.layout.keyboard, null)
        applyNavBarPadding(view)
        statusView = view.findViewById(R.id.status)
        panel = view.findViewById(R.id.panel)

        langIndex = Prefs.langIndex(this).coerceIn(0, languages.size - 1)
        modeIndex = Prefs.modeIndex(this)

        keypad = KeypadView(this)
        keypad.setLanguage(languages[langIndex].first)
        keypad.onKey = ::handleKey
        keypad.onLongKey = ::handleLongKey
        keypad.onAltKey = ::handleAltKey
        // Breite ausdruecklich setzen: in einem wrap_content-Container koennten
        // die gewichteten Tasten sonst auf null Breite messen.
        view.findViewById<FrameLayout>(R.id.keypad).addView(
            keypad,
            FrameLayout.LayoutParams(
                FrameLayout.LayoutParams.MATCH_PARENT,
                FrameLayout.LayoutParams.WRAP_CONTENT))
        fitStatusToKeypad()
        return view
    }

    /** Die Statuszeile legt sich ueber die oberste Tastenreihe und muss sie
     *  ganz verdecken -- sonst steht eine halbe Zahlenreihe darunter hervor.
     *  Mit der einstellbaren Tastengroesse aendert sich diese Hoehe mit. */
    private fun fitStatusToKeypad() {
        val h = keypad.topRowHeightPx() + resources.displayMetrics.density.toInt()
        // Beide Minima setzen: eine TextView fuehrt neben dem der View ein
        // eigenes, und das groessere von beiden gewinnt.
        statusView.minHeight = h
        statusView.minimumHeight = h
    }

    /** Langer Druck: Mikrofon oeffnet die Auswahl, Leertaste die Tastaturliste. */
    private fun handleLongKey(key: Key) {
        when (key.type) {
            KeyType.MIC -> if (panel.visibility == View.VISIBLE) hidePanel() else showPanel()
            KeyType.SPACE -> {
                // Das Leerzeichen steht schon im Feld -- es entsteht beim
                // Aufsetzen, nicht beim Loslassen. Vor der Tastaturliste also
                // wieder weg damit.
                val ic = currentInputConnection
                if (ic?.getTextBeforeCursor(1, 0)?.toString() == " ") {
                    ic.deleteSurroundingText(1, 0)
                }
                (getSystemService(INPUT_METHOD_SERVICE) as InputMethodManager)
                    .showInputMethodPicker()
            }
            else -> Unit
        }
    }

    /** Auswahl ueber den Tasten: Korrekturstufe und Sprache. Beides gehoert an
     *  den Ort des Diktierens -- in den Einstellungen waere es zu weit weg. */
    private fun showPanel() {
        panel.removeAllViews()
        panel.addView(chipRow("Korrektur", modeNames, modeIndex) { i ->
            modeIndex = i
            Prefs.setModeIndex(this, i)
        })
        panel.addView(chipRow("Sprache", languages.map { it.second }, langIndex) { i ->
            langIndex = i
            Prefs.setLangIndex(this, i)
            // Die Sprache stellt beides um: Erkennung und Tastenlayout.
            keypad.setLanguage(languages[i].first)
        })
        panel.visibility = View.VISIBLE
        statusView.visibility = View.GONE
        panelHandler.removeCallbacks(hidePanelRunnable)
        panelHandler.postDelayed(hidePanelRunnable, 15000)
    }

    private fun hidePanel() {
        panelHandler.removeCallbacks(hidePanelRunnable)
        panel.visibility = View.GONE
    }

    private fun chipRow(title: String, options: List<String>, selected: Int,
                        onPick: (Int) -> Unit): View {
        val row = LinearLayout(this)
        row.orientation = LinearLayout.HORIZONTAL
        row.layoutParams = LinearLayout.LayoutParams(
            LinearLayout.LayoutParams.MATCH_PARENT, dp(40)).apply { topMargin = dp(3) }
        row.addView(TextView(this).apply {
            text = title
            textSize = 12f
            setTextColor(0xFF8A93A0.toInt())
            gravity = Gravity.CENTER_VERTICAL
            layoutParams = LinearLayout.LayoutParams(dp(72), dp(34))
        })
        options.forEachIndexed { i, name ->
            row.addView(TextView(this).apply {
                text = name
                textSize = 13f
                gravity = Gravity.CENTER
                setTextColor(if (i == selected) 0xFF0E1013.toInt() else 0xFFE8EAED.toInt())
                background = GradientDrawable().apply {
                    cornerRadius = dp(17).toFloat()
                    setColor(if (i == selected) 0xFF4A9EFF.toInt() else 0xFF2A2E33.toInt())
                }
                layoutParams = LinearLayout.LayoutParams(0, dp(34), 1f).apply {
                    marginStart = dp(4); marginEnd = dp(4)
                }
                setOnClickListener {
                    onPick(i)
                    // Offen lassen: oft will man beides nacheinander umstellen.
                    showPanel()
                }
            })
        }
        return row
    }

    private fun dp(v: Int) = TypedValue.applyDimension(
        TypedValue.COMPLEX_UNIT_DIP, v.toFloat(), resources.displayMetrics).toInt()

    /** Zweitbelegung (ä, ö, ü, ß, €): das Grundzeichen steht schon da, weil
     *  beim Aufsetzen geschrieben wird -- also ersetzen statt anhaengen. */
    private fun handleAltKey(key: Key) {
        val ic = currentInputConnection ?: return
        if (ic.getTextBeforeCursor(1, 0)?.toString() == key.out) {
            ic.deleteSurroundingText(1, 0)
        }
        ic.commitText(key.alt, 1)
        keypad.consumeShift()
        updateAutoCaps()
    }

    private fun handleKey(key: Key) {
        if (panel.visibility == View.VISIBLE) hidePanel()
        val ic = currentInputConnection
        when (key.type) {
            KeyType.MIC -> if (recording) stopAndSend() else startRecording()
            KeyType.BACKSPACE -> {
                if (ic?.getSelectedText(0).isNullOrEmpty()) ic?.deleteSurroundingText(1, 0)
                else ic?.commitText("", 1)
                updateAutoCaps()
            }
            KeyType.ENTER -> {
                val action = currentInputEditorInfo?.imeOptions?.and(EditorInfo.IME_MASK_ACTION)
                if (action != null && action != EditorInfo.IME_ACTION_NONE &&
                    action != EditorInfo.IME_ACTION_UNSPECIFIED) {
                    ic?.performEditorAction(action)
                } else {
                    ic?.commitText("\n", 1)
                }
                updateAutoCaps()
            }
            KeyType.LAYER -> keypad.setLayer(key.target)
            KeyType.SHIFT -> Unit
            else -> {
                ic?.commitText(key.out, 1)
                keypad.consumeShift()
                updateAutoCaps()
            }
        }
    }

    /** Grossschreibung am Satzanfang, so wie es das Eingabefeld vorgibt. */
    private fun updateAutoCaps() {
        if (!::keypad.isInitialized) return
        val ic = currentInputConnection ?: return
        val type = currentInputEditorInfo?.inputType ?: return
        keypad.setAutoCaps(ic.getCursorCapsMode(type) != 0)
    }

    /** Blendet eine Zeile ueber der Tastatur ein, die von selbst wieder geht.
     *  [sticky] bleibt stehen, solange etwas laeuft (Aufnahme, Erkennung). */
    private fun status(text: String, sticky: Boolean = false, alsoToast: Boolean = false) {
        statusView.text = text
        statusView.visibility = View.VISIBLE
        statusHandler.removeCallbacks(hideStatus)
        if (!sticky) statusHandler.postDelayed(hideStatus, 2500)
        if (alsoToast) Toast.makeText(this, text, Toast.LENGTH_LONG).show()
    }

    /** Ab targetSdk 35 zeichnet auch das Tastaturfenster randlos, also unter die
     *  Navigationsleiste. Ohne dieses Padding liegt die untere Tastenreihe hinter
     *  den System-Icons und ist dort nicht mehr treffbar. */
    private fun applyNavBarPadding(view: View) {
        val base = view.paddingBottom
        ViewCompat.setOnApplyWindowInsetsListener(view) { v, insets ->
            val bars = insets.getInsets(
                WindowInsetsCompat.Type.navigationBars() or
                    WindowInsetsCompat.Type.displayCutout())
            v.setPadding(v.paddingLeft, v.paddingTop, v.paddingRight, base + bars.bottom)
            insets
        }
    }

    override fun onStartInputView(info: EditorInfo?, restarting: Boolean) {
        super.onStartInputView(info, restarting)
        // Die Hoehe der Navigationsleiste haengt an der App, ueber der wir liegen
        // (Gesten- vs. Drei-Tasten-Navigation), darum bei jedem Anzeigen neu holen.
        window?.window?.decorView?.let { ViewCompat.requestApplyInsets(it) }
        // In den Einstellungen geaenderte Groesse/Vibration ohne Neustart
        // uebernehmen -- die Tastatur wird nur einmal aufgebaut.
        keypad.setScale(Prefs.scale(this))
        keypad.haptics = Prefs.haptics(this)
        modeIndex = Prefs.modeIndex(this)
        fitStatusToKeypad()
        updateAutoCaps()
    }

    private fun hasMicPermission() =
        ContextCompat.checkSelfPermission(this, Manifest.permission.RECORD_AUDIO) ==
            PackageManager.PERMISSION_GRANTED

    private fun startRecording() {
        // Eine Tastatur darf keinen Berechtigungsdialog zeigen -- das muss
        // einmalig ueber die App passieren.
        if (!hasMicPermission()) {
            status("Mikrofon nicht erlaubt — bitte die App Stenograf einmal öffnen", true)
            return
        }
        try {
            val file = File(cacheDir, "diktat.ogg")
            if (file.exists()) file.delete()
            val rec = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S)
                MediaRecorder(this) else @Suppress("DEPRECATION") MediaRecorder()
            rec.setAudioSource(MediaRecorder.AudioSource.VOICE_RECOGNITION)
            rec.setOutputFormat(MediaRecorder.OutputFormat.OGG)
            rec.setAudioEncoder(MediaRecorder.AudioEncoder.OPUS)
            rec.setAudioSamplingRate(16000)
            rec.setAudioChannels(1)
            // Opus bei 24 kbit/s: sprachtauglich und klein genug fuer Mobilfunk.
            rec.setAudioEncodingBitRate(24000)
            rec.setOutputFile(file.absolutePath)
            rec.prepare()
            rec.start()
            recorder = rec
            audioFile = file
            recording = true
            keypad.setRecording(true)
            status("nimmt auf …", sticky = true)
        } catch (e: Exception) {
            status("Aufnahme fehlgeschlagen: ${e.message}", true)
            cleanupRecorder()
        }
    }

    private fun cleanupRecorder() {
        try { recorder?.release() } catch (_: Exception) {}
        recorder = null
        recording = false
        keypad.setRecording(false)
    }

    private fun stopAndSend() {
        val file = audioFile
        try {
            recorder?.stop()
        } catch (e: Exception) {
            status("zu kurz oder kein Ton")
            cleanupRecorder(); return
        } finally {
            try { recorder?.release() } catch (_: Exception) {}
            recorder = null
            recording = false
            keypad.setRecording(false)
        }
        if (file == null || !file.exists() || file.length() < 1000) {
            status("nichts aufgenommen"); return
        }
        keypad.setMicEnabled(false)
        status("erkennt …", sticky = true)
        val started = System.currentTimeMillis()

        // Was schon im Feld steht, hilft Stufe 2 beim Aufloesen von Homophonen.
        val context = currentInputConnection
            ?.getTextBeforeCursor(300, 0)?.toString().orEmpty()

        scope.launch {
            val result = withContext(Dispatchers.IO) { send(file, context) }
            keypad.setMicEnabled(true)
            result.fold(
                onSuccess = { (text, timing) ->
                    if (text.isNotBlank()) {
                        val ic = currentInputConnection
                        val before = ic?.getTextBeforeCursor(1, 0)?.toString().orEmpty()
                        val prefix = if (before.isNotEmpty() && !before.endsWith(" ") &&
                            !before.endsWith("\n")) " " else ""
                        ic?.commitText(prefix + text, 1)
                    }
                    updateAutoCaps()
                    val wall = (System.currentTimeMillis() - started) / 1000.0
                    status("%.1f s  ·  %s".format(wall, timing))
                },
                onFailure = { status("Fehler: ${it.message?.take(90)}", true) }
            )
        }
    }

    private fun send(file: File, context: String): Result<Pair<String, String>> = try {
        val base = Prefs.url(this).trimEnd('/')
        val body = MultipartBody.Builder().setType(MultipartBody.FORM)
            .addFormDataPart("audio", "diktat.ogg",
                file.asRequestBody("audio/ogg".toMediaType()))
            .addFormDataPart("language", languages[langIndex].first)
            .addFormDataPart("mode", modes[modeIndex])
            .addFormDataPart("context", context)
            .build()
        val req = Request.Builder()
            .url("$base/dictate")
            .header("Authorization", "Bearer ${Prefs.token(this)}")
            .post(body).build()

        http.newCall(req).execute().use { resp ->
            if (!resp.isSuccessful) {
                Result.failure(Exception("HTTP ${resp.code}"))
            } else {
                val json = JSONObject(resp.body?.string().orEmpty())
                val timing = json.optJSONObject("timing")
                val info = if (timing != null)
                    "ASR ${timing.optDouble("asr_s")}s + LLM ${timing.optDouble("llm_s")}s"
                else ""
                Result.success(json.optString("text") to info)
            }
        }
    } catch (e: Exception) {
        Result.failure(e)
    }

    override fun onFinishInput() {
        super.onFinishInput()
        if (recording) { try { recorder?.stop() } catch (_: Exception) {}; cleanupRecorder() }
    }
}
