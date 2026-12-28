package glados.phone

import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import glados.phone.ears.Ears
import glados.phone.ears.Echo
import glados.phone.ears.WakeWords
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith
import java.nio.ByteBuffer
import java.nio.ByteOrder

/**
 * The files are 16 kHz raw sound: hey_*.raw starts with the wake word, stop_*.raw is "Stop", no_*.raw is
 * other speech. Two voices, both computer-made.
 */
@RunWith(AndroidJUnit4::class)
class WakeWordTest {
    private val test = InstrumentationRegistry.getInstrumentation()

    private fun words() = test.targetContext.assets.let { WakeWords(listOf(WakeWords.load(it, "hey_glados.json"), WakeWords.load(it, "wake/stop.json"))) }

    private fun heard(file: String): List<String> {
        val raw = test.context.assets.open(file).readBytes()
        val quiet = Ears.RATE   // a second before and after
        val sound = ShortArray(raw.size / 2 + 2 * quiet)
        ByteBuffer.wrap(raw).order(ByteOrder.LITTLE_ENDIAN).asShortBuffer().get(sound, quiet, raw.size / 2)
        return words().use { words ->
            // In uneven pieces, as a microphone may give them
            sound.asIterable().chunked(500).flatMap { words.hear(it.toShortArray(), it.size, null) }
        }
    }

    @Test
    fun wakesOnlyForHerName() {
        for (file in test.context.assets.list("")!!.filter { it.endsWith(".raw") && !it.startsWith("hers_") }) {
            val expected = when (file.substringBefore('_')) {
                "hey" -> listOf("Hey GLaDOS")
                "stop" -> listOf("Stop")
                else -> emptyList()
            }
            assertEquals(file, expected, heard(file))
        }
    }

    /** hers_*.raw is her own voice at 44.1 kHz: "Oh. It's you.", which the "stop" model takes for its word, and "I'm GLaDOS." */
    @Test
    fun knowsHerOwnVoice() {
        for ((file, word) in listOf("hers_oh.raw" to "Stop", "hers_name.raw" to "Hey GLaDOS")) {
            var now = 0L
            val echo = Echo(::words) { now }
            val raw = test.context.assets.open(file).readBytes()
            val sound = ShortArray(raw.size / 2).also { ByteBuffer.wrap(raw).order(ByteOrder.LITTLE_ENDIAN).asShortBuffer().get(it) }
            echo.pause()
            assertTrue(!echo.covers(word))
            sound.asIterable().chunked(1024).forEach { echo.plays(it.toShortArray(), 44_100) }
            echo.pause()
            assertTrue(file, echo.covers(word))
            now += 2_500
            assertTrue(!echo.covers(word))
            echo.close()
        }
    }
}
