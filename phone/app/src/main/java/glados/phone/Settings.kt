package glados.phone

import android.content.Context
import android.content.SharedPreferences
import androidx.core.content.edit
import androidx.preference.PreferenceManager
import kotlin.random.Random

/** The names are also in res/xml/settings.xml. */
class Settings(context: Context) {
    val store: SharedPreferences = PreferenceManager.getDefaultSharedPreferences(context)

    val name get() = store.getString("name", null)?.trim()?.ifEmpty { null } ?: "GLaDOS"

    /** How Home Assistant tells devices apart. Made up once, as Android doesn't give out the real one. */
    val identity: String
        get() = store.getString("identity", null)?.trim()?.uppercase()?.takeIf { IDENTITY.matches(it) }
            ?: Random.nextBytes(6).also { it[0] = 2 }.joinToString(":") { "%02X".format(it) }.also { store.edit { putString("identity", it) } }

    /** The wake word's cutoff, or null for the one it came with. */
    val cutoff get() = when (store.getString("sensitivity", "normal")) {
        "high" -> 0.88f
        "low" -> 0.98f
        else -> null
    }
    val ownVoice get() = store.getBoolean("own_voice", true)
    val screenOn get() = store.getBoolean("screen_on", true)

    var volume: Float
        get() = store.getFloat("volume", 1f)
        set(value) = store.edit { putFloat("volume", value) }
    var silent: Boolean
        get() = store.getBoolean("silent", false)
        set(value) = store.edit { putBoolean("silent", value) }
    var deaf: Boolean
        get() = store.getBoolean("deaf", false)
        set(value) = store.edit { putBoolean("deaf", value) }

    companion object {
        val IDENTITY = Regex("([0-9A-F]{2}:){5}[0-9A-F]{2}")
    }
}
