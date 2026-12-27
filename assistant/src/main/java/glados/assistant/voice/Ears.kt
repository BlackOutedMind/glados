package glados.assistant.voice

import ai.onnxruntime.OnnxTensor
import ai.onnxruntime.OrtSession
import android.annotation.SuppressLint
import android.media.AudioFormat
import android.media.AudioRecord
import android.media.MediaRecorder
import glados.assistant.Wav
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.isActive
import kotlinx.coroutines.withContext
import java.io.IOException
import java.nio.FloatBuffer
import java.nio.LongBuffer
import kotlin.math.sqrt

/** Finds speech in sound, with Silero VAD. */
class SpeechFinder(model: ByteArray) : AutoCloseable {
    private val env = Onnx.env
    private val session: OrtSession = OrtSession.SessionOptions().use { it.setIntraOpNumThreads(1); env.createSession(model, it) }
    private var state = FloatArray(2 * 128)
    private val input = FloatArray(BEFORE + CHUNK)

    /** How likely it is that somebody talks in these [CHUNK] samples, 0 to 1. */
    fun speech(sound: ShortArray): Float {
        // The model wants the end of the chunk before, too.
        input.copyInto(input, 0, CHUNK, CHUNK + BEFORE)
        for (i in 0 until CHUNK) input[BEFORE + i] = sound[i] / 32768f
        OnnxTensor.createTensor(env, FloatBuffer.wrap(input), longArrayOf(1, input.size.toLong())).use { sound ->
            OnnxTensor.createTensor(env, FloatBuffer.wrap(state), longArrayOf(2, 1, 128)).use { before ->
                OnnxTensor.createTensor(env, LongBuffer.wrap(longArrayOf(Wav.RATE.toLong())), longArrayOf()).use { rate ->
                    session.run(mapOf("input" to sound, "state" to before, "sr" to rate)).use { result ->
                        (result[1] as OnnxTensor).floatBuffer.get(state)
                        return (result[0] as OnnxTensor).floatBuffer.get()
                    }
                }
            }
        }
    }

    fun forget() {
        state.fill(0f)
        input.fill(0f)
    }

    override fun close() = session.close()

    companion object {
        const val CHUNK = 512
        private const val BEFORE = 64
    }
}

/** Collects one request: from a moment before somebody talks until they have stopped. */
class Request(private val finder: SpeechFinder) {
    private val chunks = ArrayList<ShortArray>()
    private var spoken = 0
    private var silent = 0
    private var waited = 0
    private var began = false

    /** Whether it is complete. */
    fun add(chunk: ShortArray): Boolean {
        val speech = finder.speech(chunk)
        chunks += chunk
        if (speech > if (began) 0.35f else 0.5f) { spoken++; silent = 0 } else { silent++; if (!began) spoken = 0 }
        if (!began && spoken >= 3) began = true
        if (!began && silent == 0) return false
        if (!began) {
            waited++
            while (chunks.size > LEAD) chunks.removeAt(0)
            return waited > PATIENCE
        }
        return silent > PAUSE || chunks.size > MOST
    }

    /** Empty if nobody said anything. */
    fun sound(): ShortArray {
        if (!began) return ShortArray(0)
        val out = ShortArray(chunks.size * SpeechFinder.CHUNK)
        chunks.forEachIndexed { i, chunk -> chunk.copyInto(out, i * SpeechFinder.CHUNK) }
        return out
    }

    private companion object {
        // In chunks of 32 ms
        const val LEAD = 12
        const val PAUSE = 28       // 0.9 s of silence ends it
        const val PATIENCE = 200   // 6.4 s until she gives up
        const val MOST = 890       // 28.5 s, as the model takes 30
    }
}

/** The microphone. Only on while she listens. */
object Ears {
    /** Waits for a request. Empty if there was none. [enough] ends it early. */
    @SuppressLint("MissingPermission")   // asked for before
    suspend fun listen(finder: SpeechFinder, onLevel: (Float) -> Unit, enough: () -> Boolean): ShortArray = withContext(Dispatchers.IO) {
        val least = AudioRecord.getMinBufferSize(Wav.RATE, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT)
        val record = AudioRecord(MediaRecorder.AudioSource.VOICE_RECOGNITION, Wav.RATE, AudioFormat.CHANNEL_IN_MONO,
            AudioFormat.ENCODING_PCM_16BIT, maxOf(4 * least, Wav.RATE * 2))
        try {
            if (record.state != AudioRecord.STATE_INITIALIZED) throw IOException("Android refused the microphone")
            record.startRecording()
            if (record.recordingState != AudioRecord.RECORDSTATE_RECORDING) throw IOException("the microphone didn't start")
            finder.forget()
            val request = Request(finder)
            while (currentCoroutineContext().isActive && !enough()) {
                val chunk = ShortArray(SpeechFinder.CHUNK)
                var n = 0
                while (n < chunk.size) {
                    val got = record.read(chunk, n, chunk.size - n)
                    if (got <= 0) throw IOException("the microphone gave error $got")
                    n += got
                }
                onLevel(level(chunk))
                if (request.add(chunk)) break
            }
            request.sound()
        } finally {
            record.release()
            onLevel(0f)
        }
    }

    /** 0 for silence to about 1 for loud speech. */
    private fun level(sound: ShortArray): Float {
        var sum = 0.0
        for (sample in sound) sum += sample.toDouble() * sample
        return (sqrt(sum / sound.size) / 6000).toFloat().coerceAtMost(1f)
    }
}
