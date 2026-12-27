package glados.phone

import glados.phone.voice.Frontend
import glados.phone.voice.Numbers
import glados.phone.voice.SpeechText
import org.junit.Assert.assertEquals
import org.junit.Assume.assumeTrue
import org.junit.Test
import java.io.File

class ReadingTest {
    @Test
    fun `cleans a reply as voice does`() {
        assertEquals("The Glad oss server is at 192 dot 168 dot 1 dot 90, 23 degrees Celsius.",
            SpeechText.clean("**The** GLaDOS server is at `192.168.1.90`, 23°C. 🙂"))
        assertEquals("Fine. At 7 o'clock, or 17 45.", SpeechText.clean("*sighs* Fine. At 7:00, or 17:45."))
        assertEquals("See a link.", SpeechText.clean("See https://example.com/a?b=c."))
    }

    @Test
    fun `cuts long sentences at a comma`() {
        val long = "word ".repeat(50) + "end, " + "more ".repeat(40) + "done."
        val pieces = SpeechText.sentences(long)
        assertEquals(2, pieces.size)
        assertEquals("end,", pieces[0].takeLast(4))
        assertEquals(listOf("One.", "Two!"), SpeechText.sentences("One. ... Two!"))
    }

    @Test
    fun `writes numbers out`() {
        mapOf("1234" to "twelve thirty-four", "2026" to "twenty twenty-six", "1100" to "eleven hundred", "2005" to "two thousand five",
            "12,345" to "twelve thousand, three hundred forty-five", "101st" to "one hundred and first", "20th" to "twentieth",
            "23.5" to "twenty-three point five", "$1.50" to "one dollar, fifty cents", "1000001" to "one million one")
            .forEach { (number, words) -> assertEquals(words, Numbers.spellOut(number)) }
    }

    /** Against voice/: see "Check it against the original" in README.md. */
    @Test
    fun `reads sentences exactly as the original`() {
        val file = File(System.getenv("GLADOS_READINGS") ?: "none")
        val voice = File("src/voice/voice")
        assumeTrue(file.exists() && voice.exists())
        val frontend = Frontend { File(voice, it).inputStream() }
        var wrong = 0
        val lines = file.readLines()
        for (line in lines) {
            val (raw, cleaned, readings) = line.split('\t')
            val text = raw.replace("\\n", "\n")
            val clean = SpeechText.clean(text)
            val found = SpeechText.sentences(clean).joinToString("|") {
                val r = frontend.read(it)
                listOf(r.pieces, r.sounds, r.tones, r.pieceOfSound.map(Int::toLong).toLongArray()).joinToString(";") { it.joinToString(",") }
            }
            if (clean.replace("\n", "\\n") != cleaned || found != readings) if (wrong++ < 10) println("DIFFERENT: $raw\n  $cleaned\n  $clean")
        }
        println("${lines.size} texts compared")
        assertEquals(0, wrong)
    }
}
