package glados.phone.ears

import android.os.SystemClock
import kotlin.math.PI
import kotlin.math.cos
import kotlin.math.sin

/**
 * Keeps her from answering to herself. The microphone hears her too, and to the "stop" model many short words sound right:
 * it fired in 15 of 100 of her replies, such as at once in "Oh. It's you.", and her own name wakes her.
 *
 * So the same models listen to what the phone plays, and whatever resembles a phrase there doesn't count for a moment.
 */
class Echo(private val load: () -> WakeWords, private val now: () -> Long = SystemClock::elapsedRealtime) {
    private var words: WakeWords? = null
    private var narrow: Narrow? = null
    private val until = HashMap<String, Long>()

    /** Loads the models ahead, so that the first sound isn't late. */
    @Synchronized
    fun prepare() {
        if (words == null) words = load()
    }

    /** Sound on its way to the speaker, a little before it is heard. */
    @Synchronized
    fun plays(sound: ShortArray, rate: Int) {
        val words = words ?: load().also { words = it }
        val narrow = narrow?.takeIf { it.rate == rate } ?: Narrow(rate).also { narrow = it }
        check(words, narrow.next(sound))
    }

    /** Before and after she speaks, as the models look at the silence around a word too. */
    @Synchronized
    fun pause() {
        check(words ?: return, ShortArray(Ears.RATE / 2))
    }

    private fun check(words: WakeWords, sound: ShortArray) {
        for (name in words.resembled(sound, sound.size, RESEMBLES)) until[name] = now() + LASTS_MS
    }

    /** Whether hearing this word now was probably her. */
    @Synchronized
    fun covers(word: String) = now() < (until[word] ?: 0)

    @Synchronized
    fun close() {
        words?.close()
        words = null
    }

    /** From the speaker's rate to the microphone's. */
    internal class Narrow(val rate: Int) {
        private val step = rate / Ears.RATE.toDouble()
        private val reach = (WIDTH * step).toInt() + 1
        private var held = ShortArray(2 * reach)   // from before, starting with silence
        private var at = reach.toDouble()

        fun next(sound: ShortArray): ShortArray {
            val all = held + sound
            val out = ArrayList<Short>((sound.size / step).toInt() + 1)
            while (at + reach < all.size) {
                var sum = 0.0
                var weights = 0.0
                for (i in (at.toInt() - reach + 1)..(at.toInt() + reach)) {
                    val x = (i - at) / step
                    if (x <= -WIDTH || x >= WIDTH) continue
                    val weight = (if (x == 0.0) 1.0 else sin(PI * x) / (PI * x)) * (0.5 + 0.5 * cos(PI * x / WIDTH))
                    sum += weight * all[i]
                    weights += weight
                }
                out += (sum / weights).toInt().coerceIn(-32768, 32767).toShort()
                at += step
            }
            val gone = minOf(all.size, at.toInt() - reach)
            held = all.copyOfRange(gone, all.size)
            at -= gone
            return out.toShortArray()
        }
    }

    private companion object {
        const val WIDTH = 8           // samples of the slower rate on each side
        const val RESEMBLES = 0.1f    // far below what it takes to wake her, as a room changes the sound
        const val LASTS_MS = 2_500L   // what the speaker still holds, and the time the models take
    }
}
