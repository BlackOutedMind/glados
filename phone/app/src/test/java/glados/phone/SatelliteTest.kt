package glados.phone

import com.google.protobuf.MessageLite
import glados.phone.home.Cue
import glados.phone.home.Doing
import glados.phone.home.Mouth
import glados.phone.home.Satellite
import glados.phone.proto.*
import glados.phone.proto.VoiceAssistantEvent.*
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.delay
import kotlinx.coroutines.test.TestScope
import kotlinx.coroutines.test.advanceTimeBy
import kotlinx.coroutines.test.currentTime
import kotlinx.coroutines.test.runCurrent
import kotlinx.coroutines.test.runTest
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.IOException

@OptIn(ExperimentalCoroutinesApi::class)
class SatelliteTest {
    private class Bench(val scope: TestScope) : Mouth {
        val sent = mutableListOf<MessageLite>()
        val did = mutableListOf<String>()
        var hasVoice = true
        var streamWorks = true
        val satellite = Satellite(scope.backgroundScope, this, { sent += it }, { println(it) }, { scope.currentTime }).also { it.connected(true) }
        val doing get() = satellite.status.value.doing

        override suspend fun play(url: String) {
            did += "play $url"
            if (!streamWorks) throw IOException("no sound")
            delay(1000)
        }
        override suspend fun say(text: String): Boolean {
            if (!hasVoice) return false
            did += "say $text"
            delay(1000)
            return true
        }
        override suspend fun cue(cue: Cue) {
            did += "$cue"
            delay(150)
        }

        fun event(type: VoiceAssistantEvent, vararg data: Pair<String, String>) {
            satellite.message(VoiceAssistantEventResponse.newBuilder().setEventType(type).addAllData(data.map { (name, value) ->
                VoiceAssistantEventData.newBuilder().setName(name).setValue(value).build()
            }).build())
            scope.runCurrent()
        }
        fun wake() {
            satellite.wake("Hey GLaDOS")
            scope.runCurrent()
        }
        fun ask() {
            wake()
            event(VOICE_ASSISTANT_RUN_START, "url" to "http://ha/tts")
            event(VOICE_ASSISTANT_STT_VAD_END)
            event(VOICE_ASSISTANT_STT_END, "text" to "hello")
        }
        fun answer(text: String, goesOn: Boolean = false) {
            event(VOICE_ASSISTANT_INTENT_END, "continue_conversation" to if (goesOn) "1" else "0", "conversation_id" to "c1")
            event(VOICE_ASSISTANT_TTS_START, "text" to text)
            event(VOICE_ASSISTANT_TTS_END, "url" to "http://ha/tts")
            event(VOICE_ASSISTANT_RUN_END)
        }
        fun pass(ms: Long) = scope.advanceTimeBy(ms)
        val sound get() = sent.filterIsInstance<VoiceAssistantAudio>().sumOf { it.data.size() }
        val finished get() = sent.count { it is VoiceAssistantAnnounceFinished }
        val starts get() = sent.filterIsInstance<VoiceAssistantRequest>().filter { it.start }
        val stops get() = sent.filterIsInstance<VoiceAssistantRequest>().count { !it.start }
    }

    private fun bench(test: Bench.() -> Unit) = runTest { Bench(this).test() }

    @Test
    fun `an answer is said here`() = bench {
        ask()
        assertEquals(Doing.THINKING, doing)
        answer("Hello.")
        assertEquals(Doing.SPEAKING, doing)
        assertEquals("Hello.", satellite.status.value.reply)
        pass(1100)
        assertEquals(Doing.IDLE, doing)
        assertEquals(listOf("LISTEN", "say Hello."), did)
        assertEquals(1, finished)
        assertEquals(0, stops)
    }

    @Test
    fun `nothing said after the wake word is lost`() = bench {
        wake()
        repeat(10) { satellite.hear(ShortArray(512)) }   // Home Assistant isn't ready yet
        assertEquals(0, sound)
        event(VOICE_ASSISTANT_RUN_START)
        satellite.hear(ShortArray(512))
        assertEquals(11 * 1024, sound)
        event(VOICE_ASSISTANT_STT_VAD_END)
        satellite.hear(ShortArray(512))
        assertEquals(11 * 1024, sound)
    }

    @Test
    fun `without her own voice Home Assistant's is played`() = bench {
        hasVoice = false
        ask()
        answer("Hello.")
        assertEquals(listOf("LISTEN", "play http://ha/tts"), did)
    }

    @Test
    fun `a stream is played once, and said here if it fails`() = bench {
        ask()
        event(VOICE_ASSISTANT_INTENT_PROGRESS, "tts_start_streaming" to "1")
        assertEquals(Doing.SPEAKING, doing)
        answer("Hello.")
        pass(1100)
        assertEquals(listOf("LISTEN", "play http://ha/tts"), did)
        assertEquals(Doing.IDLE, doing)

        did.clear()
        streamWorks = false
        ask()
        event(VOICE_ASSISTANT_INTENT_PROGRESS, "tts_start_streaming" to "1")
        answer("Hello again.")
        pass(200)
        assertEquals(listOf("LISTEN", "play http://ha/tts", "say Hello again."), did)
    }

    @Test
    fun `no voice at all is a problem you can see and hear`() = bench {
        hasVoice = false
        streamWorks = false
        ask()
        answer("Hello.")
        pass(10)
        assertEquals(Doing.PROBLEM, doing)
        assertEquals("Hello.", satellite.status.value.reply)
        assertEquals("PROBLEM", did.last())
        assertEquals(1, finished)
        pass(10_000)
        assertEquals(Doing.IDLE, doing)
    }

    @Test
    fun `a question listens again in the same conversation`() = bench {
        ask()
        answer("Which one?", goesOn = true)
        pass(1200)
        assertEquals(listOf("LISTEN", "say Which one?", "QUESTION"), did)
        assertEquals(Doing.LISTENING, doing)
        assertEquals("c1", starts.last().conversationId)
        // Saying nothing is fine then.
        event(VOICE_ASSISTANT_RUN_START)
        event(VOICE_ASSISTANT_ERROR, "code" to "stt-no-text-recognized")
        assertEquals(Doing.IDLE, doing)
        assertEquals("QUESTION", did.last())
    }

    @Test
    fun `hearing no words after the wake word is a problem`() = bench {
        wake()
        event(VOICE_ASSISTANT_RUN_START)
        event(VOICE_ASSISTANT_ERROR, "code" to "stt-no-text-recognized", "message" to "No text recognized")
        event(VOICE_ASSISTANT_RUN_END)
        assertEquals("I heard no words.", satellite.status.value.problem)
        assertEquals("PROBLEM", did.last())
    }

    @Test
    fun `every silence of Home Assistant ends in a problem`() = bench {
        wake()
        pass(5_100)
        assertEquals("Home Assistant doesn't answer.", satellite.status.value.problem)
        wake()
        event(VOICE_ASSISTANT_RUN_START)
        pass(30_100)
        assertEquals(Doing.PROBLEM, doing)
        ask()
        pass(60_100)
        assertEquals(Doing.PROBLEM, doing)
        ask()
        satellite.connected(false)
        assertEquals("I lost Home Assistant.", satellite.status.value.problem)
        pass(10_000)
        assertEquals(Doing.OFFLINE, doing)
        wake()
        assertEquals(Doing.PROBLEM, doing)
    }

    @Test
    fun `a command without a reply gets a small sound`() = bench {
        ask()
        event(VOICE_ASSISTANT_INTENT_END)
        event(VOICE_ASSISTANT_RUN_END)
        pass(200)
        assertEquals(listOf("LISTEN", "DONE"), did)
        assertEquals(Doing.IDLE, doing)
    }

    @Test
    fun `the wake word interrupts her, and leftovers don't end the new question`() = bench {
        ask()
        answer("A very long speech.")
        pass(100)
        wake()
        assertEquals(Doing.LISTENING, doing)
        assertEquals(1, finished)
        event(VOICE_ASSISTANT_RUN_END)
        event(VOICE_ASSISTANT_ERROR, "code" to "cancelled")
        assertEquals(Doing.LISTENING, doing)
        wake()   // the same wake word heard twice
        assertEquals(2, starts.size)
        event(VOICE_ASSISTANT_RUN_START)
        event(VOICE_ASSISTANT_STT_END, "text" to "stop")
        satellite.hush()
        assertEquals(1, stops)
        assertEquals(Doing.IDLE, doing)
    }

    @Test
    fun `announcements`() = bench {
        fun announce(ask: Boolean) = satellite.message(VoiceAssistantAnnounceRequest.newBuilder().setMediaId("http://ha/a")
            .setText("Fire.").setPreannounceMediaId("http://ha/ding").setStartConversation(ask).build())
        announce(ask = false)
        pass(2100)
        assertEquals(listOf("play http://ha/ding", "play http://ha/a"), did)
        assertEquals(1, finished)
        assertEquals(Doing.IDLE, doing)
        streamWorks = false
        announce(ask = true)
        pass(1100)
        assertEquals("say Fire.", did.last())
        assertEquals(Doing.LISTENING, doing)
    }

    @Test
    fun `a timer counts down and rings until told to stop`() = bench {
        fun timer(type: VoiceAssistantTimerEvent, left: Int) = satellite.message(VoiceAssistantTimerEventResponse.newBuilder()
            .setEventType(type).setTimerId("t").setName("pasta").setTotalSeconds(60).setSecondsLeft(left).setIsActive(true).build())
        timer(VoiceAssistantTimerEvent.VOICE_ASSISTANT_TIMER_STARTED, 60)
        assertEquals(60_000L, satellite.status.value.timers.single().endsAt)
        timer(VoiceAssistantTimerEvent.VOICE_ASSISTANT_TIMER_FINISHED, 0)
        pass(5_000)
        assertTrue(satellite.status.value.timers.isEmpty())
        assertEquals("say Your pasta timer is done.", did[1])
        assertEquals(Doing.RINGING, doing)
        wake()
        assertEquals(Doing.IDLE, doing)
        assertTrue(starts.isEmpty())
    }

    @Test
    fun `the word stop only counts while she can be heard`() = bench {
        ask()
        satellite.stopWord()
        assertEquals(Doing.THINKING, doing)
        answer("Hello.")
        satellite.stopWord()
        assertEquals(Doing.IDLE, doing)
    }
}
