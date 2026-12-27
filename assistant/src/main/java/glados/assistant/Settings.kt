package glados.assistant

import android.content.Context
import android.content.SharedPreferences
import androidx.core.content.edit
import androidx.preference.PreferenceManager
import java.util.Locale

/** The names are also in res/xml/settings.xml. */
class Settings(context: Context) {
    val store: SharedPreferences = PreferenceManager.getDefaultSharedPreferences(context)

    val home get() = text("home")
    val work get() = text("work")
    val calendar get() = text("calendar")?.toLongOrNull()
    val fahrenheit get() = when (text("degrees")) { "f" -> true; "c" -> false; else -> Locale.getDefault().country in listOf("US", "LR", "BS", "BZ", "KY", "PW") }

    /** Whether to run her brain on the graphics chip. She turns it off by herself where it doesn't work. */
    var graphics: Boolean
        get() = store.getBoolean("graphics", true)
        set(value) = store.edit(commit = true) { putBoolean("graphics", value) }

    /** On while the graphics chip is being tried. Still on at the next start if that took the app down. */
    var trying: Boolean
        get() = store.getBoolean("trying", false)
        set(value) = store.edit(commit = true) { putBoolean("trying", value) }

    private fun text(name: String) = store.getString(name, null)?.trim()?.ifEmpty { null }
}
