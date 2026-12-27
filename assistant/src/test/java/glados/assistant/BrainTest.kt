package glados.assistant

import glados.assistant.Brain.Choice
import kotlinx.coroutines.flow.take
import kotlinx.coroutines.flow.toList
import kotlinx.coroutines.runBlocking
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Assume.assumeTrue
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config
import java.io.File
import java.time.LocalDateTime

/** The real Gemma in a conversation. Needs its file in GLADOS_BRAIN, and for the last test spoken requests in GLADOS_SAID, see README.md. */
@RunWith(RobolectricTestRunner::class)   // for Android's JSON
@Config(sdk = [34], application = android.app.Application::class)
class BrainTest {
    private val now = LocalDateTime.of(2026, 6, 9, 14, 20)

    private fun with(act: (Brain) -> Unit) {
        val model = System.getenv("GLADOS_BRAIN")
        assumeTrue(model != null)
        Brain(model!!, System.getProperty("java.io.tmpdir")!!, false) { File("src/main/assets", it).readText() }.use(act)
    }

    private fun Brain.does(words: String): Pair<String, Map<String, Any?>> {
        val choice = choose(words, now)
        println("$words: ${(choice as? Choice.Act)?.let { "${it.tool} ${it.arguments}" } ?: (choice as? Choice.Ask)?.question ?: choice}")
        return (choice as? Choice.Act)?.let { it.tool to it.arguments } ?: ("" to emptyMap())
    }

    @Test
    fun `understands what follows on something said before`() = with { brain ->
        assertTrue(brain.works())
        assertEquals("get_weather", brain.does("What's the weather tomorrow?").first)
        brain.settle("Tomorrow, light rain, 12 to 19 degrees.")
        val (tool, arguments) = brain.does("And on Friday?")
        assertEquals("get_weather" to "friday", tool to arguments["day"].toString().lowercase())
        brain.settle("Friday, clear sky, 14 to 24 degrees.")

        assertTrue(brain.choose("Set an alarm", now) is Choice.Ask)
        val (alarm, given) = brain.does("Quarter past eight")
        assertEquals("set_alarm" to "08:15", alarm to given["time"])
        brain.settle("Your alarm is set for 8:15 AM, tomorrow.")
        assertEquals(Choice.Cannot, brain.choose("Send Tom a message that I'm late", now))
        assertEquals(Choice.Chat, brain.choose("What do you think of humans?", now))
        brain.forget()
        assertEquals("control_music", brain.does("Skip this song").first)
    }

    @Test
    fun `talks, and only adds a remark to facts`() = with { brain ->
        runBlocking {
            val told = "Your alarm is set for 6:45 AM, tomorrow."
            val pieces = brain.remark("Wake me up at 6:45", told).toList()
            println(pieces.joinToString(""))
            assertTrue("comes in pieces", pieces.size > 3)
            assertFalse(told in pieces.joinToString(""))
            println(brain.chat("My name is Chell. Who are you?", now).toList().joinToString(""))
            val again = brain.chat("What is my name?", now).toList().joinToString("")
            println(again)
            assertTrue(again, "Chell" in again)

            // Cut off in the middle, and asked something else
            assertEquals(3, brain.chat("Tell me a long story", now).take(3).toList().size)
            assertEquals(2, brain.remark("Wake me up at 6:45", told).take(2).toList().size)
            assertEquals("set_timer", brain.does("Set a timer for 5 minutes").first)
            assertEquals("control_music", brain.does("Skip this song").first)   // without having settled the timer
            assertTrue(brain.chat("Good evening", now).toList().joinToString("").length > 5)
        }
    }

    @Test
    fun hears() = with { brain ->
        val folder = System.getenv("GLADOS_SAID")
        assumeTrue(folder != null)
        assertEquals("play bohemian rhapsody", brain.hear(File(folder!!, "0.wav").readBytes()).lowercase().trimEnd('.'))
        assertEquals("", brain.hear(Wav.of(ShortArray(Wav.RATE))))
    }
}
