package glados.assistant.phone

import android.app.AlarmManager
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.net.Uri
import glados.assistant.FaceActivity
import glados.assistant.R
import org.json.JSONArray
import org.json.JSONObject
import java.time.LocalDateTime
import java.time.ZoneId

/** Her own reminders: kept on the phone, and shown as notifications at their time. */
class Reminders(private val context: Context) {
    data class Reminder(val id: Int, val text: String, val at: LocalDateTime, val repeat: String)

    private val store = context.getSharedPreferences("reminders", Context.MODE_PRIVATE)
    private val alarms = context.getSystemService(AlarmManager::class.java)

    fun all(): List<Reminder> = synchronized(LOCK) {
        val saved = JSONArray(store.getString("all", "[]"))
        List(saved.length()) { saved.getJSONObject(it) }
            .map { Reminder(it.getInt("id"), it.getString("text"), LocalDateTime.parse(it.getString("at")), it.getString("repeat")) }
            .sortedBy { it.at }
    }

    fun add(text: String, at: LocalDateTime, repeat: String): Unit = synchronized(LOCK) {
        val id = store.getInt("next", 1)
        store.edit().putInt("next", id + 1).commit()
        val reminder = Reminder(id, text, at, repeat)
        save(all() + reminder)
        schedule(reminder)
    }

    fun delete(reminder: Reminder): Unit = synchronized(LOCK) {
        save(all() - reminder)
        alarms.cancel(alarm(reminder.id))
    }

    /** Shows what is due, and sets the alarms for the rest, which Android forgets when it restarts. */
    fun catchUp(now: LocalDateTime = LocalDateTime.now()): Unit = synchronized(LOCK) {
        val kept = all().mapNotNull { reminder ->
            if (reminder.at > now) return@mapNotNull reminder
            show(reminder)
            val step = when (reminder.repeat) { "daily" -> 1L; "weekly" -> 7L; else -> return@mapNotNull null }
            reminder.copy(at = generateSequence(reminder.at) { it.plusDays(step) }.first { it > now })
        }
        save(kept)
        kept.forEach(::schedule)
    }

    private fun save(reminders: List<Reminder>) {
        val saved = JSONArray(reminders.map {
            JSONObject().put("id", it.id).put("text", it.text).put("at", it.at.toString()).put("repeat", it.repeat)
        })
        store.edit().putString("all", saved.toString()).commit()
    }

    private fun schedule(reminder: Reminder) {
        val at = reminder.at.atZone(ZoneId.systemDefault()).toInstant().toEpochMilli()
        // Exact, also while the phone sleeps. If the user took that away, about on time.
        if (alarms.canScheduleExactAlarms()) alarms.setExactAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, at, alarm(reminder.id))
        else alarms.setAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, at, alarm(reminder.id))
    }

    private fun alarm(id: Int) = PendingIntent.getBroadcast(context, id,
        Intent(context, Due::class.java).setData(Uri.parse("reminder:$id")), PendingIntent.FLAG_IMMUTABLE)

    private fun show(reminder: Reminder) {
        val notifications = context.getSystemService(NotificationManager::class.java)
        notifications.createNotificationChannel(NotificationChannel("reminders", "Reminders", NotificationManager.IMPORTANCE_HIGH))
        notifications.notify(reminder.id, Notification.Builder(context, "reminders").setSmallIcon(R.drawable.eye_small)
            .setContentTitle(Spoken.first(reminder.text)).setContentText("You asked me to remind you. So this one is on you.")
            .setWhen(reminder.at.atZone(ZoneId.systemDefault()).toInstant().toEpochMilli()).setShowWhen(true).setAutoCancel(true)
            .setCategory(Notification.CATEGORY_REMINDER)
            .setContentIntent(PendingIntent.getActivity(context, 0, Intent(context, FaceActivity::class.java), PendingIntent.FLAG_IMMUTABLE)).build())
    }

    /** At the time of a reminder, and after a restart, an update or a change of the clock. */
    class Due : BroadcastReceiver() {
        override fun onReceive(context: Context, intent: Intent) = Reminders(context).catchUp()
    }

    private companion object {
        val LOCK = Any()
    }
}
