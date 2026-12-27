package glados.assistant.phone

import android.Manifest
import android.annotation.SuppressLint
import android.app.SearchManager
import android.content.Context
import android.content.Intent
import android.location.Location
import android.location.LocationManager
import android.media.AudioManager
import android.net.Uri
import android.os.Build
import android.os.CancellationSignal
import android.os.SystemClock
import android.provider.AlarmClock
import android.provider.MediaStore
import android.text.format.DateFormat
import android.view.KeyEvent
import glados.assistant.Settings
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlinx.coroutines.withContext
import kotlinx.coroutines.withTimeoutOrNull
import java.io.IOException
import java.time.DayOfWeek
import java.time.Duration
import java.time.LocalDate
import java.time.LocalDateTime
import java.time.LocalTime
import kotlin.coroutines.resume

/** What she can do on the phone. The names and arguments are those in assets/tools.json. */
class Tools(
    private val context: Context,
    private val settings: Settings,
    /** Opens something from her screen. Android only allows that while the screen is there. */
    private val open: (Intent) -> Unit,
    /** Asks the user for permissions, and returns whether all were given. */
    private val permit: suspend (List<String>) -> Boolean,
    private val log: (String) -> Unit,
    private val now: () -> LocalDateTime = LocalDateTime::now,
    private val weather: Weather = Weather(settings.fahrenheit),
) {
    private val spoken get() = Spoken(DateFormat.is24HourFormat(context))
    private val audio = context.getSystemService(AudioManager::class.java)
    private val reminders = Reminders(context)

    /** Whether music was playing before she interrupted it. */
    @Volatile var playing = false

    suspend fun run(name: String, given: Map<String, Any?>): Done {
        val args = Arguments(given)
        return try {
            when (name) {
                "tell_time" -> Done("It's ${spoken.time(now().toLocalTime())} on ${Spoken(false).day(now().toLocalDate(), LocalDate.MIN)}.")
                "play_music" -> playMusic(args.text("query").orEmpty(), args.text("source") ?: "any")
                "control_music" -> controlMusic(args.text("action").orEmpty())
                "get_weather" -> getWeather(args.text("day"), args.text("place"))
                "set_alarm" -> setAlarm(args.time("time") ?: throw Problem("For what time?"), args.list("repeat"), args.text("label"))
                "show_alarms" -> {
                    need(Intent(AlarmClock.ACTION_SHOW_ALARMS), "I found no clock app.")
                    Done("Opening your alarms. You can turn them off there.") { open(Intent(AlarmClock.ACTION_SHOW_ALARMS)) }
                }
                "set_timer" -> setTimer((args.number("hours") ?: 0) * 3600 + (args.number("minutes") ?: 0) * 60 + (args.number("seconds") ?: 0), args.text("label"))
                "add_reminder" -> addReminder(args)
                "list_reminders" -> listReminders()
                "delete_reminder" -> deleteReminder(args.text("text").orEmpty())
                "navigate" -> navigate(args.text("destination") ?: throw Problem("Where to?"), args.text("by") ?: "car")
                "read_calendar" -> readCalendar(args.text("day") ?: "today", (args.number("days") ?: 1).coerceIn(1, 31))
                "add_event" -> addEvent(args)
                else -> throw Problem("I can't do that on this phone yet.")
            }
        } catch (e: Problem) {
            Done(e.message!!, worked = false)
        } catch (e: IOException) {
            log("$name: $e")
            Done("I can't reach the internet for that right now.", worked = false)
        } catch (e: SecurityException) {
            log("$name: $e")
            Done("This phone doesn't let me do that.", worked = false)
        }
    }

    // Music

    private suspend fun playMusic(query: String, source: String): Done {
        var match: Library.Match? = null
        if (source != "spotify") {
            val allowed = permit(listOf(if (Build.VERSION.SDK_INT >= 33) Manifest.permission.READ_MEDIA_AUDIO else Manifest.permission.READ_EXTERNAL_STORAGE))
            if (!allowed && source == "phone") throw Problem("You haven't allowed me to see the music on this phone.")
            if (allowed) match = withContext(Dispatchers.IO) { Library.match(Library.tracks(context), query) }
        }
        match?.let { found ->
            return Done("Playing ${found.name}.") { MusicService.play(context, found.tracks) { log("Music: $it") } }
        }
        val name = query.ifBlank { "music" }
        if (source == "phone") throw Problem("I found no $name on this phone.")
        // Spotify does its own search, and plays the best result.
        val search = Intent(MediaStore.INTENT_ACTION_MEDIA_PLAY_FROM_SEARCH).setPackage(SPOTIFY)
            .putExtra(MediaStore.EXTRA_MEDIA_FOCUS, "vnd.android.cursor.item/*").putExtra(SearchManager.QUERY, query)
        val page = Intent(Intent.ACTION_VIEW, Uri.parse("spotify:search:${Uri.encode(query)}")).setPackage(SPOTIFY)
        val intent = listOf(search, page).find(::exists)
            ?: throw Problem(if (source == "spotify") "Spotify isn't on this phone." else "I found no $name on this phone, and Spotify isn't here either.")
        return Done("Asking Spotify for $name.") { open(intent) }
    }

    private fun controlMusic(action: String): Done {
        fun press(key: Int) = listOf(KeyEvent.ACTION_DOWN, KeyEvent.ACTION_UP).forEach { audio.dispatchMediaKeyEvent(KeyEvent(it, key)) }
        fun needMusic() { if (!playing) throw Problem("Nothing is playing.") }
        fun volume(direction: Int): Done {
            repeat(2) { audio.adjustStreamVolume(AudioManager.STREAM_MUSIC, direction, AudioManager.FLAG_SHOW_UI) }
            val percent = audio.getStreamVolume(AudioManager.STREAM_MUSIC) * 100 / audio.getStreamMaxVolume(AudioManager.STREAM_MUSIC)
            return Done("The volume is at $percent%.")
        }
        // While she talks the music waits, so the buttons are pressed once she is done. Only the pause has to come first,
        // or the music would come back by itself.
        return when (action) {
            "pause" -> { needMusic(); press(KeyEvent.KEYCODE_MEDIA_PAUSE); Done("The music is paused.") }
            "resume" -> Done("Going on with the music.") { press(KeyEvent.KEYCODE_MEDIA_PLAY) }
            "next" -> { needMusic(); Done("Next one.") { press(KeyEvent.KEYCODE_MEDIA_NEXT) } }
            "previous" -> { needMusic(); Done("Back to the one before.") { press(KeyEvent.KEYCODE_MEDIA_PREVIOUS) } }
            "louder" -> volume(AudioManager.ADJUST_RAISE)
            "quieter" -> volume(AudioManager.ADJUST_LOWER)
            else -> throw Problem("I can only pause, go on, skip, or change the volume.")
        }
    }

    // Weather

    private suspend fun getWeather(day: String?, place: String?): Done {
        val today = now().toLocalDate()
        val week = day != null && "week" in day.lowercase() && "end" !in day.lowercase()
        val wanted = if (week) null else if (day == null) today else When.day(day, today) ?: throw Problem("I don't know which day $day is.")
        val named = place?.takeIf { it.lowercase() !in listOf("here", "current location", "my location") }
        val here = if (named == null) location() else null
        return withContext(Dispatchers.IO) {
            val where = if (named != null) weather.find(named) else Weather.Place(null, here!!.latitude, here.longitude)
            Done(weather.forecast(where, wanted, spoken))
        }
    }

    @SuppressLint("MissingPermission")
    private suspend fun location(): Location {
        if (!permit(listOf(Manifest.permission.ACCESS_COARSE_LOCATION))) throw Problem("You haven't told me where you are. Allow the location, or name a city.")
        val manager = context.getSystemService(LocationManager::class.java)
        val sources = manager.getProviders(true)
        sources.mapNotNull(manager::getLastKnownLocation).maxByOrNull { it.elapsedRealtimeNanos }
            ?.takeIf { SystemClock.elapsedRealtimeNanos() - it.elapsedRealtimeNanos < Duration.ofMinutes(30).toNanos() }?.let { return it }
        val source = listOf(LocationManager.FUSED_PROVIDER, LocationManager.NETWORK_PROVIDER, LocationManager.GPS_PROVIDER).find { it in sources }
        val found = source?.let {
            withTimeoutOrNull(10_000) {
                suspendCancellableCoroutine { wait ->
                    val stop = CancellationSignal()
                    wait.invokeOnCancellation { stop.cancel() }
                    manager.getCurrentLocation(it, stop, context.mainExecutor) { place: Location? -> if (wait.isActive) wait.resume(place) }
                }
            }
        }
        return found ?: throw Problem("The phone doesn't know where it is. Turn on the location, or name a city.")
    }

    // Clock

    private fun setAlarm(time: LocalTime, repeat: List<String>, label: String?): Done {
        val days = repeat.mapNotNull { name -> DayOfWeek.entries.find { it.name.equals(name, ignoreCase = true) } }.distinct().sorted()
        val intent = Intent(AlarmClock.ACTION_SET_ALARM).putExtra(AlarmClock.EXTRA_HOUR, time.hour).putExtra(AlarmClock.EXTRA_MINUTES, time.minute)
            .putExtra(AlarmClock.EXTRA_SKIP_UI, true)
        if (!label.isNullOrBlank()) intent.putExtra(AlarmClock.EXTRA_MESSAGE, label)
        // The clock app counts from Sunday, which is 1.
        if (days.isNotEmpty()) intent.putIntegerArrayListExtra(AlarmClock.EXTRA_DAYS, ArrayList(days.map { it.value % 7 + 1 }))
        need(intent, "I found no clock app.")
        open(intent)
        val now = now()
        val on = when {
            days.size == 7 -> "every day"
            days == DayOfWeek.entries.take(5) -> "every weekday"
            days.isNotEmpty() -> "every " + days.joinToString(" and ") { Spoken.first(it.name.lowercase()) }
            else -> spoken.day(if (time > now.toLocalTime()) now.toLocalDate() else now.toLocalDate().plusDays(1), now.toLocalDate())
        }
        return Done("Your alarm is set for ${spoken.time(time)}, $on.")
    }

    private fun setTimer(seconds: Int, label: String?): Done {
        if (seconds <= 0) throw Problem("How long should the timer run?")
        if (seconds > 86_400) throw Problem("The clock app only counts down from 24 hours. Ask me for a reminder.")
        val intent = Intent(AlarmClock.ACTION_SET_TIMER).putExtra(AlarmClock.EXTRA_LENGTH, seconds).putExtra(AlarmClock.EXTRA_SKIP_UI, true)
        if (!label.isNullOrBlank()) intent.putExtra(AlarmClock.EXTRA_MESSAGE, label)
        need(intent, "I found no clock app.")
        open(intent)
        return Done("Your timer is running: ${Spoken.length(seconds)}${if (label.isNullOrBlank()) "" else " for $label"}.")
    }

    // Reminders

    private suspend fun addReminder(args: Arguments): Done {
        val text = args.text("text") ?: throw Problem("What should I remind you of?")
        val now = now()
        val today = now.toLocalDate()
        val soon = args.number("in_minutes")?.takeIf { it > 0 }
        val time = args.time("time")
        val day = args.text("day")?.let { When.day(it, today) ?: if (args.text("repeat") == "daily") null else throw Problem("I don't know which day $it is.") }
        val repeat = args.text("repeat")?.takeIf { it == "daily" || it == "weekly" } ?: "never"
        val at = when {
            soon != null -> now.plusMinutes(soon.toLong()).withSecond(0).withNano(0)
            time == null -> throw Problem("When should I remind you?")
            day != null -> day.atTime(time)
            else -> today.atTime(time).let { if (it > now) it else it.plusDays(1) }
        }.let { if (it <= now && repeat != "never") it.plusDays(if (repeat == "daily") 1 else 7) else it }
        if (at <= now) throw Problem("${Spoken.first(spoken.moment(at, today))} is already over.")
        if (Build.VERSION.SDK_INT >= 33 && !permit(listOf(Manifest.permission.POST_NOTIFICATIONS)))
            throw Problem("I can't remind you without being allowed to show notifications.")
        reminders.add(text, at, repeat)
        val every = when (repeat) { "daily" -> ", and then every day"; "weekly" -> ", and then every week"; else -> "" }
        return Done("I'll remind you ${spoken.moment(at, today)}$every: $text.")
    }

    private fun listReminders(): Done {
        val all = reminders.all()
        if (all.isEmpty()) return Done("You have no reminders.")
        return Done("You have ${count(all.size, "reminder")}. " + all.take(MOST).joinToString(" ") { "${Spoken.first(spoken.moment(it.at, now().toLocalDate()))}: ${it.text}." } + more(all.size))
    }

    private fun deleteReminder(text: String): Done {
        val words = text.lowercase().split(Regex("\\W+")).filter { it.length > 2 && it !in listOf("the", "reminder", "about") }
        val all = reminders.all()
        val found = all.filter { reminder -> words.isNotEmpty() && words.all { it in reminder.text.lowercase() } }
        return when (found.size) {
            0 -> throw Problem("I have no reminder like that.")
            1 -> { reminders.delete(found[0]); Done("The reminder is gone: ${found[0].text}.") }
            else -> throw Problem("${found.size} reminders fit that. Which one? " + found.take(MOST).joinToString(" ") { "${Spoken.first(it.text)}." })
        }
    }

    // Directions

    private fun navigate(destination: String, by: String): Done {
        val place = when (destination.lowercase().removePrefix("my ").trim()) {
            "home", "house", "place" -> settings.home ?: throw Problem("I don't know where you live. Enter your address in my settings.")
            "work", "office", "job" -> settings.work ?: throw Problem("I don't know where you work. Enter the address in my settings.")
            else -> destination
        }
        // Google Maps starts at once, except for trains and buses, which only its web address knows.
        val mode = mapOf("car" to "d", "foot" to "w", "bike" to "b")[by]
        val intents = listOfNotNull(
            mode?.let { Intent(Intent.ACTION_VIEW, Uri.parse("google.navigation:q=${Uri.encode(place)}&mode=$it")).setPackage(MAPS) },
            Intent(Intent.ACTION_VIEW, Uri.parse("https://www.google.com/maps/dir/?api=1&destination=${Uri.encode(place)}&travelmode=" +
                mapOf("car" to "driving", "foot" to "walking", "bike" to "bicycling").getOrDefault(by, "transit"))).setPackage(MAPS),
            Intent(Intent.ACTION_VIEW, Uri.parse("geo:0,0?q=${Uri.encode(place)}")),
        )
        val intent = intents.find(::exists) ?: throw Problem("There is no maps app on this phone.")
        return Done("Opening the way to $destination.") { open(intent) }
    }

    // Calendar

    private suspend fun calendar(): PhoneCalendar {
        if (!permit(listOf(Manifest.permission.READ_CALENDAR, Manifest.permission.WRITE_CALENDAR))) throw Problem("You haven't allowed me into your calendar.")
        return PhoneCalendar(context, settings.calendar)
    }

    private suspend fun readCalendar(day: String, days: Int): Done {
        val today = now().toLocalDate()
        val from = (if (day.lowercase() in listOf("week", "this week")) today else When.day(day, today)) ?: throw Problem("I don't know which day $day is.")
        val length = if ("week" in day.lowercase() && days == 1) (if ("weekend" in day.lowercase()) 2 else 7) else days
        val events = calendar().let { withContext(Dispatchers.IO) { it.events(from, length) } }
        val span = if (length == 1) spoken.day(from, today).let { if (it == "today" || it == "tomorrow") it else "on $it" } else if (from == today) "in the next $length days" else "in the $length days from ${spoken.day(from, today)}"
        if (events.isEmpty()) return Done("There is nothing in your calendar $span.")
        return Done("You have ${count(events.size, "thing")} $span. " + events.take(MOST).joinToString(" ") {
            val name = it.title + if (length == 1) "" else ", ${spoken.day(it.day, today)}"
            name + (it.from?.let { time -> " at ${spoken.time(time)}" } ?: ", all day") + "."
        } + more(events.size))
    }

    private suspend fun addEvent(args: Arguments): Done {
        val title = args.text("title") ?: throw Problem("What should I call it?")
        val today = now().toLocalDate()
        val day = args.text("day").let { When.day(it.orEmpty(), today) ?: throw Problem("On which day?") }
        val time = args.time("time")
        val yearly = args.yes("yearly")
        val minutes = args.number("minutes")?.takeIf { it > 0 } ?: 60
        val name = Spoken.first(title)
        val book = calendar().let { withContext(Dispatchers.IO) { it.add(name, day, time, minutes, args.text("place"), yearly) } }
        log("New event in $book")
        val long = if (time != null && args.number("minutes") != null) ", for ${Spoken.length(minutes * 60)}" else ""
        return Done("$name is in your calendar, " + (if (time == null) spoken.day(day, today) else spoken.moment(day.atTime(time), today)) + long +
            (if (yearly) ", every year" else "") + ".")
    }

    private fun count(n: Int, what: String) = "$n $what" + if (n == 1) "" else "s"
    private fun more(n: Int) = if (n > MOST) " And ${n - MOST} more." else ""
    private fun exists(intent: Intent) = intent.resolveActivity(context.packageManager) != null
    private fun need(intent: Intent, otherwise: String) { if (!exists(intent)) throw Problem(otherwise) }

    /** What the model gave, which isn't always of the type it should be. */
    private class Arguments(private val given: Map<String, Any?>) {
        fun text(name: String) = given[name]?.toString()?.trim()?.takeIf { it.isNotEmpty() && it != "null" }
        fun number(name: String) = given[name]?.toString()?.toDoubleOrNull()?.toInt()
        fun yes(name: String) = given[name]?.toString() == "true"
        fun list(name: String) = (given[name] as? Iterable<*>)?.map { it.toString() } ?: listOfNotNull(text(name))
        fun time(name: String) = text(name)?.let { When.time(it) ?: throw Problem("I don't know what time $it is.") }
    }

    private companion object {
        const val SPOTIFY = "com.spotify.music"
        const val MAPS = "com.google.android.apps.maps"
        const val MOST = 6
    }
}
