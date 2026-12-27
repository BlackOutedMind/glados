package glados.phone.ears

import android.content.res.AssetManager
import glados.phone.Native
import org.json.JSONObject
import org.tensorflow.lite.Interpreter
import java.io.FileInputStream
import java.nio.ByteBuffer
import java.nio.ByteOrder
import java.nio.channels.FileChannel

/** Listens for short phrases with microWakeWord models, as Ava and ESPHome do. */
class WakeWords(private val words: List<Word>) : AutoCloseable {
    /** A model and its settings, from the .json beside it. */
    class Word(val name: String, private val cutoff: Float, private val window: Int, model: ByteBuffer) : AutoCloseable {
        private val interpreter = Interpreter(model).apply { allocateTensors() }
        private val input = interpreter.getInputTensor(0)
        private val scale = input.quantizationParams()
        private val outScale = interpreter.getOutputTensor(0).quantizationParams()
        private val buffer = ByteBuffer.allocateDirect(input.numBytes()).order(ByteOrder.nativeOrder())
        private val out = ByteBuffer.allocateDirect(1)
        private val recent = ArrayDeque<Float>()
        private var heard = false   // and the model hasn't let go of it yet, which can take longer than a second

        /** How sure the model is right now, 0 to 1. */
        var score = 0f
            private set

        /** True once, when the phrase was just said. */
        fun hear(features: FloatArray, sensitivity: Float?): Boolean {
            for (value in features) buffer.put(Math.round(value / scale.scale + scale.zeroPoint).coerceIn(-128, 127).toByte())
            if (buffer.hasRemaining()) return false
            buffer.rewind()
            out.rewind()
            interpreter.run(buffer, out)
            buffer.rewind()
            recent += ((out.get(0).toInt() and 0xff) - outScale.zeroPoint) * outScale.scale
            if (recent.size > window) recent.removeFirst()
            if (recent.size < window) return false
            val average = recent.average().toFloat()
            score = average
            if (average < cutoff / 2) heard = false
            if (heard || average <= (sensitivity ?: cutoff)) return false
            heard = true
            return true
        }

        override fun close() = interpreter.close()
    }

    private val features = Native.newFeatures()
    private val values = FloatArray(40)
    private val left = ShortArray(STEP)
    private var held = 0

    /** The names of the phrases heard in this piece of sound. [cutoff] replaces the one of the first word. */
    fun hear(sound: ShortArray, count: Int, cutoff: Float?): List<String> {
        val heard = mutableListOf<String>()
        listen(sound, count) { features ->
            for ((i, word) in words.withIndex()) if (word.hear(features, cutoff.takeIf { i == 0 })) heard += word.name
        }
        return heard
    }

    /** The names of the phrases that this sound resembles at all. */
    fun resembled(sound: ShortArray, count: Int, score: Float): Set<String> {
        val found = mutableSetOf<String>()
        listen(sound, count) { features ->
            for (word in words) {
                word.hear(features, null)
                if (word.score > score) found += word.name
            }
        }
        return found
    }

    private inline fun listen(sound: ShortArray, count: Int, act: (FloatArray) -> Unit) {
        var at = 0
        while (at < count) {
            val n = minOf(STEP - held, count - at)
            System.arraycopy(sound, at, left, held, n)
            held += n
            at += n
            if (held < STEP) break
            held = 0
            if (Native.features(features, left, 0, values)) act(values)
        }
    }

    override fun close() {
        Native.freeFeatures(features)
        words.forEach { it.close() }
    }

    companion object {
        private const val STEP = 160       // 10 ms

        fun load(assets: AssetManager, json: String): Word {
            val about = JSONObject(assets.open(json).bufferedReader().readText())
            val file = json.substringBeforeLast('/', "").let { if (it.isEmpty()) "" else "$it/" } + about.getString("model")
            val model = assets.openFd(file).use { fd ->
                FileInputStream(fd.fileDescriptor).channel.map(FileChannel.MapMode.READ_ONLY, fd.startOffset, fd.declaredLength)
            }
            val micro = about.getJSONObject("micro")
            return Word(about.getString("wake_word"), micro.getDouble("probability_cutoff").toFloat(), micro.getInt("sliding_window_size"), model)
        }
    }
}
