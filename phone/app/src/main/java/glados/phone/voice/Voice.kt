package glados.phone.voice

import ai.onnxruntime.OnnxTensor
import ai.onnxruntime.OrtEnvironment
import ai.onnxruntime.OrtEnvironment.ThreadingOptions
import ai.onnxruntime.OrtLoggingLevel
import ai.onnxruntime.OrtSession
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.flow
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.CompletableDeferred
import java.io.File
import java.nio.FloatBuffer
import java.nio.LongBuffer
import java.util.concurrent.PriorityBlockingQueue
import java.util.concurrent.ThreadPoolExecutor
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicLong
import kotlin.math.abs
import kotlin.math.max
import kotlin.math.min
import kotlin.math.tanh

/**
 * Her voice. Makes speech piece by piece, so that the start of a sentence can be heard while the rest is made.
 *
 * A sentence is only made once: Home Assistant asks for the same reply that the phone is already speaking.
 */
class Voice(private val folder: File, threads: Int, private val log: (String) -> Unit) : AutoCloseable {
    /** One sentence, growing while it is made. */
    private inner class Sentence(val text: String, val style: String) {
        val lock = Mutex()
        val pieces = ArrayList<ShortArray>()
        var done = false
        var problem: Exception? = null
        var more = CompletableDeferred<Unit>()

        suspend fun add(piece: ShortArray?, error: Exception? = null) = lock.withLock {
            if (piece != null) pieces += piece else done = true
            problem = error
            more.complete(Unit)
            more = CompletableDeferred()
        }

        fun play(): Flow<ShortArray> = flow {
            var next = 0
            while (true) {
                val (piece, wait) = lock.withLock {
                    problem?.let { throw it }
                    if (next < pieces.size) pieces[next++] to null else if (done) return@flow else null to more
                }
                if (piece != null) emit(piece) else wait!!.await()
            }
        }
    }

    private val env: OrtEnvironment
    private val frontend = Frontend { File(folder, it).inputStream() }
    private val language: OrtSession
    private val melody: OrtSession
    private val sound: OrtSession
    // What this phone says itself goes first.
    private val worker = ThreadPoolExecutor(1, 1, 0, TimeUnit.SECONDS, PriorityBlockingQueue()) { Thread(it, "voice").apply { priority = Thread.MAX_PRIORITY } }
    private val order = AtomicLong()
    private val recent = object : LinkedHashMap<Pair<String, String>, Sentence>(16, 0.75f, true) {
        override fun removeEldestEntry(eldest: Map.Entry<Pair<String, String>, Sentence>) = size > REMEMBERED
    }
    val styles get() = frontend.styles.keys

    init {
        // One set of threads for all three models, as they never work at the same time.
        val options = ThreadingOptions().apply {
            setGlobalIntraOpNumThreads(threads)
            setGlobalInterOpNumThreads(1)
        }
        env = OrtEnvironment.getEnvironment(OrtLoggingLevel.ORT_LOGGING_LEVEL_ERROR, "glados", options).apply { setTelemetry(false) }
        fun load(name: String) = OrtSession.SessionOptions().use {
            it.disablePerSessionThreads()
            env.createSession(File(folder, name).path, it)
        }
        language = load("language.onnx")
        melody = load("melody.onnx")
        sound = load("sound.onnx")
    }

    /** Sound for one sentence from [SpeechText.sentences]. Starts at once, whether or not anyone collects it. */
    fun say(text: String, style: String? = null, urgent: Boolean = false): Flow<ShortArray> {
        val known = style?.takeIf { it in styles } ?: "Neutral"
        val sentence = synchronized(recent) {
            recent[text to known]?.takeIf { it.problem == null } ?: Sentence(text, known).also {
                recent[text to known] = it
                worker.execute(Job(it, order.getAndIncrement() - if (urgent) URGENT else 0))
            }
        }
        return sentence.play()
    }

    private inner class Job(val sentence: Sentence, val turn: Long) : Runnable, Comparable<Job> {
        override fun run() = make(sentence)
        override fun compareTo(other: Job) = turn.compareTo(other.turn)
    }

    private fun make(sentence: Sentence) = runBlocking {
        try {
            val start = System.nanoTime()
            var first = 0L
            var samples = 0
            val frames = frames(sentence)
            val count = frames.size / WIDTH
            var from = 0
            var size = FIRST_FRAMES
            while (from < count) {
                var to = min(count, from + size)
                if (count - to < FIRST_FRAMES / 2) to = count   // no tiny piece at the end
                val piece = piece(frames, count, from, to)
                sentence.add(piece)
                if (from == 0) first = System.nanoTime() - start
                samples += piece.size
                from = to
                size = min(size * 3 / 2, MOST_FRAMES)
            }
            sentence.add(null)
            log("Voice: %.1f s of speech in %.1f s, the first of it after %.2f s".format(
                samples / RATE.toFloat(), (System.nanoTime() - start) / 1e9, first / 1e9))
        } catch (e: Exception) {
            log("Voice failed on \"${sentence.text}\": $e")
            sentence.add(null, e)
        }
    }

    /** The whole sentence as frames of [WIDTH] numbers, one row for each number. */
    private fun frames(sentence: Sentence): FloatArray {
        val reading = frontend.read(sentence.text)
        val meaning = longs(reading.pieces).use { ids ->
            longs(LongArray(reading.pieces.size) { 1 }).use { mask ->
                language.run(mapOf("input_ids" to ids, "attention_mask" to mask)).use { (it[0] as OnnxTensor).floats() }
            }
        }
        val n = reading.sounds.size
        val each = meaning.size / reading.pieces.size
        val spread = FloatArray(each * n)
        for (s in 0 until n) {
            val at = reading.pieceOfSound[s] * each
            for (row in 0 until each) spread[row * n + s] = meaning[at + row]
        }
        val style = frontend.styles.getValue(sentence.style)
        val inputs = mapOf(
            "sounds" to longs(reading.sounds), "tones" to longs(reading.tones), "meaning" to floats(spread, 1, each, n),
            "style" to floats(style, 1, style.size), "length" to floats(floatArrayOf(1f), 1),
        )
        try {
            return melody.run(inputs).use { (it[0] as OnnxTensor).floats() }
        } finally {
            inputs.values.forEach { it.close() }
        }
    }

    /** Sound for some of the frames. With [AROUND] more on each side it is the same as in one go. */
    private fun piece(frames: FloatArray, count: Int, from: Int, to: Int): ShortArray {
        val left = max(0, from - AROUND)
        val right = min(count, to + AROUND)
        val n = right - left
        val cut = FloatArray(WIDTH * n)
        for (row in 0 until WIDTH) System.arraycopy(frames, row * count + left, cut, row * n, n)
        val audio = floats(cut, 1, WIDTH, n).use { input -> sound.run(mapOf("frames" to input)).use { (it[0] as OnnxTensor).floats() } }
        val skip = (from - left) * SAMPLES
        return ShortArray((to - from) * SAMPLES) { (loud(audio[skip + it]) * 32767).toInt().toShort() }
    }

    private fun longs(values: LongArray, vararg shape: Long = longArrayOf(1, values.size.toLong())) =
        OnnxTensor.createTensor(env, LongBuffer.wrap(values), shape)

    private fun floats(values: FloatArray, vararg shape: Int) =
        OnnxTensor.createTensor(env, FloatBuffer.wrap(values), shape.map { it.toLong() }.toLongArray())

    private fun OnnxTensor.floats() = floatBuffer.let { buffer -> FloatArray(buffer.remaining()).also { buffer.get(it) } }

    override fun close() {
        worker.shutdown()
        worker.awaitTermination(10, TimeUnit.SECONDS)
        listOf(language, melody, sound).forEach { it.close() }
    }

    companion object {
        const val RATE = 44100
        val FILES = listOf("language.onnx", "melody.onnx", "sound.onnx", "pieces.txt", "known.txt", "other.txt", "sounds.txt",
            "symbols.txt", "numbers.bin")
        private const val WIDTH = 192       // numbers in a frame
        private const val SAMPLES = 512     // of sound in a frame
        private const val AROUND = 12
        private const val FIRST_FRAMES = 30 // a third of a second
        private const val MOST_FRAMES = 120
        private const val REMEMBERED = 40
        private const val URGENT = 1L shl 40

        /**
         * As loud as in voice/, which scales each sentence to its peak. The peak isn't known yet here,
         * so the few that would be too loud are rounded off.
         */
        internal fun loud(x: Float): Float {
            val y = abs(x) * 3
            val soft = if (y < 0.7f) y else 0.7f + 0.3f * tanh((y - 0.7f) / 0.3f)
            return if (x < 0) -soft else soft
        }
    }
}
