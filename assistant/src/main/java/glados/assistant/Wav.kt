package glados.assistant

import java.nio.ByteBuffer
import java.nio.ByteOrder

/** Sound as a WAV file: one channel, 16 bits, 16,000 samples a second. */
object Wav {
    const val RATE = 16_000

    fun of(sound: ShortArray): ByteArray {
        val size = sound.size * 2
        val file = ByteBuffer.allocate(44 + size).order(ByteOrder.LITTLE_ENDIAN)
        file.put("RIFF".toByteArray()).putInt(36 + size).put("WAVEfmt ".toByteArray()).putInt(16).putShort(1).putShort(1)
            .putInt(RATE).putInt(RATE * 2).putShort(2).putShort(16).put("data".toByteArray()).putInt(size)
        file.asShortBuffer().put(sound)
        return file.array()
    }
}
