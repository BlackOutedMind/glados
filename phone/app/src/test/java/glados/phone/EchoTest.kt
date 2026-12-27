package glados.phone

import glados.phone.ears.Echo
import org.junit.Assert.assertEquals
import org.junit.Test
import kotlin.math.PI
import kotlin.math.abs
import kotlin.math.sin

class EchoTest {
    private fun tone(pitch: Int, rate: Int) = ShortArray(rate) { (10_000 * sin(2 * PI * pitch * it / rate)).toInt().toShort() }

    @Test
    fun `changes the rate, whatever the size of the pieces`() {
        for (rate in listOf(16_000, 22_050, 44_100, 48_000)) {
            val whole = Echo.Narrow(rate).next(tone(1000, rate))
            assertEquals(16_000.0, whole.size.toDouble(), 20.0)
            // Still the same tone: it repeats every 16 samples and is as loud
            for (i in 100 until 15_000) assertEquals(whole[i].toDouble(), whole[i + 16].toDouble(), 30.0)
            assertEquals(10_000.0, whole.drop(100).take(1000).maxOf { abs(it.toInt()) }.toDouble(), 300.0)

            val narrow = Echo.Narrow(rate)
            val pieces = tone(1000, rate).asIterable().chunked(777).flatMap { narrow.next(it.toShortArray()).asIterable() }
            // Rounding decides whether the very last one is already there.
            assertEquals(whole.take(15_990), pieces.take(15_990))
        }
    }

    @Test
    fun `leaves out what the microphone's rate can't hold`() {
        val high = Echo.Narrow(44_100).next(tone(12_000, 44_100))
        assertEquals(0.0, high.drop(100).maxOf { abs(it.toInt()) }.toDouble(), 300.0)
    }
}
