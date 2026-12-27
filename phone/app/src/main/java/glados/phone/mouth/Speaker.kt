package glados.phone.mouth

import android.content.Context
import android.media.AudioAttributes
import android.media.AudioFormat
import android.media.AudioTrack
import androidx.annotation.OptIn
import androidx.media3.common.C
import androidx.media3.common.MediaItem
import androidx.media3.common.PlaybackException
import androidx.media3.common.Player
import androidx.media3.common.util.UnstableApi
import androidx.media3.exoplayer.DefaultRenderersFactory
import androidx.media3.exoplayer.ExoPlayer
import androidx.media3.exoplayer.source.DefaultMediaSourceFactory
import androidx.media3.exoplayer.upstream.DefaultLoadErrorHandlingPolicy
import androidx.media3.exoplayer.audio.DefaultAudioSink
import androidx.media3.exoplayer.audio.TeeAudioProcessor
import glados.phone.ears.Echo
import glados.phone.home.Cue
import glados.phone.home.Mouth
import glados.phone.voice.SpeechText
import glados.phone.voice.Voice
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.isActive
import kotlinx.coroutines.withContext
import kotlinx.coroutines.withTimeoutOrNull
import java.io.IOException
import java.nio.ByteBuffer
import java.nio.ByteOrder
import kotlin.math.PI
import kotlin.math.sin
import kotlin.math.sqrt

/** Everything she says and every sound she makes. */
class Speaker(
    private val context: Context,
    private val voice: () -> Voice?,
    private val echo: Echo,
    private val log: (String) -> Unit,
) : Mouth {
    /** 0 to 1, as Home Assistant sets it, on top of the phone's own volume. */
    @Volatile var volume = 1f
    @Volatile var muted = false
    private val gain get() = if (muted) 0f else volume

    /** How loud she is right now, 0 to 1, for the screen. */
    val level: Float get() = levels()
    @Volatile private var levels: () -> Float = { 0f }

    override suspend fun say(text: String): Boolean {
        val voice = voice() ?: return false
        val parts = SpeechText.sentences(SpeechText.clean(text))
        if (parts.isEmpty()) return true
        val sound = Sound(Voice.RATE)
        try {
            // One sentence ahead, so that nothing is made for a reply that you cut off.
            var next: Flow<ShortArray>? = voice.say(parts[0], urgent = true)
            for (i in parts.indices) {
                val now = next!!
                next = parts.getOrNull(i + 1)?.let { voice.say(it, urgent = true) }
                now.collect { sound.write(it) }
                sound.write(ShortArray(Voice.RATE / 6))
            }
            sound.finish()
            return true
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            log("My own voice failed: $e")
            return sound.written > 0
        } finally {
            sound.close()
        }
    }

    override suspend fun cue(cue: Cue) {
        val sound = Sound(Voice.RATE)
        try {
            sound.write(Cues.of(cue))
            sound.finish()
        } finally {
            sound.close()
        }
    }

    /** Raw sound to the speaker, waiting while there is more than it can take. */
    private inner class Sound(private val rate: Int) {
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
            echo.pause()
            levels = { runCatching { loudness.getOrNull(track.playbackHeadPosition / BLOCK) }.getOrNull() ?: 0f }
        }

        suspend fun write(sound: ShortArray) = withContext(Dispatchers.IO) {
            echo.plays(sound, rate)
            for (from in sound.indices step BLOCK) loudness += loudness(sound, from, minOf(from + BLOCK, sound.size))
            var at = 0
            while (at < sound.size && isActive) {
                track.setVolume(gain)
                val n = track.write(sound, at, minOf(BLOCK, sound.size - at))
                if (n < 0) throw IOException("the speaker gave error $n")
                at += n
                written += n
            }
        }

        /** Waits until all of it was heard. */
        suspend fun finish() {
            track.stop()   // plays what is left
            echo.pause()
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

    @OptIn(UnstableApi::class)
    override suspend fun play(url: String) = withContext(Dispatchers.Main) {
        var heard = 0f
        val meter = TeeAudioProcessor(object : TeeAudioProcessor.AudioBufferSink {
            private var rate = 0
            private var channels = 1
            override fun flush(sampleRateHz: Int, channelCount: Int, encoding: Int) {
                rate = sampleRateHz
                channels = channelCount
            }
            override fun handleBuffer(buffer: ByteBuffer) {
                val samples = buffer.order(ByteOrder.nativeOrder()).asShortBuffer()
                if (!samples.hasRemaining()) return
                val sound = ShortArray(samples.remaining()).also { samples.get(it) }
                heard = loudness(sound, 0, sound.size)
                echo.plays(if (channels == 1) sound else ShortArray(sound.size / channels) { sound[it * channels] }, rate)
            }
        })
        val renderers = object : DefaultRenderersFactory(context) {
            override fun buildAudioSink(context: Context, enableFloatOutput: Boolean, enableAudioTrackPlaybackParams: Boolean) =
                DefaultAudioSink.Builder(context).setAudioProcessors(arrayOf(meter)).build()
        }
        // One more try, not the usual three: her own voice is waiting to take over.
        val sources = DefaultMediaSourceFactory(context).setLoadErrorHandlingPolicy(DefaultLoadErrorHandlingPolicy(1))
        val player = ExoPlayer.Builder(context, renderers).setMediaSourceFactory(sources).build()
        val done = CompletableDeferred<Unit>()
        player.setAudioAttributes(androidx.media3.common.AudioAttributes.Builder().setUsage(C.USAGE_ASSISTANT)
            .setContentType(C.AUDIO_CONTENT_TYPE_SPEECH).build(), false)
        player.addListener(object : Player.Listener {
            override fun onPlaybackStateChanged(state: Int) {
                if (state == Player.STATE_ENDED) done.complete(Unit)
            }
            override fun onPlayerError(error: PlaybackException) {
                done.completeExceptionally(IOException("${error.errorCodeName}: ${error.cause?.message}"))
            }
        })
        levels = { if (player.isPlaying) heard else 0f }
        echo.pause()
        try {
            player.setMediaItem(MediaItem.fromUri(url))
            player.playWhenReady = true
            player.prepare()
            val start = System.nanoTime()
            var began = false
            var silent = 0
            while (withTimeoutOrNull(TICK_MS) { done.await() } == null) {
                player.volume = gain
                if (player.isPlaying) {
                    if (!began) log("Sound from Home Assistant after %.1f s".format((System.nanoTime() - start) / 1e9))
                    began = true
                    silent = 0
                } else if (++silent > (if (began) STALL_MS else START_MS) / TICK_MS) throw IOException("nothing came for ${silent * TICK_MS / 1000} s")
            }
        } finally {
            levels = { 0f }
            player.release()
            echo.pause()
        }
    }

    companion object {
        private const val BLOCK = 1024
        private const val TICK_MS = 200L
        private const val START_MS = 20_000L
        private const val STALL_MS = 10_000L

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
        Cue.DONE -> tones(740 to 60, 1110 to 80, loud = 0.12)
        Cue.QUESTION -> tones(0 to 120, 660 to 90, 880 to 90)
        Cue.PROBLEM -> tones(392 to 130, 0 to 40, 294 to 220)
        Cue.ALARM -> tones(880 to 110, 0 to 60, 880 to 110, 0 to 60, 1175 to 220, loud = 0.4)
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
