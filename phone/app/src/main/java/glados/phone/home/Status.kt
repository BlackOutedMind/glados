package glados.phone.home

enum class Doing { STARTING, OFFLINE, IDLE, LISTENING, THINKING, SPEAKING, RINGING, PROBLEM }

class Timer(val id: String, val name: String, val endsAt: Long, val secondsLeft: Int, val running: Boolean)

/** What she is doing, for the screen and the notification. */
data class Status(
    val doing: Doing = Doing.STARTING,
    val heard: String = "",
    val reply: String = "",
    val problem: String = "",
    val muted: Boolean = false,
    val timers: List<Timer> = emptyList(),
    /** Something that is wrong all the time, such as no microphone. Empty if all is well. */
    val trouble: String = "",
    /** Whether her own voice is loaded. Until then Home Assistant sends it. */
    val voice: Boolean = false,
)
