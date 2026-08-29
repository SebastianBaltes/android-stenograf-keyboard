package net.stenograf.ime

import android.Manifest
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Bundle
import android.view.inputmethod.InputMethodManager
import android.provider.Settings
import android.view.ViewGroup
import android.widget.*
import androidx.appcompat.app.AppCompatActivity
import androidx.core.content.ContextCompat
import androidx.core.view.ViewCompat
import androidx.core.view.WindowInsetsCompat
import kotlin.concurrent.thread

/**
 * Nur zwei Aufgaben: die Mikrofon-Berechtigung einholen (das kann die
 * Tastatur selbst nicht) und Adresse plus Token einstellen.
 */
class SettingsActivity : AppCompatActivity() {

    private val imeInfo by lazy { TextView(this) }

    private companion object { const val MODE_ID = 4711 }

    private lateinit var status: TextView

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        // Eine zweite Titelzeile braucht die App nicht -- der eigene Kopf steht
        // schon im Inhalt.
        supportActionBar?.hide()

        val pad = (16 * resources.displayMetrics.density).toInt()
        val root = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(pad, pad, pad, pad)
        }

        fun label(t: String) = TextView(this).apply {
            text = t; textSize = 13f; setPadding(0, pad / 2, 0, 4)
        }

        root.addView(TextView(this).apply {
            text = "Stenograf"; textSize = 22f
        })
        // Version und Tastatur-Zustand sichtbar machen: sonst laesst sich nicht
        // unterscheiden, ob ein Update nicht ankam oder ob die Tastatur nur
        // nicht ausgewaehlt ist.
        root.addView(imeInfo.apply {
            textSize = 13f
            setPadding(0, 0, 0, pad / 2)
        })

        // -- Darstellung ---------------------------------------------------
        // Groesse und Vibration wirken sofort und werden sofort gespeichert;
        // die Vorschau darunter zeigt, was auf dem Bildschirm ankommt.
        val sizeLabel = label("")
        root.addView(sizeLabel)

        val preview = KeypadView(this)
        val bar = SeekBar(this).apply {
            max = (Prefs.SCALE_MAX - Prefs.SCALE_MIN) / Prefs.SCALE_STEP
            progress = (Prefs.scale(this@SettingsActivity) - Prefs.SCALE_MIN) / Prefs.SCALE_STEP
        }
        fun percent() = Prefs.SCALE_MIN + bar.progress * Prefs.SCALE_STEP
        sizeLabel.text = "Tastengröße: ${percent()} %"
        bar.setOnSeekBarChangeListener(object : SeekBar.OnSeekBarChangeListener {
            override fun onProgressChanged(sb: SeekBar, value: Int, fromUser: Boolean) {
                sizeLabel.text = "Tastengröße: ${percent()} %"
                preview.setScale(percent())
                Prefs.setScale(this@SettingsActivity, percent())
            }
            override fun onStartTrackingTouch(sb: SeekBar) = Unit
            override fun onStopTrackingTouch(sb: SeekBar) = Unit
        })
        root.addView(bar)

        root.addView(Switch(this).apply {
            text = "Beim Tippen vibrieren"
            textSize = 14f
            isChecked = Prefs.haptics(this@SettingsActivity)
            setPadding(0, pad / 2, 0, pad / 2)
            setOnCheckedChangeListener { _, on ->
                Prefs.setHaptics(this@SettingsActivity, on)
                preview.haptics = on
            }
        })

        root.addView(label("Semantische Korrektur"))
        val modeGroup = RadioGroup(this).apply { orientation = RadioGroup.HORIZONTAL }
        listOf("aus", "leicht", "stark").forEachIndexed { i, name ->
            modeGroup.addView(RadioButton(this).apply {
                id = MODE_ID + i
                text = name
                textSize = 14f
            })
        }
        modeGroup.check(MODE_ID + Prefs.modeIndex(this))
        modeGroup.setOnCheckedChangeListener { _, id ->
            Prefs.setModeIndex(this@SettingsActivity, id - MODE_ID)
        }
        root.addView(modeGroup)
        root.addView(TextView(this).apply {
            textSize = 12f
            setPadding(0, 0, 0, pad / 2)
            text = "aus: Rohtranskript, spart rund 2 s.  " +
                "leicht: Satzzeichen, Groß-/Kleinschreibung, Fachbegriffe — " +
                "kein Wort verschwindet.  " +
                "stark: zusätzlich Selbstkorrekturen ausführen, Füllwörter raus, " +
                "Absätze und Listen.\n" +
                "Auf der Tastatur umschaltbar über langen Druck aufs Mikrofon."
        })

        root.addView(label("Vorschau — Tasten reagieren, schreiben aber nichts"))
        root.addView(preview, LinearLayout.LayoutParams(
            ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT))

        root.addView(label("Adresse des Dienstes"))
        val urlField = EditText(this).apply {
            setText(Prefs.url(this@SettingsActivity)); textSize = 14f
        }
        root.addView(urlField)

        root.addView(label("Token"))
        val tokenField = EditText(this).apply {
            setText(Prefs.token(this@SettingsActivity)); textSize = 14f
        }
        root.addView(tokenField)

        root.addView(Button(this).apply {
            text = "Speichern und Verbindung prüfen"
            setOnClickListener {
                Prefs.save(this@SettingsActivity,
                    urlField.text.toString().trim(), tokenField.text.toString().trim())
                checkConnection()
            }
        })

        root.addView(Button(this).apply {
            text = "Mikrofon erlauben"
            setOnClickListener {
                if (granted()) {
                    status.text = "Mikrofon ist bereits erlaubt."
                } else {
                    requestPermissions(arrayOf(Manifest.permission.RECORD_AUDIO), 1)
                }
            }
        })

        root.addView(Button(this).apply {
            text = "Tastatur aktivieren"
            setOnClickListener {
                startActivity(Intent(Settings.ACTION_INPUT_METHOD_SETTINGS))
            }
        })

        status = TextView(this).apply {
            textSize = 13f; setPadding(0, pad, 0, 0)
            text = "Reihenfolge: Mikrofon erlauben, dann Tastatur aktivieren, " +
                "dann im Textfeld über die Globus-Taste auf Stenograf wechseln."
        }
        root.addView(Button(this).apply {
            text = "Tastatur jetzt umschalten"
            setOnClickListener {
                (getSystemService(INPUT_METHOD_SERVICE) as InputMethodManager)
                    .showInputMethodPicker()
            }
        })

        root.addView(status)

        val scroll = ScrollView(this).apply {
            addView(root, ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.WRAP_CONTENT)
        }
        // Ab targetSdk 35 zeichnet auch diese Activity randlos; ohne Insets
        // liegt der Kopf unter der Statusleiste und der Fuss unter der
        // Navigationsleiste.
        ViewCompat.setOnApplyWindowInsetsListener(scroll) { v, insets ->
            val b = insets.getInsets(
                WindowInsetsCompat.Type.systemBars() or
                    WindowInsetsCompat.Type.displayCutout())
            v.setPadding(b.left, b.top, b.right, b.bottom)
            insets
        }
        setContentView(scroll)
    }

    private fun granted() = ContextCompat.checkSelfPermission(
        this, Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED

    private fun checkConnection() {
        status.text = "prüfe …"
        val url = Prefs.url(this).trimEnd('/') + "/health"
        val token = Prefs.token(this)
        thread {
            val msg = try {
                val c = java.net.URL(url).openConnection() as java.net.HttpURLConnection
                c.setRequestProperty("Authorization", "Bearer $token")
                c.connectTimeout = 8000; c.readTimeout = 8000
                val code = c.responseCode
                val body = if (code == 200) c.inputStream.bufferedReader().readText() else ""
                c.disconnect()
                if (code == 200) "Verbindung steht.\n${body.take(200)}"
                else "Dienst antwortet mit HTTP $code"
            } catch (e: Exception) {
                "Keine Verbindung: ${e.message}"
            }
            runOnUiThread { status.text = msg }
        }
    }

    override fun onRequestPermissionsResult(
        requestCode: Int, permissions: Array<out String>, grantResults: IntArray) {
        super.onRequestPermissionsResult(requestCode, permissions, grantResults)
        status.text = if (granted()) "Mikrofon erlaubt."
                      else "Mikrofon wurde abgelehnt — ohne das geht kein Diktat."
    }

    override fun onResume() {
        super.onResume()
        val version = try {
            packageManager.getPackageInfo(packageName, 0).versionName
        } catch (e: Exception) {
            "?"
        }
        val imm = getSystemService(INPUT_METHOD_SERVICE) as InputMethodManager
        val enabled = imm.enabledInputMethodList.any { it.packageName == packageName }
        val current = Settings.Secure.getString(
            contentResolver, Settings.Secure.DEFAULT_INPUT_METHOD).orEmpty()
        val active = current.startsWith(packageName)
        imeInfo.text = buildString {
            append("Version ").append(version).append("  ·  ")
            append(if (enabled) "aktiviert" else "NICHT aktiviert").append("  ·  ")
            if (active) append("ausgewählt")
            else append("nicht ausgewählt (aktiv: ")
                .append(current.substringBefore('/').substringAfterLast('.'))
                .append(")")
        }
    }
}
