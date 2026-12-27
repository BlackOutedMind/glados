package glados.assistant

import glados.assistant.voice.Request
import glados.assistant.voice.Sentences
import glados.assistant.voice.SpeechFinder
import glados.assistant.voice.Voice
import kotlinx.coroutines.flow.asFlow
import kotlinx.coroutines.flow.toList
import kotlinx.coroutines.runBlocking
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Assume.assumeTrue
import org.junit.Test
import java.io.File
import java.util.Random

class SpeechTest {
    @Test
    fun `sentences come as soon as they are complete`() = runBlocking {
        val text = "It is 2.5 degrees. How dull! \"Really?\" Yes"
        for (size in listOf(1, 3, 100))
            assertEquals(listOf("It is 2.5 degrees.", "How dull!", "\"Really?\"", "Yes"), Sentences.of(text.chunked(size).asFlow()).toList())
    }

    private val finder by lazy { SpeechFinder(File("src/main/assets/silero_vad.onnx").readBytes()) }

    /** Feeds sound until the request is complete. Returns it, and how many seconds that took. */
    private fun listen(sound: ShortArray): Pair<ShortArray, Float> {
        finder.forget()
        val request = Request(finder)
        var used = 0
        for (chunk in sound.asList().chunked(SpeechFinder.CHUNK)) {
            if (chunk.size < SpeechFinder.CHUNK) break
            used += chunk.size
            if (request.add(chunk.toShortArray())) break
        }
        return request.sound() to used / Wav.RATE.toFloat()
    }

    private fun quiet(seconds: Double) = Random(1).let { random -> ShortArray((seconds * Wav.RATE).toInt()) { (random.nextGaussian() * 60).toInt().toShort() } }

    @Test
    fun `gives up when nobody talks`() {
        val (sound, seconds) = listen(quiet(20.0))
        assertEquals(0, sound.size)
        assertTrue("$seconds", seconds in 6f..7f)
    }

    /** Needs the voice, see README.md: she talks to herself. */
    @Test
    fun `hears a request to its end`() {
        val files = File("src/voice/voice")
        assumeTrue(File(files, "language.onnx").exists())
        val spoken = Voice(files, ::println).use { voice -> runBlocking { voice.say("Set a timer for twelve minutes, please.").toList() } }.flatMap { it.asList() }
        val words = ShortArray((spoken.size * Wav.RATE.toLong() / Voice.RATE).toInt()) { (spoken[(it * Voice.RATE.toLong() / Wav.RATE).toInt()] / 3).toShort() }
        val (sound, seconds) = listen(quiet(3.0) + words + quiet(10.0))
        val length = words.size / Wav.RATE.toFloat()
        assertTrue("${sound.size / Wav.RATE.toFloat()} of $length", sound.size / Wav.RATE.toFloat() in length..length + 1.6f)
        assertTrue("$seconds", seconds in 3 + length..3 + length + 1.5f)
    }
}
