package glados.phone

import android.content.Intent
import android.os.Bundle
import android.provider.Settings as Android
import androidx.appcompat.app.AppCompatActivity
import androidx.core.net.toUri
import androidx.core.view.ViewCompat
import androidx.core.view.WindowInsetsCompat
import androidx.preference.EditTextPreference
import androidx.preference.Preference
import androidx.preference.PreferenceFragmentCompat
import java.io.File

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
            val context = requireContext()
            Settings(context).run { identity }   // makes one up if there is none
            setPreferencesFromResource(R.xml.settings, root)
            fun on(key: String, act: () -> Unit) = findPreference<Preference>(key)!!.setOnPreferenceClickListener { act(); true }
            val app = "package:${context.packageName}".toUri()

            findPreference<EditTextPreference>("identity")!!.setOnPreferenceChangeListener { _, value ->
                Settings.IDENTITY.matches(value.toString().trim().uppercase())
            }
            on("overlay") { startActivity(Intent(Android.ACTION_MANAGE_OVERLAY_PERMISSION, app)) }
            on("battery") { startActivity(Intent(Android.ACTION_APPLICATION_DETAILS_SETTINGS, app)) }
            on("test") { HomeService.running.value?.test() }
            on("restart") { restart() }
            on("log") {
                val text = Journal(File(context.filesDir, "journal.txt")).text().takeLast(90_000)
                startActivity(Intent.createChooser(Intent(Intent.ACTION_SEND).setType("text/plain").putExtra(Intent.EXTRA_TEXT, text), "GLaDOS log"))
            }
        }

        override fun onResume() {
            super.onResume()
            findPreference<Preference>("overlay")!!.summary =
                if (Android.canDrawOverlays(requireContext())) "On. She opens after a restart, once you unlock the phone, and again if the phone closes her."
                else "Off. Tap, and allow GLaDOS to display over other apps."
        }

        /** Names, the identity and the voice only count from a new start. */
        private fun restart() {
            val context = requireContext()
            context.stopService(Intent(context, HomeService::class.java))
            requireActivity().finish()   // her own screen starts the service again
        }
    }
}
