package glados.phone

import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import glados.phone.ears.Ears
import glados.phone.ears.WakeWords
import org.junit.Assert.assertEquals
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

    private fun heard(file: String): List<String> {
        val raw = test.context.assets.open(file).readBytes()
        val quiet = Ears.RATE   // a second before and after
        val sound = ShortArray(raw.size / 2 + 2 * quiet)
        ByteBuffer.wrap(raw).order(ByteOrder.LITTLE_ENDIAN).asShortBuffer().get(sound, quiet, raw.size / 2)
        val app = test.targetContext.assets
        return WakeWords(listOf(WakeWords.load(app, "hey_glados.json"), WakeWords.load(app, "wake/stop.json"))).use { words ->
            // In uneven pieces, as a microphone may give them
            sound.asIterable().chunked(500).flatMap { words.hear(it.toShortArray(), it.size, null) }
        }
    }

    @Test
    fun wakesOnlyForHerName() {
        for (file in test.context.assets.list("")!!.filter { it.endsWith(".raw") }) {
            val expected = when (file.substringBefore('_')) {
                "hey" -> listOf("Hey GLaDOS")
                "stop" -> listOf("Stop")
                else -> emptyList()
            }
            assertEquals(file, expected, heard(file))
        }
    }
}
