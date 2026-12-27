package glados.assistant.phone

import android.content.ContentUris
import android.content.ContentValues
import android.content.Context
import android.provider.CalendarContract
import android.provider.CalendarContract.Calendars
import android.provider.CalendarContract.Events
import android.provider.CalendarContract.Instances
import java.time.Instant
import java.time.LocalDate
import java.time.LocalDateTime
import java.time.LocalTime
import java.time.ZoneId
import java.time.ZoneOffset

/** The phone's own calendar, which also holds Google's if the phone syncs it. */
class PhoneCalendar(context: Context, private val chosen: Long?) {
    class Event(val title: String, val day: LocalDate, val from: LocalTime?, val place: String)
    class Book(val id: Long, val name: String, val account: String)

    private val content = context.contentResolver
    private val zone = ZoneId.systemDefault()

    /** What happens from [from] on, for [days] days. */
    fun events(from: LocalDate, days: Int): List<Event> {
        val until = from.plusDays(days.toLong())
        val range = Instances.CONTENT_URI.buildUpon()
        // A day more on each side, as all-day events are kept in UTC.
        ContentUris.appendId(range, from.minusDays(1).atStartOfDay(zone).toInstant().toEpochMilli())
        ContentUris.appendId(range, until.plusDays(1).atStartOfDay(zone).toInstant().toEpochMilli())
        val columns = arrayOf(Instances.TITLE, Instances.BEGIN, Instances.END, Instances.ALL_DAY, Instances.EVENT_LOCATION)
        val found = mutableListOf<Event>()
        content.query(range.build(), columns, "${Instances.VISIBLE} = 1", null, Instances.BEGIN)?.use { row ->
            while (row.moveToNext()) {
                val allDay = row.getInt(3) == 1
                val rowZone = if (allDay) ZoneOffset.UTC else zone
                val begin = LocalDateTime.ofInstant(Instant.ofEpochMilli(row.getLong(1)), rowZone)
                val end = LocalDateTime.ofInstant(Instant.ofEpochMilli(row.getLong(2)), rowZone)
                if (begin >= until.atStartOfDay() || (end <= from.atStartOfDay() && begin < from.atStartOfDay())) continue
                val running = begin < from.atStartOfDay()   // since an earlier day
                found += Event(row.getString(0).orEmpty().ifBlank { "Something without a name" }, if (running) from else begin.toLocalDate(),
                    if (allDay || running) null else begin.toLocalTime(), row.getString(4).orEmpty())
            }
        }
        return found.sortedWith(compareBy({ it.day }, { it.from ?: LocalTime.MIN }))
    }

    /** Those she may write to, the likeliest first. */
    fun books(): List<Book> {
        val columns = arrayOf(Calendars._ID, Calendars.CALENDAR_DISPLAY_NAME, Calendars.ACCOUNT_NAME, Calendars.ACCOUNT_TYPE, Calendars.IS_PRIMARY)
        val found = mutableListOf<Pair<Int, Book>>()
        content.query(Calendars.CONTENT_URI, columns, "${Calendars.CALENDAR_ACCESS_LEVEL} >= ${Calendars.CAL_ACCESS_CONTRIBUTOR}", null, null)?.use { row ->
            while (row.moveToNext()) {
                val google = row.getString(3) == "com.google"
                val local = row.getString(3) == CalendarContract.ACCOUNT_TYPE_LOCAL
                val rank = when { google && row.getInt(4) == 1 -> 0; google -> 1; !local && row.getInt(4) == 1 -> 2; !local -> 3; else -> 4 }
                found += rank to Book(row.getLong(0), row.getString(1).orEmpty(), row.getString(2).orEmpty())
            }
        }
        return found.sortedBy { it.first }.map { it.second }
    }

    /** Without [time] it takes the whole day. Returns the name of the calendar it went to. */
    fun add(title: String, day: LocalDate, time: LocalTime?, minutes: Int, place: String?, yearly: Boolean): String {
        val books = books()
        val book = books.find { it.id == chosen } ?: books.firstOrNull() ?: throw Problem("There is no calendar on this phone that I can write to. Add an account to it first.")
        val values = ContentValues().apply {
            put(Events.CALENDAR_ID, book.id)
            put(Events.TITLE, title)
            if (!place.isNullOrBlank()) put(Events.EVENT_LOCATION, place)
            if (time == null) {
                put(Events.ALL_DAY, 1)
                put(Events.EVENT_TIMEZONE, "UTC")
                put(Events.DTSTART, day.atStartOfDay(ZoneOffset.UTC).toInstant().toEpochMilli())
            } else {
                put(Events.EVENT_TIMEZONE, zone.id)
                put(Events.DTSTART, day.atTime(time).atZone(zone).toInstant().toEpochMilli())
            }
            // Android wants a length instead of an end for events that come back.
            if (yearly) {
                put(Events.RRULE, "FREQ=YEARLY")
                put(Events.DURATION, if (time == null) "P1D" else "PT${minutes}M")
            } else {
                put(Events.DTEND, getAsLong(Events.DTSTART) + if (time == null) 86_400_000L else minutes * 60_000L)
            }
        }
        content.insert(Events.CONTENT_URI, values) ?: throw Problem("The calendar refused it.")
        return book.name
    }
}
