package net.stenograf.ime

/** Was eine Taste ausloest. CHAR schreibt [Key.out], SPACER haelt nur Platz. */
enum class KeyType { CHAR, SHIFT, BACKSPACE, SPACE, ENTER, LAYER, MIC, SPACER }

/**
 * Eine Taste. [alt] ist das Zeichen bei langem Druck, [weight] die Breite
 * relativ zu einer Buchstabentaste, [target] bei LAYER die Zielebene.
 * [special] faerbt heller (Funktionstasten), [round] macht die Pillenform.
 */
data class Key(
    val label: String = "",
    val out: String = "",
    val alt: String = "",
    val weight: Float = 1f,
    val type: KeyType = KeyType.CHAR,
    val target: Int = 0,
    val special: Boolean = false,
    val round: Boolean = false,
)

/**
 * Die Tastenbelegungen, nach dem Vorbild von Gboard: Zahlenreihe oben,
 * eingerueckte Mittelreihe, zwei Symbolebenen. Bewusst Datentabellen statt
 * XML -- eine weitere Sprache ist damit eine Zeile.
 */
object Keys {
    const val LETTERS = 0
    const val SYM1 = 1
    const val SYM2 = 2

    // Langer Druck: Umlaute, damit die Tasten daumengross bleiben.
    private val deAlts = mapOf('a' to "ä", 'o' to "ö", 'u' to "ü", 's' to "ß", 'e' to "€")
    private val ruAlts = mapOf('ь' to "ъ", 'е' to "ё")
    // Zahlenreihe: darueber liegt die deutsche Umschalt-Belegung.
    private val numAlts = mapOf(
        '1' to "!", '2' to "\"", '3' to "§", '4' to "$", '5' to "%",
        '6' to "&", '7' to "/", '8' to "(", '9' to ")", '0' to "=")

    private fun chars(s: String, alts: Map<Char, String> = emptyMap()): List<Key> =
        s.map { Key(it.toString(), it.toString(), alts[it] ?: "") }

    private fun spacer(w: Float) = Key(type = KeyType.SPACER, weight = w)
    private fun shift(w: Float) = Key("⇧", type = KeyType.SHIFT, weight = w, special = true)
    private fun del(w: Float) = Key("⌫", type = KeyType.BACKSPACE, weight = w, special = true)

    /** Untere Reihe: in jeder Ebene gleich, nur die Umschalttaste wechselt.
     *  Das Mikrofon sitzt dort, wo Gboard die Emoji-Taste hat.
     *  [left] und [right] sind die Tasten neben der Leertaste -- ueberall
     *  Komma und Punkt, nur in der zweiten Symbolebene die spitzen Klammern,
     *  wie bei Gboard. */
    private fun bottom(
        label: String,
        target: Int,
        left: Key = Key(",", ",", ";", 0.9f, special = true),
        right: Key = Key(".", ".", "…", 0.9f, special = true),
    ) = listOf(
        Key(label, type = KeyType.LAYER, target = target, weight = 1.4f,
            special = true, round = true),
        left,
        Key("🎤", type = KeyType.MIC, weight = 0.9f),
        Key("", " ", weight = 3.9f, type = KeyType.SPACE),
        right,
        Key("⏎", type = KeyType.ENTER, weight = 1.4f, special = true, round = true),
    )

    fun rows(layer: Int, lang: String): List<List<Key>> = when (layer) {
        SYM1 -> listOf(
            chars("1234567890"),
            chars("@#€_&-+()/"),
            listOf(Key("=\\<", type = KeyType.LAYER, target = SYM2, weight = 1.5f,
                special = true)) + chars("*\"':;!?") + listOf(del(1.5f)),
            bottom("ABC", LETTERS),
        )
        SYM2 -> listOf(
            chars("~`|•√π÷×§∆"),
            chars("£¥\$¢^°={}\\"),
            listOf(Key("?123", type = KeyType.LAYER, target = SYM1, weight = 1.5f,
                special = true)) + chars("%©®™✓[]") + listOf(del(1.5f)),
            bottom("ABC", LETTERS,
                left = Key("<", "<", "\u2264", 0.9f, special = true),
                right = Key(">", ">", "\u2265", 0.9f, special = true)),
        )
        else -> when (lang) {
            // Kyrillisch hat elf Tasten pro Reihe, darum schmalere Umschalt-
            // und Loeschtaste -- sonst rutschen die Reihen gegeneinander.
            "ru" -> listOf(
                chars("1234567890", numAlts),
                chars("йцукенгшщзх", ruAlts),
                chars("фывапролджэ"),
                listOf(shift(1f)) + chars("ячсмитьбю", ruAlts) + listOf(del(1f)),
                bottom("?123", SYM1),
            )
            "en" -> listOf(
                chars("1234567890", numAlts),
                chars("qwertyuiop"),
                listOf(spacer(0.5f)) + chars("asdfghjkl") + listOf(spacer(0.5f)),
                listOf(shift(1.5f)) + chars("zxcvbnm") + listOf(del(1.5f)),
                bottom("?123", SYM1),
            )
            else -> listOf(
                chars("1234567890", numAlts),
                chars("qwertzuiop", deAlts),
                listOf(spacer(0.5f)) + chars("asdfghjkl", deAlts) + listOf(spacer(0.5f)),
                listOf(shift(1.5f)) + chars("yxcvbnm") + listOf(del(1.5f)),
                bottom("?123", SYM1),
            )
        }
    }
}
