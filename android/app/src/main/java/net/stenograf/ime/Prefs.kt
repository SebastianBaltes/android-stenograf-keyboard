package net.stenograf.ime

import android.content.Context

/**
 * Einstellungen.
 *
 * Adresse und Token stehen nicht im Quelltext: sie gehoeren zur eigenen
 * Installation, nicht zum Programm. Wer sie beim Bauen schon setzen will,
 * traegt `steno.url` und `steno.token` in `android/local.properties` ein --
 * die Datei ist nicht eingecheckt. Sonst bleiben die Felder leer und werden
 * einmalig in den Einstellungen ausgefuellt.
 */
object Prefs {
    private const val FILE = "stenograf"
    val DEFAULT_URL: String = BuildConfig.DEFAULT_URL
    val DEFAULT_TOKEN: String = BuildConfig.DEFAULT_TOKEN

    /** Tastengroesse in Prozent. Grenzen so gewaehlt, dass die Tastatur bei 150
     *  noch nicht das halbe Display frisst und bei 70 noch treffbar bleibt. */
    const val SCALE_MIN = 70
    const val SCALE_MAX = 150
    const val SCALE_STEP = 5

    private fun p(c: Context) = c.getSharedPreferences(FILE, Context.MODE_PRIVATE)

    fun url(c: Context): String = p(c).getString("url", DEFAULT_URL) ?: DEFAULT_URL
    fun token(c: Context): String = p(c).getString("token", DEFAULT_TOKEN) ?: DEFAULT_TOKEN
    fun langIndex(c: Context): Int = p(c).getInt("lang", 0)

    /** Korrekturstufe: 0 = aus, 1 = leicht, 2 = stark. */
    fun modeIndex(c: Context): Int = p(c).getInt("mode", 2).coerceIn(0, 2)
    fun setModeIndex(c: Context, i: Int) = p(c).edit().putInt("mode", i).apply()

    fun scale(c: Context): Int =
        p(c).getInt("scale", 100).coerceIn(SCALE_MIN, SCALE_MAX)

    fun haptics(c: Context): Boolean = p(c).getBoolean("haptics", true)

    fun save(c: Context, url: String, token: String) =
        p(c).edit().putString("url", url).putString("token", token).apply()

    fun setLangIndex(c: Context, i: Int) = p(c).edit().putInt("lang", i).apply()

    fun setScale(c: Context, percent: Int) =
        p(c).edit().putInt("scale", percent.coerceIn(SCALE_MIN, SCALE_MAX)).apply()

    fun setHaptics(c: Context, on: Boolean) = p(c).edit().putBoolean("haptics", on).apply()
}
