package glados.assistant.phone

import java.time.DayOfWeek
import java.time.LocalDate
import java.time.LocalTime
import java.time.Month
import java.time.temporal.TemporalAdjusters

/** Days and times as people say them. The model copies the words, and the arithmetic is done here, where it is right. */
object When {
    private val DAYS = DayOfWeek.entries.associateBy { it.name.lowercase() }
    private val MONTHS = Month.entries.associateBy { it.name.lowercase().take(3) }
    private val IN = Regex("""\bin (a|an|one|two|three|\d+) (day|week)s?\b""")
    private val COUNTS = mapOf("a" to 1L, "an" to 1L, "one" to 1L, "two" to 2L, "three" to 3L)
    private val ISO = Regex("""\b(\d{4})-(\d{1,2})-(\d{1,2})\b""")
    private val DAY_MONTH = Regex("""\b(\d{1,2})(?:st|nd|rd|th)?(?: of)? ([a-z]{3})[a-z]*\.?(?:,? (\d{4}))?\b""")
    private val MONTH_DAY = Regex("""\b([a-z]{3})[a-z]*\.? (\d{1,2})(?:st|nd|rd|th)?(?:,? (\d{4}))?\b""")
    private val DAY_ONLY = Regex("""^(?:the )?(\d{1,2})(?:st|nd|rd|th)?$""")
    private val TIME = Regex("""^(\d{1,2})(?:[:.](\d{2}))?(?::\d{2})?\s*([ap])?\.?m?\.?$""")

    /** Null if it is no day. */
    fun day(words: String, today: LocalDate): LocalDate? {
        val text = words.lowercase().trim()
        IN.find(text)?.let {
            val n = COUNTS[it.groupValues[1]] ?: it.groupValues[1].toLong()
            return if (it.groupValues[2] == "week") today.plusWeeks(n) else today.plusDays(n)
        }
        // A date before a weekday: "tuesday 9 june" is the 9th.
        ISO.find(text)?.let { return date(it.groupValues[1].toInt(), it.groupValues[2].toInt(), it.groupValues[3].toInt()) }
        DAY_MONTH.find(text)?.let { found -> MONTHS[found.groupValues[2]]?.let { return coming(it, found.groupValues[1], found.groupValues[3], today) } }
        MONTH_DAY.find(text)?.let { found -> MONTHS[found.groupValues[1]]?.let { return coming(it, found.groupValues[2], found.groupValues[3], today) } }
        DAY_ONLY.find(text)?.let { found ->
            val number = found.groupValues[1].toInt()
            return (0L..12L).firstNotNullOfOrNull { month ->
                today.plusMonths(month).let { date(it.year, it.monthValue, number) }?.takeIf { it >= today }
            }
        }
        return when {
            "day after tomorrow" in text -> today.plusDays(2)
            "tomorrow" in text -> today.plusDays(1)
            "yesterday" in text -> today.minusDays(1)
            "weekend" in text -> {
                val saturday = if (today.dayOfWeek == DayOfWeek.SUNDAY) today else today.with(TemporalAdjusters.nextOrSame(DayOfWeek.SATURDAY))
                if ("next" in text) saturday.plusWeeks(1) else saturday
            }
            "next week" in text -> today.with(TemporalAdjusters.next(DayOfWeek.MONDAY))
            else -> {
                val weekday = DAYS.entries.find { Regex("\\b${it.key}").containsMatchIn(text) }?.value
                when {
                    // "Next friday" is the one in the next calendar week. She says the date, so a misunderstanding shows.
                    weekday != null && "next" in text -> today.with(TemporalAdjusters.next(DayOfWeek.MONDAY)).with(TemporalAdjusters.nextOrSame(weekday))
                    weekday != null -> today.with(TemporalAdjusters.nextOrSame(weekday))
                    listOf("today", "tonight", "now", "this ").any { it in text } -> today
                    else -> null
                }
            }
        }
    }

    /** Null if it is no time. */
    fun time(words: String): LocalTime? {
        val text = words.lowercase().trim()
        if (text == "noon") return LocalTime.NOON
        if (text == "midnight") return LocalTime.MIDNIGHT
        val (hours, minutes, half) = TIME.find(text)?.destructured ?: return null
        val hour = hours.toInt()
        val shifted = when {
            half == "p" && hour < 12 -> hour + 12
            half == "a" && hour == 12 -> 0
            hour == 24 -> 0
            else -> hour
        }
        return runCatching { LocalTime.of(shifted, minutes.ifEmpty { "0" }.toInt()) }.getOrNull()
    }

    private fun date(year: Int, month: Int, day: Int) = runCatching { LocalDate.of(year, month, day) }.getOrNull()

    /** Without a year, the next one that isn't over. Four years, for 29 February. */
    private fun coming(month: Month, day: String, year: String, today: LocalDate) =
        if (year.isNotEmpty()) date(year.toInt(), month.value, day.toInt())
        else (0..4).firstNotNullOfOrNull { date(today.year + it, month.value, day.toInt())?.takeIf { found -> found >= today } }
}
