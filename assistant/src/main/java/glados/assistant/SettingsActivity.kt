package glados.assistant

import android.Manifest
import android.app.role.RoleManager
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Bundle
import android.provider.Settings as Android
import androidx.appcompat.app.AppCompatActivity
import androidx.core.view.ViewCompat
import androidx.core.view.WindowInsetsCompat
import androidx.preference.ListPreference
import androidx.preference.Preference
import androidx.preference.PreferenceFragmentCompat
import glados.assistant.phone.PhoneCalendar

class SettingsActivity : AppCompatActivity() {
    override fun onCreate(state: Bundle?) {
        super.onCreate(state)
        if (state == null) supportFragmentManager.beginTransaction().replace(android.R.id.content, Page()).commit()
        ViewCompat.setOnApplyWindowInsetsListener(findViewById(android.R.id.content)) { view, insets ->
            val bars = insets.getInsets(WindowInsetsCompat.Type.systemBars() or WindowInsetsCompat.Type.displayCutout())
            view.setPadding(bars.left, bars.top, bars.right, bars.bottom)
            WindowInsetsCompat.CONSUMED
        }
    }

    class Page : PreferenceFragmentCompat() {
        override fun onCreatePreferences(state: Bundle?, root: String?) {
            setPreferencesFromResource(R.xml.settings, root)
            findPreference<Preference>("assistant")!!.setOnPreferenceClickListener {
                startActivity(Intent(Android.ACTION_VOICE_INPUT_SETTINGS))
                true
            }
            findPreference<Preference>("log")!!.setOnPreferenceClickListener {
                val text = (requireContext().applicationContext as GladosApp).glados.journal.text().takeLast(90_000)
                startActivity(Intent.createChooser(Intent(Intent.ACTION_SEND).setType("text/plain").putExtra(Intent.EXTRA_TEXT, text), "GLaDOS log"))
                true
            }
        }

        override fun onResume() {
            super.onResume()
            val context = requireContext()
            val chosen = context.getSystemService(RoleManager::class.java).isRoleHeld(RoleManager.ROLE_ASSISTANT)
            findPreference<Preference>("assistant")!!.summary =
                if (chosen) "She is the phone's assistant." else "Tap, and choose GLaDOS as the digital assistant app."
            findPreference<ListPreference>("calendar")!!.apply {
                val allowed = context.checkSelfPermission(Manifest.permission.READ_CALENDAR) == PackageManager.PERMISSION_GRANTED
                val books = if (allowed) PhoneCalendar(context, null).books() else emptyList()
                isEnabled = books.isNotEmpty()
                entries = books.map { "${it.name} (${it.account})" }.toTypedArray()
                entryValues = books.map { it.id.toString() }.toTypedArray()
                summary = when {
                    !allowed -> "Ask her about your calendar once, to allow it."
                    books.isEmpty() -> "There is none on this phone that she can write to."
                    else -> null
                }
                if (books.isNotEmpty()) setSummaryProvider { entry ?: "${books[0].name} (${books[0].account})" }
            }
        }
    }
}
