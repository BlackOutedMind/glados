package glados.assistant

import android.app.AlarmManager
import android.app.Application
import android.app.NotificationManager
import android.content.ComponentName
import android.content.ContentProvider
import android.content.ContentValues
import android.content.Intent
import android.content.IntentFilter
import android.database.Cursor
import android.database.MatrixCursor
import android.net.Uri
import android.provider.AlarmClock
import android.provider.CalendarContract
import glados.assistant.phone.Done
import glados.assistant.phone.Library
import glados.assistant.phone.Reminders
import glados.assistant.phone.Tools
import glados.assistant.phone.Weather
import kotlinx.coroutines.runBlocking
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.Robolectric
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config
import java.time.LocalDateTime
import java.time.ZoneOffset
import java.util.TimeZone

/** What she does and says for each tool, on a pretend phone where it is always Tuesday, 14:20. */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [34], application = Application::class)
class ToolsTest {
    private val app: Application = RuntimeEnvironment.getApplication()
    private val opened = mutableListOf<Intent>()
    private val now = LocalDateTime.of(2026, 6, 9, 14, 20)
    private var allowed = true
    private val fetched = mutableListOf<String>()

    private fun does(name: String, vararg args: Pair<String, Any?>): Done = runBlocking {
        Tools(app, Settings(app), { opened += it }, { allowed }, ::println, { now }, Weather(false) { url -> fetched += url; forecast(url) }).run(name, args.toMap())
    }

    private fun install(name: String, action: String, vararg schemes: String) {
        val main = ComponentName(name, "Main")
        shadowOf(app.packageManager).addActivityIfNotPresent(main)
        shadowOf(app.packageManager).addIntentFilterForActivity(main, IntentFilter(action).apply {
            addCategory(Intent.CATEGORY_DEFAULT)
            schemes.forEach(::addDataScheme)
        })
    }

    @Before
    fun clock() {
        TimeZone.setDefault(TimeZone.getTimeZone("UTC"))
        for (action in listOf(AlarmClock.ACTION_SET_ALARM, AlarmClock.ACTION_SET_TIMER, AlarmClock.ACTION_SHOW_ALARMS)) install("a.clock", action)
    }

    @Test
    fun alarms() {
        assertEquals("Your alarm is set for 6:45 AM, tomorrow.", does("set_alarm", "time" to "06:45").told)
        assertEquals(6, opened[0].getIntExtra(AlarmClock.EXTRA_HOUR, -1))
        assertEquals(45, opened[0].getIntExtra(AlarmClock.EXTRA_MINUTES, -1))
        assertEquals("Your alarm is set for 5 PM, today.", does("set_alarm", "time" to "17:00", "repeat" to emptyList<String>()).told)
        assertEquals("Your alarm is set for 9 AM, every Saturday and Sunday.", does("set_alarm", "time" to "09:00", "repeat" to listOf("sunday", "saturday")).told)
        assertEquals(listOf(7, 1), opened[2].getIntegerArrayListExtra(AlarmClock.EXTRA_DAYS))
        val missing = does("set_alarm")
        assertEquals("For what time?", missing.told)
        assertFalse(missing.worked)
        does("show_alarms").later!!()
        assertEquals(AlarmClock.ACTION_SHOW_ALARMS, opened.last().action)
    }

    @Test
    fun timers() {
        assertEquals("Your timer is running: 1 hour and 30 minutes.", does("set_timer", "hours" to 1.0, "minutes" to 30.0).told)
        assertEquals(5400, opened[0].getIntExtra(AlarmClock.EXTRA_LENGTH, 0))
        assertEquals("Your timer is running: 12 minutes for pasta.", does("set_timer", "minutes" to 12L, "label" to "pasta").told)
        assertFalse(does("set_timer").worked)
    }

    @Test
    fun reminders() {
        assertEquals("I'll remind you today at 6 PM: call mom.", does("add_reminder", "text" to "call mom", "time" to "18:00").told)
        assertEquals("I'll remind you today at 2:40 PM: check the oven.", does("add_reminder", "text" to "check the oven", "in_minutes" to 20).told)
        assertEquals("I'll remind you tomorrow at 9 AM, and then every day: take my pills.",
            does("add_reminder", "text" to "take my pills", "time" to "09:00", "repeat" to "daily").told)
        assertEquals("Today at 1 PM is already over.", does("add_reminder", "text" to "x", "day" to "today", "time" to "13:00").told)
        assertEquals("When should I remind you?", does("add_reminder", "text" to "x").told)
        assertEquals("You have 3 reminders. Today at 2:40 PM: check the oven. Today at 6 PM: call mom. Tomorrow at 9 AM: take my pills.", does("list_reminders").told)
        assertEquals("The reminder is gone: call mom.", does("delete_reminder", "text" to "about mom").told)
        assertFalse(does("delete_reminder", "text" to "mom").worked)
        allowed = false
        assertFalse(does("add_reminder", "text" to "x", "time" to "18:00").worked)
    }

    @Test
    fun `reminders that are due`() {
        val reminders = Reminders(app)
        reminders.add("once", now, "never")
        reminders.add("pills", now, "daily")
        reminders.add("much later", now.plusDays(9), "never")
        reminders.catchUp(now.plusDays(2).plusMinutes(1))
        assertEquals(listOf("pills" to now.plusDays(3), "much later" to now.plusDays(9)), reminders.all().map { it.text to it.at })
        val shown = shadowOf(app.getSystemService(NotificationManager::class.java)).allNotifications
        assertEquals(setOf("Once", "Pills"), shown.map { shadowOf(it).contentTitle.toString() }.toSet())
        assertTrue(shadowOf(app.getSystemService(AlarmManager::class.java)).scheduledAlarms.isNotEmpty())
    }

    @Test
    fun directions() {
        assertEquals("There is no maps app on this phone.", does("navigate", "destination" to "the airport").told)
        install("com.google.android.apps.maps", Intent.ACTION_VIEW, "google.navigation", "https")
        val done = does("navigate", "destination" to "the airport", "by" to "foot")
        assertEquals("Opening the way to the airport.", done.told)
        assertTrue(opened.isEmpty())   // only once she has finished talking
        done.later!!()
        assertEquals("google.navigation:q=the%20airport&mode=w", opened[0].dataString)
        assertFalse(does("navigate", "destination" to "home").worked)
        Settings(app).store.edit().putString("home", "1 Test Street").commit()
        does("navigate", "destination" to "home", "by" to "transit").later!!()
        assertEquals("https://www.google.com/maps/dir/?api=1&destination=1%20Test%20Street&travelmode=transit", opened[1].dataString)
    }

    @Test
    fun weather() {
        assertEquals("Tomorrow in Lisbon, light rain, 13 to 21 degrees, with a 70% chance of rain or snow.",
            does("get_weather", "day" to "tomorrow", "place" to "Lisbon, Portugal").told)
        assertTrue(fetched[1], "latitude=38.72&longitude=-9.13" in fetched[1])
        assertEquals("It's 18 degrees in Lisbon right now, overcast. Today, clear sky, 12 to 20 degrees, with a 5% chance of rain or snow.",
            does("get_weather", "day" to "today", "place" to "Lisbon").told)
        assertEquals("I don't know which day someday is.", does("get_weather", "day" to "someday", "place" to "Lisbon").told)
        allowed = false
        assertFalse(does("get_weather", "day" to "today").worked)
    }

    @Test
    fun music() {
        assertEquals("I found no jazz on this phone, and Spotify isn't here either.", does("play_music", "query" to "jazz", "source" to "any").told)
        assertEquals("Spotify isn't on this phone.", does("play_music", "query" to "jazz", "source" to "spotify").told)
        assertEquals("Nothing is playing.", does("control_music", "action" to "next").told)

        fun track(title: String, artist: String, album: String, genre: String = "Rock", number: Int = 1) = Library.Track(Uri.EMPTY, title, artist, album, genre, number)
        val tracks = listOf(track("Bohemian Rhapsody", "Queen", "A Night at the Opera", number = 11), track("Love of My Life", "Queen", "A Night at the Opera", number = 9),
            track("Bohemian Rhapsody (Live)", "Queen", "Live"), track("Time", "Pink Floyd", "The Dark Side of the Moon", number = 4),
            track("Money", "Pink Floyd", "The Dark Side of the Moon", number = 6), track("Déjà vu", "Beyoncé", "B'Day", "Pop"))
        fun finds(query: String) = Library.match(tracks, query)?.let { it.name to it.tracks.size }
        assertEquals("Bohemian Rhapsody by Queen" to 1, finds("Bohemian Rhapsody"))
        assertEquals("Bohemian Rhapsody by Queen" to 1, finds("bohemian rhapsody by queen"))
        assertEquals("Queen" to 3, finds("some Queen"))
        assertEquals("the album The Dark Side of the Moon by Pink Floyd" to 2, finds("the album dark side of the moon"))
        assertEquals("Beyoncé" to 1, finds("Beyonce"))
        assertEquals("Déjà vu by Beyoncé" to 1, finds("deja vu"))
        assertEquals("some rock" to 5, finds("rock"))
        assertEquals("your music" to 6, finds(""))
        assertNull(finds("Mozart"))
        assertNull(Library.match(emptyList(), ""))
    }

    @Test
    fun calendar() {
        val calendar = Robolectric.setupContentProvider(PretendCalendar::class.java, CalendarContract.AUTHORITY)
        assertEquals("You have 2 things today. Holiday, all day. Team meeting at 3:30 PM.", does("read_calendar", "day" to "today").told)
        assertEquals("There is nothing in your calendar on Friday, June 12.", does("read_calendar", "day" to "friday").told)
        assertEquals("You have 3 things in the next 7 days. Holiday, today, all day. Team meeting, today at 3:30 PM. Lunch, tomorrow at noon.",
            does("read_calendar", "day" to "today", "days" to 7.0).told)
        assertEquals("Dentist is in your calendar, Friday, June 12 at 3 PM.", does("add_event", "title" to "dentist", "day" to "friday", "time" to "15:00").told)
        assertEquals(1L, calendar.added[0].getAsLong("calendar_id"))   // Google's own, not the first
        assertEquals(LocalDateTime.of(2026, 6, 12, 16, 0).toEpochSecond(ZoneOffset.UTC) * 1000, calendar.added[0].getAsLong("dtend"))
        assertEquals("Anna's birthday is in your calendar, Sunday, March 14, 2027, every year.",
            does("add_event", "title" to "Anna's birthday", "day" to "March 14", "yearly" to true).told)
        assertEquals("P1D", calendar.added[1].getAsString("duration"))
        assertFalse(calendar.added[1].containsKey("dtend"))
        assertEquals("On which day?", does("add_event", "title" to "x").told)
        allowed = false
        assertEquals("You haven't allowed me into your calendar.", does("read_calendar", "day" to "today").told)
    }

    class PretendCalendar : ContentProvider() {
        val added = mutableListOf<ContentValues>()

        private fun at(day: Int, hour: Int, minute: Int = 0) = LocalDateTime.of(2026, 6, day, hour, minute).toEpochSecond(ZoneOffset.UTC) * 1000

        override fun query(uri: Uri, columns: Array<String>?, selection: String?, args: Array<String>?, order: String?): Cursor = MatrixCursor(columns).apply {
            if ("instances" in uri.path!!) {
                addRow(arrayOf<Any?>("Yesterday", at(8, 0), at(9, 0), 1, null))
                addRow(arrayOf<Any?>("Holiday", at(9, 0), at(10, 0), 1, null))
                addRow(arrayOf<Any?>("Team meeting", at(9, 15, 30), at(9, 16), 0, "Room 1"))
                addRow(arrayOf<Any?>("Lunch", at(10, 12), at(10, 13), 0, null))
            } else {
                addRow(arrayOf<Any?>(5, "On the phone", "x", "LOCAL", 1))
                addRow(arrayOf<Any?>(1, "Mine", "me@example.com", "com.google", 1))
            }
        }

        override fun insert(uri: Uri, values: ContentValues?): Uri { added += values!!; return uri }
        override fun onCreate() = true
        override fun getType(uri: Uri): String? = null
        override fun delete(uri: Uri, selection: String?, args: Array<String>?) = 0
        override fun update(uri: Uri, values: ContentValues?, selection: String?, args: Array<String>?) = 0
    }

    private fun forecast(url: String) =
        if ("geocoding" in url) """{"results":[{"name":"Lisbon","latitude":38.71667,"longitude":-9.13333}]}"""
        else """{"current":{"temperature_2m":17.6,"weather_code":3},"daily":{"time":["2026-06-09","2026-06-10"],"weather_code":[0,61],
            "temperature_2m_max":[20.1,21.4],"temperature_2m_min":[12.2,13.0],"precipitation_probability_max":[5,70]}}"""
}
