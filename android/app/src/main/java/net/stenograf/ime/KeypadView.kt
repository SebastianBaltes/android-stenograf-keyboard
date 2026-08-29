package net.stenograf.ime

import android.annotation.SuppressLint
import android.content.Context
import android.graphics.drawable.GradientDrawable
import android.graphics.drawable.StateListDrawable
import android.os.Handler
import android.os.Looper
import android.util.TypedValue
import android.view.Gravity
import android.view.HapticFeedbackConstants
import android.view.MotionEvent
import android.view.View
import android.widget.ImageView
import android.widget.LinearLayout
import android.widget.TextView

/**
 * Das Tastenfeld. Baut die Reihen aus [Keys] programmatisch auf und meldet
 * Druecke ueber [onKey] -- Shift ist dabei schon eingerechnet, der Aufrufer
 * bekommt das Zeichen, das er schreiben soll.
 *
 * Groesse und Vibration kommen aus [Prefs] und lassen sich zur Laufzeit
 * umstellen ([setScale], [haptics]).
 */
class KeypadView(context: Context) : LinearLayout(context) {

    var onKey: ((Key) -> Unit)? = null
    /** Langer Druck auf Leertaste (Tastaturliste) und Mikrofon (Auswahl). */
    var onLongKey: ((Key) -> Unit)? = null
    /** Langer Druck auf eine Buchstabentaste mit Zweitbelegung (ä, ö, ß …).
     *  Das Grundzeichen steht zu dem Zeitpunkt schon da und wird ersetzt. */
    var onAltKey: ((Key) -> Unit)? = null
    /** Kurzes Rucken beim Tastendruck. */
    var haptics = true

    private var scale = 1f
    private var layer = Keys.LETTERS
    private var lang = "de"
    private var shifted = false
    private var capsLock = false
    private var lastShiftTap = 0L

    /** Buchstabentasten, um bei Shift die Beschriftung umzustellen. */
    private val letterViews = mutableListOf<Pair<Key, TextView>>()
    private var shiftView: ImageView? = null
    private var micView: TextView? = null

    private val repeatHandler = Handler(Looper.getMainLooper())
    private var repeatRunnable: Runnable? = null

    /** Welche Taste hinter welcher View steckt -- die Treffersuche laeuft ueber
     *  Koordinaten, nicht ueber Klick-Listener der einzelnen Views. */
    private val keyOfView = HashMap<View, Key>()
    /** Fingerkennung -> gedrueckte View. Mehrere Finger gleichzeitig sind der
     *  Normalfall beim schnellen Tippen, nicht die Ausnahme. */
    private val active = HashMap<Int, View>()
    private val longPress = HashMap<Int, Runnable>()
    private val longFired = HashSet<Int>()

    init {
        orientation = VERTICAL
        setBackgroundColor(BG)
        scale = Prefs.scale(context) / 100f
        haptics = Prefs.haptics(context)
        build()
    }

    // -- oeffentlich -------------------------------------------------------

    fun setLayer(target: Int) { layer = target; build() }

    fun setLanguage(code: String) {
        val next = if (code.isBlank()) "de" else code
        if (next != lang) { lang = next; build() }
    }

    /** Tastengroesse in Prozent. Baut nur neu, wenn sich wirklich etwas aendert. */
    fun setScale(percent: Int) {
        val next = percent.coerceIn(Prefs.SCALE_MIN, Prefs.SCALE_MAX) / 100f
        if (next != scale) { scale = next; build() }
    }

    /** Hoehe der obersten Reihe samt Abstand -- die Statuszeile deckt genau die ab. */
    fun topRowHeightPx(): Int = dpi(PAD_V) + dpi(ROW_GAP) + dpi(ROW_H)

    /** Grossschreibung am Satzanfang, solange nicht von Hand festgestellt. */
    fun setAutoCaps(on: Boolean) {
        if (!capsLock && shifted != on) { shifted = on; applyShift() }
    }

    /** Nach einem geschriebenen Zeichen faellt einmaliges Shift zurueck. */
    fun consumeShift() {
        if (!capsLock && shifted) { shifted = false; applyShift() }
    }

    fun toggleShift() {
        val now = System.currentTimeMillis()
        when {
            capsLock -> { capsLock = false; shifted = false }
            shifted && now - lastShiftTap < 400 -> capsLock = true
            shifted -> shifted = false
            else -> shifted = true
        }
        lastShiftTap = now
        applyShift()
    }

    fun setRecording(on: Boolean) {
        val v = micView ?: return
        v.background = if (on) keyBg(0xFFFF4A5E.toInt(), 0xFFFF6B7C.toInt(), false)
        else keyBg(MIC, MIC_PRESSED, false)
        v.text = if (on) "■" else "🎤"
    }

    fun setMicEnabled(on: Boolean) { micView?.isEnabled = on; micView?.alpha = if (on) 1f else 0.5f }

    // -- Aufbau ------------------------------------------------------------

    private fun build() {
        stopRepeat()
        cancelAllLongPress()
        active.clear()
        keyOfView.clear()
        removeAllViews()
        letterViews.clear()
        shiftView = null
        micView = null
        setPadding(dpi(PAD_H), dpi(PAD_V), dpi(PAD_H), dpi(PAD_V))
        for (row in Keys.rows(layer, lang)) addView(buildRow(row))
        applyShift()
    }

    private fun buildRow(keys: List<Key>): LinearLayout {
        val row = LinearLayout(context)
        row.orientation = HORIZONTAL
        row.layoutParams = LayoutParams(LayoutParams.MATCH_PARENT, dpi(ROW_H)).apply {
            topMargin = dpi(ROW_GAP)
        }
        for (key in keys) row.addView(keyView(key))
        return row
    }

    @SuppressLint("ClickableViewAccessibility")
    private fun keyView(key: Key): View {
        if (key.type == KeyType.SPACER) {
            return View(context).apply {
                layoutParams = LayoutParams(0, LayoutParams.MATCH_PARENT, key.weight)
            }
        }
        val v: View = when (key.type) {
            KeyType.SHIFT, KeyType.BACKSPACE, KeyType.ENTER -> iconView(key)
            else -> labelView(key)
        }
        v.background = when {
            key.type == KeyType.MIC -> keyBg(MIC, MIC_PRESSED, false)
            key.special -> keyBg(SPECIAL, SPECIAL_PRESSED, key.round)
            else -> keyBg(NORMAL, NORMAL_PRESSED, false)
        }
        v.layoutParams = LayoutParams(0, LayoutParams.MATCH_PARENT, key.weight).apply {
            marginStart = dpi(KEY_GAP)
            marginEnd = dpi(KEY_GAP)
        }
        // Bewusst KEIN Klick-Listener: ein Klick entsteht erst beim Loslassen.
        // Beim schnellen Tippen liegt der zweite Finger schon auf der naechsten
        // Taste, bevor die erste losgelassen ist -- der erste Anschlag ging so
        // verloren. Die Treffer verwaltet onTouchEvent selbst.
        v.isClickable = false
        keyOfView[v] = key
        if (key.type == KeyType.MIC) micView = v as TextView
        if (key.type == KeyType.CHAR && key.out.length == 1 && key.out[0].isLetter()) {
            letterViews += key to (v as TextView)
        }
        return v
    }

    /** Umschalten, Loeschen und Zeilenschaltung als gefuellte Vektor-Icons.
     *  Die Glyphen der Systemschrift (Umriss-Pfeile) wirken neben den
     *  Buchstaben duenn und wie ausgegraut. */
    private fun iconView(key: Key) = ImageView(context).apply {
        setImageResource(
            when (key.type) {
                KeyType.SHIFT -> R.drawable.ic_shift
                KeyType.BACKSPACE -> R.drawable.ic_backspace
                else -> R.drawable.ic_enter
            })
        scaleType = ImageView.ScaleType.FIT_CENTER
        setColorFilter(FG)
        // Waechst mit der Tastengroesse: bei 100 % bleiben 22 dp Icon in der
        // 46 dp hohen Reihe.
        val p = dpi(12f)
        setPadding(p, p, p, p)
        if (key.type == KeyType.SHIFT) shiftView = this
    }

    private fun labelView(key: Key) = TextView(context).apply {
        text = key.label
        gravity = Gravity.CENTER
        setTextColor(FG)
        // Schrift waechst mit den Tasten, sonst sitzen bei 150 % winzige
        // Buchstaben auf grossen Flaechen.
        setTextSize(
            TypedValue.COMPLEX_UNIT_SP,
            scale * when (key.type) {
                KeyType.MIC -> 19f
                KeyType.CHAR -> if (key.out.length == 1) 20f else 15f
                else -> if (key.label.length > 2) 14f else 18f
            })
    }

    @Suppress("DEPRECATION")
    private fun buzz(v: View) {
        if (!haptics) return
        // Die Systemeinstellung wird bewusst uebergangen: der Schalter in der
        // App soll fuer diese Tastatur das letzte Wort haben.
        v.performHapticFeedback(
            HapticFeedbackConstants.KEYBOARD_TAP,
            HapticFeedbackConstants.FLAG_IGNORE_GLOBAL_SETTING)
    }

    // -- Eingabe -----------------------------------------------------------

    /** Alle Finger laufen ueber diesen einen Handler. Das ist der Unterschied
     *  zu Klick-Listenern je Taste: das Zeichen entsteht beim Aufsetzen, und
     *  mehrere gleichzeitig gedrueckte Tasten stoeren sich nicht. */
    @SuppressLint("ClickableViewAccessibility")
    override fun onTouchEvent(ev: MotionEvent): Boolean {
        when (ev.actionMasked) {
            MotionEvent.ACTION_DOWN, MotionEvent.ACTION_POINTER_DOWN -> {
                val i = ev.actionIndex
                press(ev.getPointerId(i), ev.getX(i), ev.getY(i))
            }
            MotionEvent.ACTION_UP, MotionEvent.ACTION_POINTER_UP ->
                release(ev.getPointerId(ev.actionIndex))
            MotionEvent.ACTION_CANCEL -> for (id in active.keys.toList()) release(id)
        }
        return true
    }

    private fun press(id: Int, x: Float, y: Float) {
        val v = keyAt(x, y) ?: return
        val key = keyOfView[v] ?: return
        active[id] = v
        longFired.remove(id)
        v.isPressed = true
        buzz(v)
        when (key.type) {
            KeyType.BACKSPACE -> startRepeat(key)
            KeyType.SHIFT -> toggleShift()
            KeyType.LAYER -> onKey?.invoke(key)
            // Mikrofon erst beim Loslassen -- eine Aufnahme startet man nicht
            // aus Versehen im Vorbeiwischen.
            KeyType.MIC -> schedule(id, 500) { onLongKey?.invoke(key) }
            else -> {
                onKey?.invoke(effective(key))
                if (key.type == KeyType.SPACE) schedule(id, 500) { onLongKey?.invoke(key) }
                else if (key.alt.isNotEmpty()) schedule(id, 400) { onAltKey?.invoke(key) }
            }
        }
    }

    private fun release(id: Int) {
        cancelLongPress(id)
        val v = active.remove(id) ?: return
        v.isPressed = false
        val key = keyOfView[v] ?: return
        if (key.type == KeyType.BACKSPACE) stopRepeat()
        if (key.type == KeyType.MIC && !longFired.contains(id)) onKey?.invoke(key)
        longFired.remove(id)
    }

    /** Naechstgelegene Taste statt strenger Trefferflaeche: zwischen den Tasten
     *  liegen 6 dp Rand, und ein Anschlag, der dort landet, soll nicht
     *  verpuffen. */
    private fun keyAt(x: Float, y: Float): View? {
        var row: LinearLayout? = null
        var rowDist = Float.MAX_VALUE
        for (i in 0 until childCount) {
            val c = getChildAt(i) as? LinearLayout ?: continue
            val d = when {
                y < c.top -> c.top - y
                y > c.bottom -> y - c.bottom
                else -> 0f
            }
            if (d < rowDist) { rowDist = d; row = c }
        }
        val r = row ?: return null
        val rx = x - r.left
        var best: View? = null
        var bestDist = Float.MAX_VALUE
        for (j in 0 until r.childCount) {
            val v = r.getChildAt(j)
            if (!keyOfView.containsKey(v)) continue   // Abstandhalter
            val d = when {
                rx < v.left -> v.left - rx
                rx > v.right -> rx - v.right
                else -> 0f
            }
            if (d < bestDist) { bestDist = d; best = v }
        }
        return best
    }

    private fun schedule(id: Int, delay: Long, action: () -> Unit) {
        val r = Runnable {
            longFired.add(id)
            active[id]?.isPressed = false
            action()
        }
        longPress[id] = r
        repeatHandler.postDelayed(r, delay)
    }

    private fun cancelLongPress(id: Int) {
        longPress.remove(id)?.let { repeatHandler.removeCallbacks(it) }
    }

    private fun cancelAllLongPress() {
        for (r in longPress.values) repeatHandler.removeCallbacks(r)
        longPress.clear()
        longFired.clear()
    }

    private fun effective(key: Key): Key =
        if (key.type == KeyType.CHAR && (shifted || capsLock))
            key.copy(out = key.out.uppercase()) else key

    private fun applyShift() {
        val up = shifted || capsLock
        for ((key, tv) in letterViews) tv.text = if (up) key.label.uppercase() else key.label
        shiftView?.setImageResource(
            if (capsLock) R.drawable.ic_capslock else R.drawable.ic_shift)
        shiftView?.setColorFilter(if (up) MIC else FG)
    }

    private fun startRepeat(key: Key) {
        onKey?.invoke(key)
        val r = object : Runnable {
            override fun run() {
                onKey?.invoke(key)
                repeatHandler.postDelayed(this, 55)
            }
        }
        repeatRunnable = r
        repeatHandler.postDelayed(r, 400)
    }

    private fun stopRepeat() {
        repeatRunnable?.let { repeatHandler.removeCallbacks(it) }
        repeatRunnable = null
    }

    private fun keyBg(normal: Int, pressed: Int, pill: Boolean): StateListDrawable {
        // Der Eckenradius bleibt fest: waechst er mit, werden die schmalen,
        // hohen Tasten bei 150 % zu Ovalen. Nur die Pillenform haelt sich an
        // die halbe Reihenhoehe, sonst waere sie keine mehr.
        val radius = if (pill) dp(ROW_H / 2f * scale) else dp(9f)
        fun shape(color: Int) = GradientDrawable().apply {
            setColor(color)
            cornerRadius = radius
        }
        return StateListDrawable().apply {
            addState(intArrayOf(android.R.attr.state_pressed), shape(pressed))
            addState(intArrayOf(), shape(normal))
        }
    }

    private companion object {
        // Masse der Tasten bei 100 %, in dp.
        const val ROW_H = 46f
        const val ROW_GAP = 5f
        const val KEY_GAP = 3f
        const val PAD_H = 3f
        const val PAD_V = 4f

        // Farben nach dem dunklen Gboard-Thema.
        const val BG = 0xFF0E1013.toInt()
        const val FG = 0xFFE8EAED.toInt()
        const val NORMAL = 0xFF2A2E33.toInt()
        const val NORMAL_PRESSED = 0xFF3C424A.toInt()
        const val SPECIAL = 0xFF37434E.toInt()
        const val SPECIAL_PRESSED = 0xFF4A5866.toInt()
        const val MIC = 0xFF4A9EFF.toInt()
        const val MIC_PRESSED = 0xFF6BB0FF.toInt()
    }

    private fun dp(v: Float) =
        TypedValue.applyDimension(TypedValue.COMPLEX_UNIT_DIP, v, resources.displayMetrics)

    /** Wandelt dp in Pixel und rechnet die eingestellte Tastengroesse ein. */
    private fun dpi(v: Float) = dp(v * scale).toInt()
}
