package glados.assistant

import glados.assistant.phone.When
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test
import java.time.LocalDate
import java.time.LocalTime

class WhenTest {
    private val tuesday = LocalDate.of(2026, 6, 9)

    @Test
    fun days() {
        val expected = mapOf(
            "today" to "2026-06-09", "tonight" to "2026-06-09", "Tuesday" to "2026-06-09", "Tuesday 9 June 2026" to "2026-06-09",
            "tomorrow" to "2026-06-10", "the day after tomorrow" to "2026-06-11", "friday" to "2026-06-12", "this Friday" to "2026-06-12",
            "next friday" to "2026-06-19", "next Monday" to "2026-06-15", "monday" to "2026-06-15", "weekend" to "2026-06-13",
            "next week" to "2026-06-15", "in 3 days" to "2026-06-12", "in two weeks" to "2026-06-23", "in a week" to "2026-06-16",
            "14 march" to "2027-03-14", "March 14th" to "2027-03-14", "14 March 2028" to "2028-03-14", "June 9" to "2026-06-09",
            "3rd of July" to "2026-07-03", "the 20th" to "2026-06-20", "5" to "2026-07-05", "31" to "2026-07-31", "2026-12-24" to "2026-12-24",
            "29 february" to "2028-02-29",
        )
        for ((words, day) in expected) assertEquals(words, LocalDate.parse(day), When.day(words, tuesday))
        for (words in listOf("", "someday", "31 june", "daily")) assertNull(words, When.day(words, tuesday))
    }

    @Test
    fun times() {
        val expected = mapOf("07:00" to "07:00", "7" to "07:00", "7 pm" to "19:00", "12 am" to "00:00", "12:30 p.m." to "12:30", "noon" to "12:00",
            "24:00" to "00:00", "18:05:00" to "18:05")
        for ((words, time) in expected) assertEquals(words, LocalTime.parse(time), When.time(words))
        for (words in listOf("", "25:00", "12:75", "later")) assertNull(words, When.time(words))
    }
}
