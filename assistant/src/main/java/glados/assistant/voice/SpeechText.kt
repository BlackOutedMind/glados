package glados.assistant.voice

import java.text.Normalizer
import java.util.regex.Matcher
import java.util.regex.Pattern

/** Turns a chat reply into text her voice can read. The same rules as voice/speech_text.py: change both together. */
object SpeechText {
    private const val MAX_CHARS = 300

    private val SYMBOLS = listOf(
        "°C" to " degrees Celsius", "°F" to " degrees Fahrenheit", "°" to " degrees", "%" to " percent",
        "&" to " and ", "+" to " plus ", "=" to " equals ", "@" to " at ", "€" to " euros ",
    )

    /** Words the model gets wrong as written. */
    private val SAY = listOf("GLaDOS" to "Glad oss", "homelab" to "home lab", "Jellyfin" to "Jelly fin")
        .map { (word, spoken) -> Pattern.compile("\\b$word\\b", Pattern.CASE_INSENSITIVE) to spoken }

    // (?d) makes only \n a line break, as in Python.
    private val TOOL_TEXT = Pattern.compile("(?md)<\\|?tool_call|^\\s*\\{\\s*\"(name|function|tool)\"\\s*:|^\\s*\\w+_\\w+\\s*[(\\{].*[)\\}]\\s*$")
    private const val TOOL_TEXT_SPOKEN = "I seem to have recited machine code at you. Nothing actually happened. Ask me again."
    private val STAGE_DIRECTION = Pattern.compile(
        "(?md)(?:^|(?<=[.!?])\\s+)(?:\\*[a-z][^*\\n]{0,39}\\*|\\([a-z][^()\\n]{0,39}\\)|\\[[a-z][^\\[\\]\\n]{0,39}\\])(?=\\s*(?:$|[A-Z\"]))")
    private val CODE = Pattern.compile("(?s)```.*?(```|\\z)")
    private val LABEL = Pattern.compile("!?\\[([^\\]]*)\\]\\([^)]*\\)")
    private val LINK = Pattern.compile("https?://\\S+?(?=[.,;:!?)]*(\\s|$))")
    private val LIST = Pattern.compile("(?md)^\\s*(#{1,6}|[-*+>]|\\d+[.)])\\s+")
    private val CLOCK = Pattern.compile("\\b(\\d{1,2}):(\\d{2})\\b")
    private val VERSION = Pattern.compile("\\bv?(\\d+(?:\\.\\d+){2,})\\b")
    private val MARKS = Pattern.compile("[*_`#|~<>\\\\\\{\\}^]")
    private val NOT_ASCII = Pattern.compile("[^\\x00-\\x7f]")
    private val BLANKS = Pattern.compile("[ \\t]+")
    private val BLANK_BEFORE_MARK = Pattern.compile(" ([,.;:!?])")
    private val BREAK = Pattern.compile("(?<=[.!?])\\s+|\\n+")
    private val READABLE = Pattern.compile("[A-Za-z0-9]")

    fun clean(original: String): String {
        if (TOOL_TEXT.matcher(original).find()) return TOOL_TEXT_SPOKEN
        var text = CODE.matcher(original).replaceAll(" ")
        text = LABEL.matcher(text).replaceAll("$1")
        text = LINK.matcher(text).replaceAll("a link")
        text = STAGE_DIRECTION.matcher(text).replaceAll(" ")
        text = LIST.matcher(text).replaceAll("")
        text = text.replace(CLOCK) { clock(it.group(1)!!.toInt(), it.group(2)!!.toInt()) }
        text = text.replace(VERSION) { it.group(1)!!.replace(".", " dot ") }
        for ((word, spoken) in SAY) text = word.matcher(text).replaceAll(spoken)
        for ((symbol, words) in SYMBOLS) text = text.replace(symbol, words)
        text = MARKS.matcher(text).replaceAll(" ")
        text = text.replace('“', '"').replace('”', '"').replace('‘', '\'').replace('’', '\'').replace('—', '-').replace('–', '-')
        // The voice is English only: é becomes e, and what has no plain form is dropped.
        text = NOT_ASCII.matcher(Normalizer.normalize(text, Normalizer.Form.NFKD)).replaceAll("")
        text = BLANKS.matcher(text).replaceAll(" ")
        return BLANK_BEFORE_MARK.matcher(text).replaceAll("$1").trim()
    }

    private fun clock(hour: Int, minute: Int) = when {
        minute == 0 -> if (hour in 1..12) "$hour o'clock" else "$hour hundred"
        minute < 10 -> "$hour oh $minute"
        else -> "$hour $minute"
    }

    /** Pieces of cleaned text to synthesize one after another. */
    fun sentences(text: String): List<String> {
        val pieces = mutableListOf<String>()
        for (raw in BREAK.split(text)) {
            var part = raw.trim()
            while (part.length > MAX_CHARS) {
                val start = part.substring(0, MAX_CHARS)
                var cut = maxOf(start.lastIndexOf(", "), start.lastIndexOf("; ")) + 1
                if (cut == 0) cut = start.lastIndexOf(" ")
                if (cut <= 0) cut = MAX_CHARS
                pieces += part.substring(0, cut).trim()
                part = part.substring(cut).trim()
            }
            if (READABLE.matcher(part).find()) pieces += part
        }
        return pieces
    }
}

internal fun String.replace(pattern: Pattern, with: (Matcher) -> String): String {
    val matcher = pattern.matcher(this)
    val out = StringBuffer()
    while (matcher.find()) matcher.appendReplacement(out, Matcher.quoteReplacement(with(matcher)))
    return matcher.appendTail(out).toString()
}
