package glados.phone.home

import com.google.protobuf.ByteString
import com.google.protobuf.MessageLite
import glados.phone.proto.*
import glados.phone.proto.VoiceAssistantEvent.*
import glados.phone.proto.VoiceAssistantTimerEvent.*
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import java.nio.ByteBuffer
import java.nio.ByteOrder

enum class Cue { LISTEN, DONE, QUESTION, PROBLEM, ALARM }

/** What she can do with the speaker. */
interface Mouth {
    /** Plays sound from Home Assistant to its end. Throws if it doesn't come. */
    suspend fun play(url: String)
    /** Says it with the voice in this phone. False if that isn't loaded or failed before the first word. */
    suspend fun say(text: String): Boolean
    suspend fun cue(cue: Cue)
}

/**
 * One conversation at a time with Home Assistant: from "Hey GLaDOS" to the end of her reply.
 *
 * Every way it can go wrong ends in [fail], with a sound and a text, so that she is never silent without a reason.
 * Not thread-safe: call everything from the same single thread, which is also the scope's.
 */
class Satellite(
    private val scope: CoroutineScope,
    private val mouth: Mouth,
    private val send: (MessageLite) -> Unit,
    private val log: (String) -> Unit,
    private val now: () -> Long,
) {
    private val _status = MutableStateFlow(Status())
    val status = _status.asStateFlow()

    /** One question and its answer. */
    private inner class Turn(val conversation: String, val followsUp: Boolean) {
        var running = false             // Home Assistant has begun and takes sound
        var ended = false               // and has finished its part
        var listening = true
        var url = ""
        var text = ""
        var streamed = false
        var speech: Job? = null
        var spoken = false              // the speech is over
        var goesOn = false
        var next = conversation   // of the turn that follows
        val waiting = ArrayDeque<ByteString>()
        val began = now()
        var heardAt = 0L
    }

    private var turn: Turn? = null
    private var announcement: Job? = null
    private var alarm: Job? = null
    private var guard: Job? = null
    private var connected = false
    private var ignoreUntil = 0L

    private val busy get() = turn != null || announcement != null || alarm != null

    fun change(change: Status.() -> Status) = _status.update(change)

    fun connected(yes: Boolean) {
        connected = yes
        val asked = turn != null
        stopAll()
        if (yes || !asked) rest() else fail("I lost Home Assistant.", "disconnected")
    }

    /** The wake word, or a tap on her. */
    fun wake(phrase: String = "") {
        if (alarm != null) return hush()
        if (turn?.listening == true) return
        if (!connected) return fail("I can't reach Home Assistant.", "offline")
        log("Woken" + (if (phrase.isEmpty()) " by touch" else "") + if (busy) " while ${status.value.doing.name.lowercase()}" else "")
        stopAll()
        begin(phrase)
        scope.launch { mouth.cue(Cue.LISTEN) }
    }

    /** The word "Stop". Unlike a tap it only counts while there is something to hear, as other words sound like it. */
    fun stopWord() {
        if (status.value.doing == Doing.SPEAKING || status.value.doing == Doing.RINGING) hush()
    }

    /** A tap while she talks or thinks. */
    fun hush() {
        if (turn?.listening == true || !busy) return
        log("Told to stop")
        stopAll()
        rest()
    }

    /** Sound from the microphone. Kept from the moment of the wake word, even if Home Assistant takes a while. */
    fun hear(sound: ShortArray) {
        val turn = turn?.takeIf { it.listening } ?: return
        val bytes = ByteBuffer.allocate(2 * sound.size).order(ByteOrder.LITTLE_ENDIAN).apply { asShortBuffer().put(sound) }
        turn.waiting += ByteString.copyFrom(bytes.array())
        if (turn.running) flush(turn)
    }

    private fun flush(turn: Turn) {
        while (turn.waiting.isNotEmpty()) send(VoiceAssistantAudio.newBuilder().setData(turn.waiting.removeFirst()).build())
    }

    private fun begin(phrase: String = "", conversation: String = "", followsUp: Boolean = false) {
        turn = Turn(conversation, followsUp)
        change { copy(doing = Doing.LISTENING, heard = "", reply = "", problem = "") }
        send(VoiceAssistantRequest.newBuilder().setStart(true).setConversationId(conversation).setWakeWordPhrase(phrase).build())
        guard(ANSWER_MS, "Home Assistant doesn't answer.", "no-start")
    }

    fun message(message: MessageLite) {
        when (message) {
            is VoiceAssistantEventResponse -> turn?.let { event(it, message) }
            is VoiceAssistantResponse -> if (message.error && turn?.running == false) fail("Home Assistant refused to listen.", "refused")
            is VoiceAssistantAnnounceRequest -> announce(message)
            is VoiceAssistantTimerEventResponse -> timer(message)
        }
    }

    private fun event(turn: Turn, event: VoiceAssistantEventResponse) {
        fun data(name: String) = event.dataList.find { it.name == name }?.value.orEmpty()
        val type = event.eventType
        if (!turn.running && type != VOICE_ASSISTANT_RUN_START) {
            // Left over from the conversation before this one
            if (type != VOICE_ASSISTANT_ERROR || now() < ignoreUntil) return
        }
        when (type) {
            VOICE_ASSISTANT_RUN_START -> {
                turn.running = true
                turn.url = data("url")
                flush(turn)
                guard(LISTEN_MS, "I couldn't tell when you had finished.", "too-long")
            }
            VOICE_ASSISTANT_STT_VAD_END -> think(turn)
            VOICE_ASSISTANT_STT_END -> {
                think(turn)
                change { copy(heard = data("text").trim()) }
                log("Heard \"${data("text").trim()}\" after ${took(turn.heardAt)}")
            }
            VOICE_ASSISTANT_INTENT_PROGRESS -> if (data("tts_start_streaming") == "1" && turn.url.isNotEmpty()) {
                turn.streamed = true
                speak(turn)
            }
            VOICE_ASSISTANT_INTENT_END -> {
                turn.goesOn = data("continue_conversation") == "1"
                turn.next = data("conversation_id")
            }
            VOICE_ASSISTANT_TTS_START -> {
                turn.text = data("text").trim()
                log("Reply after ${took(turn.heardAt)}: \"${turn.text}\"")
                change { copy(reply = turn.text) }
                if (turn.text.isNotEmpty()) speak(turn)
            }
            VOICE_ASSISTANT_TTS_END -> {
                turn.url = data("url").ifEmpty { turn.url }
                if (turn.text.isNotEmpty()) speak(turn)
            }
            VOICE_ASSISTANT_RUN_END -> {
                turn.ended = true
                if (turn.speech == null) {
                    // A command that needs no words
                    log("Done, without a reply")
                    turn.speech = scope.launch {
                        mouth.cue(Cue.DONE)
                        turn.spoken = true
                        finish(turn)
                    }
                } else finish(turn)
            }
            VOICE_ASSISTANT_ERROR -> {
                val code = data("code")
                // Not answering her question is fine, and so is another phone answering first.
                if (turn.followsUp && code == "stt-no-text-recognized" || code == "duplicate_wake_up_detected") {
                    log("Nothing more to do ($code)")
                    turn.ended = true
                    stopAll()
                    rest()
                } else fail(explain(code, data("message")), code)
            }
            else -> {}
        }
    }

    private fun think(turn: Turn) {
        if (!turn.listening) return
        turn.listening = false
        turn.waiting.clear()
        turn.heardAt = now()
        change { copy(doing = Doing.THINKING) }
        guard(THINK_MS, "I thought about it for a minute and nothing came of it.", "no-reply")
    }

    /** Once per turn: as a stream from Home Assistant if it offers one, else with this phone's own voice, which starts sooner. */
    private fun speak(turn: Turn) {
        if (turn.speech != null) return
        guard?.cancel()
        turn.listening = false
        change { copy(doing = Doing.SPEAKING) }
        turn.speech = scope.launch {
            val done = if (turn.streamed) playOrSay(turn) else sayOrPlay(turn)
            if (this@Satellite.turn !== turn) return@launch
            turn.spoken = true
            send(VoiceAssistantAnnounceFinished.newBuilder().setSuccess(done).build())
            if (!done) return@launch fail("I had an answer, but no voice.", "no-voice", keep = true)
            finish(turn)
        }
    }

    private suspend fun sayOrPlay(turn: Turn): Boolean {
        if (mouth.say(turn.text)) {
            // Her own question. One that comes from the orchestrator already ends with this beep.
            if (turn.goesOn) mouth.cue(Cue.QUESTION)
            return true
        }
        // The address only comes with a later event.
        for (i in 1..ANSWER_MS / 100) if (turn.url.isEmpty()) delay(100)
        return tryToPlay(turn.url)
    }

    private suspend fun playOrSay(turn: Turn): Boolean {
        if (tryToPlay(turn.url)) return true
        for (i in 1..ANSWER_MS / 100) if (turn.text.isEmpty()) delay(100)
        return turn.text.isNotEmpty() && mouth.say(turn.text)
    }

    private suspend fun tryToPlay(url: String): Boolean {
        if (url.isEmpty()) return false
        try {
            mouth.play(url)
            return true
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            log("Sound from Home Assistant failed: ${e.message}")
            return false
        }
    }

    /** When she has finished talking and Home Assistant has too. */
    private fun finish(turn: Turn) {
        if (this.turn !== turn || !turn.spoken) return
        if (!turn.ended) return guard(ANSWER_MS, null, "") { turn.ended = true; finish(turn) }
        guard?.cancel()
        this.turn = null
        if (turn.goesOn) begin(conversation = turn.next, followsUp = true) else rest()
    }

    private fun announce(request: VoiceAssistantAnnounceRequest) {
        log("Announcement: \"${request.text}\"")
        stopAll()
        change { copy(doing = Doing.SPEAKING, heard = "", reply = request.text, problem = "") }
        announcement = scope.launch {
            if (request.preannounceMediaId.isNotEmpty()) tryToPlay(request.preannounceMediaId)
            val done = tryToPlay(request.mediaId) || request.text.isNotEmpty() && mouth.say(request.text)
            announcement = null
            send(VoiceAssistantAnnounceFinished.newBuilder().setSuccess(done).build())
            if (!done) fail("I had something to say, but no voice.", "no-voice", keep = true)
            else if (request.startConversation) begin(followsUp = true)
            else rest()
        }
    }

    private fun timer(event: VoiceAssistantTimerEventResponse) {
        val others = status.value.timers.filter { it.id != event.timerId }
        val timer = Timer(event.timerId, event.name, now() + event.secondsLeft * 1000L, event.secondsLeft, event.isActive)
        val runs = event.eventType == VOICE_ASSISTANT_TIMER_STARTED || event.eventType == VOICE_ASSISTANT_TIMER_UPDATED
        change { copy(timers = (if (runs) others + timer else others).sortedBy { it.endsAt }) }
        if (event.eventType == VOICE_ASSISTANT_TIMER_FINISHED) ring(event.name)
    }

    private fun ring(name: String) {
        stopAll()
        val text = if (name.isEmpty()) "Your timer is done." else "Your $name timer is done."
        log(text)
        change { copy(doing = Doing.RINGING, heard = "", reply = text, problem = "") }
        alarm = scope.launch {
            val until = now() + RING_MS
            mouth.cue(Cue.ALARM)
            mouth.say(text)
            while (now() < until) {
                mouth.cue(Cue.ALARM)
                delay(1500)
            }
            alarm = null
            rest()
        }
    }

    private fun explain(code: String, message: String) = when (code) {
        "stt-no-text-recognized" -> "I heard no words."
        "stt-stream-failed", "stt-provider-missing", "stt-provider-unsupported-metadata" -> "My hearing failed."
        "intent-failed", "intent-not-supported" -> "I couldn't think of an answer."
        "tts-failed", "tts-not-supported" -> "I had an answer, but no voice."
        "timeout", "pipeline-timeout" -> "Home Assistant took too long."
        else -> message.ifEmpty { "Something failed in Home Assistant." }
    }

    /** Shows and sounds what went wrong. [keep] leaves her answer on the screen. */
    private fun fail(problem: String, code: String, keep: Boolean = false) {
        log("Problem ($code): $problem")
        stopAll()
        change { copy(doing = Doing.PROBLEM, problem = problem, reply = if (keep) reply else "") }
        scope.launch { mouth.cue(Cue.PROBLEM) }
        guard(PROBLEM_MS, null, "") { rest() }
    }

    private fun rest() {
        guard?.cancel()
        change { copy(doing = if (connected) Doing.IDLE else Doing.OFFLINE) }
    }

    private fun stopAll() {
        guard?.cancel()
        turn?.let {
            turn = null
            it.speech?.cancel()
            when {
                it.speech != null && !it.spoken -> send(VoiceAssistantAnnounceFinished.newBuilder().setSuccess(true).build())
                !it.ended -> send(VoiceAssistantRequest.newBuilder().setStart(false).build())
            }
            ignoreUntil = now() + LEFTOVER_MS
        }
        announcement?.let {
            announcement = null
            it.cancel()
            send(VoiceAssistantAnnounceFinished.newBuilder().setSuccess(true).build())
        }
        alarm?.cancel()
        alarm = null
    }

    /** If nothing else happens for this long. */
    private fun guard(ms: Long, problem: String?, code: String, otherwise: () -> Unit = {}) {
        guard?.cancel()
        guard = scope.launch {
            delay(ms)
            if (problem != null) fail(problem, code) else otherwise()
        }
    }

    private fun took(since: Long) = "%.1f s".format((now() - (if (since > 0) since else turn?.began ?: now())) / 1000.0)

    private companion object {
        const val ANSWER_MS = 5_000L
        const val LISTEN_MS = 30_000L
        const val THINK_MS = 60_000L
        const val PROBLEM_MS = 8_000L
        const val RING_MS = 120_000L
        const val LEFTOVER_MS = 1_000L
    }
}
