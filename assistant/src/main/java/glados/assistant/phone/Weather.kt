package glados.assistant.phone

import org.json.JSONObject
import java.io.IOException
import java.net.HttpURLConnection
import java.net.URL
import java.net.URLEncoder
import java.time.LocalDate
import java.util.Locale
import kotlin.math.roundToInt

/** The forecast from open-meteo.com, which needs no account. It gets the place, rounded to about a kilometre, and nothing else. */
class Weather(private val fahrenheit: Boolean, private val get: (String) -> String = ::fetch) {
    class Place(val name: String?, val latitude: Double, val longitude: Double)

    fun find(name: String): Place {
        // The search only knows the bare name of a town.
        val town = name.substringBefore(',').trim()
        val found = JSONObject(get("https://geocoding-api.open-meteo.com/v1/search?count=1&language=en&name=${URLEncoder.encode(town, "UTF-8")}"))
            .optJSONArray("results")?.optJSONObject(0) ?: throw Problem("I can't find a place called $name.")
        return Place(found.getString("name"), found.getDouble("latitude"), found.getDouble("longitude"))
    }

    /** [day] null for the next seven days. */
    fun forecast(place: Place, day: LocalDate?, spoken: Spoken): String {
        val unit = if (fahrenheit) "&temperature_unit=fahrenheit" else ""
        val answer = JSONObject(get("https://api.open-meteo.com/v1/forecast?latitude=%.2f&longitude=%.2f".format(Locale.US, place.latitude, place.longitude) +
            "&current=temperature_2m,weather_code&daily=weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max" +
            "&timezone=auto&forecast_days=16$unit"))
        val daily = answer.getJSONObject("daily")
        val days = daily.getJSONArray("time").let { all -> List(all.length()) { LocalDate.parse(all.getString(it)) } }
        val today = days.first()   // there, not here
        fun number(name: String, i: Int) = daily.getJSONArray(name).optDouble(i).takeIf { !it.isNaN() }?.roundToInt()
        fun range(i: Int) = "${number("temperature_2m_min", i)} to ${number("temperature_2m_max", i)} degrees"
        fun sky(i: Int) = describe(number("weather_code", i) ?: -1)
        val where = place.name?.let { " in $it" }.orEmpty()
        if (day == null) return (0 until 7).joinToString(" ", "The next seven days$where. ") { "${Spoken.first(weekday(days[it], today))}, ${sky(it)}, ${range(it)}." }
        val i = days.indexOf(day)
        if (i < 0) throw Problem("The forecast only covers the next 16 days.")
        val rain = number("precipitation_probability_max", i)?.let { ", with a $it% chance of rain or snow" }.orEmpty()
        val now = if (i > 0) "" else answer.getJSONObject("current").let {
            "It's ${it.getDouble("temperature_2m").roundToInt()} degrees$where right now, ${describe(it.getInt("weather_code"))}. "
        }
        return now + "${Spoken.first(spoken.day(day, today))}${if (i > 0) where else ""}, ${sky(i)}, ${range(i)}$rain."
    }

    private fun weekday(day: LocalDate, today: LocalDate) =
        if (day == today) "today" else day.dayOfWeek.name.lowercase()

    companion object {
        /** The codes of the World Meteorological Organization that Open-Meteo uses. */
        fun describe(code: Int) = when (code) {
            0 -> "clear sky"
            1 -> "mostly clear"
            2 -> "partly cloudy"
            3 -> "overcast"
            45, 48 -> "fog"
            51, 53, 55 -> "drizzle"
            56, 57 -> "freezing drizzle"
            61 -> "light rain"
            63 -> "rain"
            65 -> "heavy rain"
            66, 67 -> "freezing rain"
            71 -> "light snow"
            73, 77 -> "snow"
            75 -> "heavy snow"
            80, 81 -> "rain showers"
            82 -> "violent rain showers"
            85, 86 -> "snow showers"
            95 -> "thunderstorms"
            96, 99 -> "thunderstorms with hail"
            else -> "weather I have no word for"
        }

        private fun fetch(url: String): String {
            val connection = URL(url).openConnection() as HttpURLConnection
            connection.connectTimeout = 6_000
            connection.readTimeout = 8_000
            try {
                if (connection.responseCode != 200) throw IOException("${connection.responseCode} from ${connection.url.host}")
                return connection.inputStream.bufferedReader().readText()
            } finally {
                connection.disconnect()
            }
        }
    }
}
