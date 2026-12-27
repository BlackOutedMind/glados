package glados.assistant.voice

import android.media.AudioAttributes
import android.media.AudioFormat
import android.media.AudioTrack
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.coroutineScope
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.io.IOException
import kotlin.math.PI
import kotlin.math.sin
import kotlin.math.sqrt

/** What a short sound means. */
enum class Cue { LISTEN, PROBLEM }

/** Everything she says and every sound she makes. */
class Speaker(private val voice: suspend () -> Voice?, private val log: (String) -> Unit) {
    /** How loud she is right now, 0 to 1, for the screen. */
    val level: Float get() = levels()
    @Volatile private var levels: () -> Float = { 0f }

    /**
     * Speaks a reply while it is still being written, piece by piece in [text].
     * Returns whether any of it was heard. Everything in [text] is taken in any case.
     */
    suspend fun say(text: Flow<String>): Boolean = coroutineScope {
        val sentences = Channel<Flow<ShortArray>>(Channel.UNLIMITED)
        launch {
            // The voice starts on each sentence at once, so that the next is ready when the last one ends.
            try {
                Sentences.of(text).collect { sentence -> voice()?.let { sentences.send(it.say(sentence)) } }
            } finally {
                sentences.close()
            }
        }
        var sound: Sound? = null
        try {
            for (sentence in sentences) {
                val out = sound ?: Sound(Voice.RATE).also { sound = it }
                try {
                    sentence.collect { out.write(it) }
                } catch (e: CancellationException) {
                    throw e
                } catch (e: Exception) {
                    log("The voice failed: $e")
                    continue
                }
                out.write(ShortArray(Voice.RATE / 6))
            }
            sound?.finish()
            (sound?.written ?: 0) > 0
        } finally {
            sound?.close()
        }
    }

    suspend fun cue(cue: Cue) {
        val sound = Sound(Voice.RATE)
        try {
            sound.write(Cues.of(cue))
            sound.finish()
        } finally {
            sound.close()
        }
    }

    /** Raw sound to the speaker, waiting while there is more than it can take. */
    private inner class Sound(rate: Int) {
        private val track = AudioTrack.Builder()
            .setAudioAttributes(AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_ASSISTANT)
                .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH).build())
            .setAudioFormat(AudioFormat.Builder().setSampleRate(rate).setEncoding(AudioFormat.ENCODING_PCM_16BIT)
                .setChannelMask(AudioFormat.CHANNEL_OUT_MONO).build())
            .setBufferSizeInBytes(maxOf(rate / 2, AudioTrack.getMinBufferSize(rate, AudioFormat.CHANNEL_OUT_MONO, AudioFormat.ENCODING_PCM_16BIT)))
            .build()
        private val loudness = java.util.concurrent.CopyOnWriteArrayList<Float>()
        var written = 0
            private set

        init {
            track.play()
            levels = { runCatching { loudness.getOrNull(track.playbackHeadPosition / BLOCK) }.getOrNull() ?: 0f }
        }

        suspend fun write(sound: ShortArray) = withContext(Dispatchers.IO) {
            for (from in sound.indices step BLOCK) loudness += loudness(sound, from, minOf(from + BLOCK, sound.size))
            var at = 0
            while (at < sound.size && isActive) {
                val n = track.write(sound, at, minOf(BLOCK, sound.size - at))
                if (n < 0) throw IOException("the speaker gave error $n")
                at += n
                written += n
            }
        }

        /** Waits until all of it was heard. */
        suspend fun finish() {
            track.stop()   // plays what is left
            var last = -1
            while (track.playbackHeadPosition < written && track.playbackHeadPosition != last) {
                last = track.playbackHeadPosition
                delay(if (written - last > 4 * BLOCK) 60 else 30)
            }
        }

        fun close() {
            levels = { 0f }
            runCatching { track.pause(); track.flush() }
            track.release()
        }
    }

    companion object {
        private const val BLOCK = 1024

        internal fun loudness(sound: ShortArray, from: Int, to: Int): Float {
            var sum = 0.0
            for (i in from until to) sum += sound[i].toDouble() * sound[i]
            return (sqrt(sum / (to - from)) / 9000).toFloat().coerceAtMost(1f)
        }
    }
}

/** Her short sounds. */
internal object Cues {
    fun of(cue: Cue) = when (cue) {
        Cue.LISTEN -> tones(620 to 60, 930 to 90)
        Cue.PROBLEM -> tones(392 to 130, 0 to 40, 294 to 220)
    }

    /** Pitch and milliseconds for each. A pitch of 0 is a pause. */
    private fun tones(vararg notes: Pair<Int, Int>, loud: Double = 0.2): ShortArray {
        val out = ArrayList<Short>()
        for ((pitch, ms) in notes) {
            val n = Voice.RATE * ms / 1000
            for (i in 0 until n) {
                val shape = minOf(1.0, i / 200.0, (n - i) / (n * 0.6))
                val wave = sin(2 * PI * pitch * i / Voice.RATE) + 0.3 * sin(4 * PI * pitch * i / Voice.RATE)
                out += if (pitch == 0) 0 else (wave * shape * loud * 25000).toInt().toShort()
            }
        }
        return out.toShortArray()
    }
}
