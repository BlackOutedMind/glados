package glados.phone.ears

import android.annotation.SuppressLint
import android.media.AudioFormat
import android.media.AudioManager
import android.media.AudioRecord
import android.media.AudioRecordingConfiguration
import android.media.MediaRecorder
import android.os.Build
import kotlin.concurrent.thread
import kotlin.math.sqrt

/** The microphone, always on unless muted, and the wake word. The callbacks come from its own thread. */
class Ears(
    private val load: () -> WakeWords,
    private val cutoff: () -> Float?,
    private val onSound: (ShortArray) -> Unit,
    private val onLevel: (Float) -> Unit,
    private val onWord: (String) -> Unit,
    private val onProblem: (String?) -> Unit,
    private val log: (String) -> Unit,
) : AutoCloseable {
    @Volatile var muted = false
    @Volatile private var closed = false

    fun start() = thread(name = "ears", priority = Thread.MAX_PRIORITY) {
        load().use { words ->
            while (!closed) {
                if (muted) {
                    Thread.sleep(200)
                    continue
                }
                try {
                    listen(words)
                } catch (e: IllegalStateException) {
                    onProblem("The microphone doesn't work: ${e.message}")
                    log("Microphone: ${e.message}")
                    Thread.sleep(3_000)
                }
            }
        }
    }

    @SuppressLint("MissingPermission")   // the service only starts with it
    private fun listen(words: WakeWords) {
        val least = AudioRecord.getMinBufferSize(RATE, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT)
        val record = AudioRecord(MediaRecorder.AudioSource.VOICE_RECOGNITION, RATE, AudioFormat.CHANNEL_IN_MONO,
            AudioFormat.ENCODING_PCM_16BIT, maxOf(4 * least, RATE))   // half a second, for when the voice takes all cores
        // Android feeds silence to an app that lost the microphone, and says so only here.
        val watch = object : AudioManager.AudioRecordingCallback() {
            override fun onRecordingConfigChanged(all: List<AudioRecordingConfiguration>) {
                if (Build.VERSION.SDK_INT < Build.VERSION_CODES.Q) return
                val mine = all.find { it.clientAudioSessionId == record.audioSessionId } ?: return
                onProblem(if (mine.isClientSilenced) "Another app has the microphone" else null)
                if (mine.isClientSilenced) log("Android gave the microphone to another app")
            }
        }
        try {
            check(record.state == AudioRecord.STATE_INITIALIZED) { "Android refused it" }
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) record.registerAudioRecordingCallback({ it.run() }, watch)
            record.startRecording()
            check(record.recordingState == AudioRecord.RECORDSTATE_RECORDING) { "it didn't start" }
            onProblem(null)
            log("Listening")
            val sound = ShortArray(CHUNK)
            while (!closed && !muted) {
                val n = record.read(sound, 0, CHUNK)
                check(n >= 0) { "error $n" }
                if (n == 0) continue
                // The word first: what follows it belongs to the request.
                words.hear(sound, n, cutoff()).forEach(onWord)
                onSound(sound.copyOf(n))
                onLevel(level(sound, n))
            }
        } finally {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) record.unregisterAudioRecordingCallback(watch)
            record.release()
        }
    }

    override fun close() {
        closed = true
    }

    companion object {
        const val RATE = 16000
        private const val CHUNK = RATE / 1000 * 32

        /** 0 for silence to about 1 for loud speech. */
        fun level(sound: ShortArray, n: Int): Float {
            var sum = 0.0
            for (i in 0 until n) sum += sound[i].toDouble() * sound[i]
            return (sqrt(sum / n) / 6000).toFloat().coerceAtMost(1f)
        }
    }
}
