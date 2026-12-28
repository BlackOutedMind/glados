package glados.phone

import glados.phone.voice.SpeechText
import glados.phone.voice.Voice
import glados.phone.voice.VoiceServer
import kotlinx.coroutines.flow.toList
import kotlinx.coroutines.runBlocking
import org.junit.Assert.assertTrue
import org.junit.Assume.assumeTrue
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config
import java.io.File
import java.net.Socket
import kotlin.math.abs

/** Needs the voice files, see README.md. Writes what she said to the folder in GLADOS_SOUNDS. */
@RunWith(RobolectricTestRunner::class)   // for Android's JSON
@Config(sdk = [34])
class VoiceTest {
    private val files = File("src/voice/voice")

    @Test
    fun `speaks, and starts before she has finished the sentence`() {
        assumeTrue(File(files, "language.onnx").exists())
        Voice(files, 4, ::println).use { voice ->
            val text = "Oh. It's you. The weather today is 23.5 degrees, with a 40% chance of regret. Your laundry list has 14 items."
            val pieces = runBlocking {
                voice.say("Hello.").toList()
                SpeechText.sentences(SpeechText.clean(text)).flatMap { voice.say(it).toList() + listOf(ShortArray(Voice.RATE / 6)) }
            }
            assertTrue("${pieces.size}", pieces.size > 8)
            val sound = pieces.flatMap { it.asIterable() }
            assertTrue(sound.size / Voice.RATE in 6..14)
            assertTrue(sound.maxOf { abs(it.toInt()) } in 20_000..32_767)
            System.getenv("GLADOS_SOUNDS")?.let { folder ->
                File(folder, "app.raw").outputStream().use { out -> sound.forEach { out.write(it.toInt()); out.write(it.toInt() shr 8) } }
            }

            VoiceServer(18201, voice.styles, { text, style -> voice.say(text, style) }, ::println).use { server ->
                server.start()
                Thread.sleep(300)
                Socket("localhost", 18201).use { socket ->
                    socket.getOutputStream().write("{\"type\":\"synthesize\",\"data\":{\"text\":\"Hello.\"}}\n".toByteArray())
                    val head = socket.getInputStream().bufferedReader(Charsets.ISO_8859_1).readLine()
                    assertTrue(head, "audio-start" in head)
                }
            }
        }
    }
}
