package glados.assistant

enum class Doing { STARTING, IDLE, LISTENING, THINKING, SPEAKING, PROBLEM }

/** What she is doing, for the screen. */
data class Status(
    val doing: Doing = Doing.STARTING,
    val heard: String = "",
    val reply: String = "",
    /** Why she isn't ready, or what is missing. Empty if all is well. */
    val trouble: String = "",
)
