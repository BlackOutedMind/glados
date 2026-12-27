package glados.assistant.voice

import java.util.regex.Pattern

/** Writes numbers out as words, like the text rules her voice was trained with (style-bert-vits2 and inflect). */
object Numbers {
    private val SMALL = ("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen " +
        "sixteen seventeen eighteen nineteen").split(" ")
    private val TENS = "- - twenty thirty forty fifty sixty seventy eighty ninety".split(" ")
    private val THOUSANDS = ("- thousand million billion trillion quadrillion quintillion sextillion septillion octillion " +
        "nonillion decillion").split(" ")
    private val ORDINALS = mapOf("one" to "first", "two" to "second", "three" to "third", "five" to "fifth", "eight" to "eighth",
        "nine" to "ninth", "twelve" to "twelfth")

    private val COMMAS = Pattern.compile("[0-9][0-9,]+[0-9]")
    private val POUNDS = Pattern.compile("£([0-9,]*[0-9]+)")
    private val DOLLARS = Pattern.compile("\\$([0-9.,]*[0-9]+)")
    private val DECIMAL = Pattern.compile("[0-9]+\\.[0-9]+")
    private val ORDINAL = Pattern.compile("([0-9]+)(st|nd|rd|th)")
    private val NUMBER = Pattern.compile("[0-9]+")

    fun spellOut(original: String): String {
        var text = original.replace(COMMAS) { it.group().replace(",", "") }
        text = text.replace(POUNDS) { "${it.group(1)} pounds" }
        text = text.replace(DOLLARS) { dollars(it.group(1)!!) }
        text = text.replace(DECIMAL) { it.group().replace(".", " point ") }
        text = text.replace(ORDINAL) { ordinal(it.group(1)!!) }
        return text.replace(NUMBER) { number(it.group()) }
    }

    private fun dollars(amount: String): String {
        val parts = amount.split(".")
        val whole = parts[0].ifEmpty { "0" }.trimStart('0')
        val cents = parts.getOrElse(1) { "" }.trimStart('0')
        // More points than one, or a comma left over
        if (parts.size > 2 || amount.contains(',')) return "$amount dollars"
        fun count(n: String, unit: String) = if (n == "1") "$n $unit" else "$n ${unit}s"
        return when {
            whole.isNotEmpty() && cents.isNotEmpty() -> "${count(whole, "dollar")}, ${count(cents, "cent")}"
            whole.isNotEmpty() -> count(whole, "dollar")
            cents.isNotEmpty() -> count(cents, "cent")
            else -> "zero dollars"
        }
    }

    private fun number(text: String): String {
        val digits = text.trimStart('0').ifEmpty { "0" }
        val n = digits.toIntOrNull() ?: return words(digits, "")
        if (n <= 1000 || n >= 3000) return words(digits, "")
        // Read as a year
        val first = words("${n / 100}", "")
        val last = n % 100
        return when {
            n == 2000 -> "two thousand"
            n in 2001..2009 -> "two thousand ${words("$last", "")}"
            last == 0 -> "$first hundred"
            last < 10 -> "$first oh ${SMALL[last]}"
            else -> "$first ${words("$last", "")}"
        }
    }

    private fun ordinal(text: String): String {
        val words = words(text.trimStart('0').ifEmpty { "0" }, "and ")
        val cut = words.lastIndexOfAny(charArrayOf(' ', '-')) + 1
        val last = words.substring(cut)
        return words.substring(0, cut) + (ORDINALS[last] ?: if (last.endsWith("y")) last.dropLast(1) + "ieth" else last + "th")
    }

    private fun words(digits: String, and: String): String {
        if (digits == "0") return SMALL[0]
        val groups = digits.reversed().chunked(3).map { it.reversed().toInt() }
        if (groups.size > THOUSANDS.size) return digits.map { SMALL[it - '0'] }.joinToString(" ")
        val out = StringBuilder()
        for (i in groups.indices.reversed()) {
            val n = groups[i]
            if (n == 0) continue
            // "one thousand, two hundred", but "one thousand and two"
            if (out.isNotEmpty()) out.append(if (i == 0 && n < 100) " $and" else ", ")
            if (n >= 100) out.append(SMALL[n / 100]).append(" hundred")
            if (n >= 100 && n % 100 > 0) out.append(" ").append(and)
            if (n % 100 in 1..19) out.append(SMALL[n % 100])
            if (n % 100 >= 20) out.append(TENS[n % 100 / 10]).append(if (n % 10 > 0) "-${SMALL[n % 10]}" else "")
            if (i > 0) out.append(" ").append(THOUSANDS[i])
        }
        return out.toString()
    }
}
