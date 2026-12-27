package glados.assistant.phone

import java.time.LocalDate
import java.time.LocalDateTime
import java.time.LocalTime
import java.time.format.DateTimeFormatter
import java.time.format.TextStyle
import java.util.Locale

/**
 * What came of a request. [told] is what she says about it, word for word, so that no fact comes from the model.
 * [later] happens once she has finished talking, such as opening the map.
 */
class Done(val told: String, val worked: Boolean = true, val later: (() -> Unit)? = null)

/** Something the user has to know, such as a permission that is missing. The message is spoken. */
class Problem(message: String) : Exception(message)

/** Days and times as she says them. */
class Spoken(private val hours24: Boolean) {
    fun time(time: LocalTime): String = when {
        hours24 -> time.format(DateTimeFormatter.ofPattern("H:mm"))
        time == LocalTime.NOON -> "noon"
        time == LocalTime.MIDNIGHT -> "midnight"
        else -> time.format(DateTimeFormatter.ofPattern(if (time.minute == 0) "h a" else "h:mm a", Locale.US))
    }

    fun day(day: LocalDate, today: LocalDate): String {
        val weekday = day.dayOfWeek.getDisplayName(TextStyle.FULL, Locale.US)
        return when (day) {
            today -> "today"
            today.plusDays(1) -> "tomorrow"
            else -> "$weekday, ${day.month.getDisplayName(TextStyle.FULL, Locale.US)} ${day.dayOfMonth}" + if (day.year == today.year) "" else ", ${day.year}"
        }
    }

    fun moment(at: LocalDateTime, today: LocalDate) = "${day(at.toLocalDate(), today)} at ${time(at.toLocalTime())}"

    companion object {
        fun length(seconds: Int): String {
            fun part(n: Int, unit: String) = if (n == 0) null else "$n $unit" + if (n == 1) "" else "s"
            return listOfNotNull(part(seconds / 3600, "hour"), part(seconds / 60 % 60, "minute"), part(seconds % 60, "second")).joinToString(" and ")
        }

        fun first(text: String) = text.replaceFirstChar { it.uppercase() }
    }
}
