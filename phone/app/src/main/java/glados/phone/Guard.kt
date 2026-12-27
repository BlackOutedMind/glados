package glados.phone

import android.app.AlarmManager
import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.os.SystemClock
import android.provider.Settings as Android

/**
 * Starts her with the phone, after an update, and again when the phone closed her.
 *
 * Android only gives the microphone to an app that was on the screen, so this opens the screen rather than the service.
 * That in turn needs "Display over other apps".
 */
class Guard : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        watch(context)
        if (HomeService.running.value == null) open(context, intent.action?.substringAfterLast('.') ?: "guard")
    }

    companion object {
        fun open(context: Context, by: String) {
            if (!Android.canDrawOverlays(context)) return
            Journal(java.io.File(context.filesDir, "journal.txt")).add("Opened by $by")
            context.startActivity(Intent(context, FaceActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
        }

        fun watch(context: Context) {
            val again = PendingIntent.getBroadcast(context, 0, Intent(context, Guard::class.java).setAction("guard"), PendingIntent.FLAG_IMMUTABLE)
            context.getSystemService(AlarmManager::class.java)
                .setAndAllowWhileIdle(AlarmManager.ELAPSED_REALTIME_WAKEUP, SystemClock.elapsedRealtime() + 10 * 60_000, again)
        }
    }
}
