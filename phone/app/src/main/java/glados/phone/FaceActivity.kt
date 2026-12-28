package glados.phone

import android.Manifest
import android.annotation.SuppressLint
import android.app.Activity
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Build
import android.os.Bundle
import android.os.PowerManager
import android.provider.Settings as Android
import android.view.WindowManager
import androidx.core.net.toUri
import androidx.core.view.ViewCompat
import androidx.core.view.WindowCompat
import androidx.core.view.WindowInsetsCompat
import androidx.core.view.WindowInsetsControllerCompat
import glados.phone.home.Doing
import glados.phone.home.Status
import glados.phone.ui.FaceView
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.flow.collectLatest
import kotlinx.coroutines.launch

/** Her on the screen. */
class FaceActivity : Activity() {
    private lateinit var view: FaceView
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main)

    override fun onCreate(state: Bundle?) {
        super.onCreate(state)
        view = FaceView(this).apply {
            onTap = { HomeService.running.value?.tap() ?: wakeUp() }
            onMute = { HomeService.running.value?.let { it.deafen(!it.settings.deaf) } }
            onSettings = { startActivity(Intent(context, SettingsActivity::class.java)) }
            level = {
                when (status.doing) {
                    Doing.SPEAKING, Doing.RINGING, Doing.PROBLEM -> HomeService.running.value?.speaker?.level ?: 0f
                    Doing.LISTENING -> HomeService.running.value?.around ?: 0f
                    else -> 0f
                }
            }
        }
        setContentView(view)
        WindowCompat.setDecorFitsSystemWindows(window, false)
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.P)
            window.attributes = window.attributes.apply { layoutInDisplayCutoutMode = WindowManager.LayoutParams.LAYOUT_IN_DISPLAY_CUTOUT_MODE_SHORT_EDGES }
        ViewCompat.setOnApplyWindowInsetsListener(view) { _, insets ->
            val edges = insets.getInsetsIgnoringVisibility(WindowInsetsCompat.Type.displayCutout() or WindowInsetsCompat.Type.navigationBars())
            view.insets(edges.top, edges.bottom)
            insets
        }
        scope.launch {
            HomeService.running.collectLatest { service ->
                if (service == null) view.status = Status() else service.satellite.status.collect { view.status = it }
            }
        }
        Guard.watch(this)
    }

    override fun onResume() {
        super.onResume()
        WindowInsetsControllerCompat(window, view).apply {
            systemBarsBehavior = WindowInsetsControllerCompat.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE
            hide(WindowInsetsCompat.Type.systemBars())
        }
        if (Settings(this).screenOn) window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        else window.clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        wakeUp()
    }

    private fun wakeUp() {
        if (checkSelfPermission(Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED) {
            if (HomeService.running.value == null) startForegroundService(Intent(this, HomeService::class.java))
            return
        }
        val wanted = mutableListOf(Manifest.permission.RECORD_AUDIO)
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) wanted += Manifest.permission.POST_NOTIFICATIONS
        requestPermissions(wanted.toTypedArray(), 1)
    }

    @SuppressLint("BatteryLife")   // she has to listen all the time
    override fun onRequestPermissionsResult(code: Int, names: Array<out String>, results: IntArray) {
        if (results.firstOrNull() != PackageManager.PERMISSION_GRANTED) {
            view.status = Status(trouble = "I need the microphone. Tap me to allow it, or allow it in the phone's settings.")
            return
        }
        wakeUp()
        if (!getSystemService(PowerManager::class.java).isIgnoringBatteryOptimizations(packageName))
            startActivity(Intent(Android.ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS, "package:$packageName".toUri()))
    }

    override fun onDestroy() {
        scope.cancel()
        super.onDestroy()
    }
}
