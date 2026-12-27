package glados.assistant.voice

import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.flow

/** Cuts a reply into sentences as soon as each of them is complete. */
object Sentences {
    // A full stop only ends a sentence when more text follows, so that "2.5" stays whole.
    private val END = Regex("""(?<=[.!?…]["')]?)\s+|\n+""")

    fun of(text: Flow<String>): Flow<String> = flow {
        var waiting = ""
        suspend fun speak(part: String) = SpeechText.sentences(SpeechText.clean(part)).forEach { emit(it) }
        text.collect { piece ->
            waiting += piece
            while (true) {
                val end = END.find(waiting) ?: break
                speak(waiting.substring(0, end.range.first))
                waiting = waiting.substring(end.range.last + 1)
            }
        }
        speak(waiting)
    }
}
