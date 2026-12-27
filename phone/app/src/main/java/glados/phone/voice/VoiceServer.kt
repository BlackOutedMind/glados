package glados.phone.voice

import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.runBlocking
import org.json.JSONArray
import org.json.JSONException
import org.json.JSONObject
import java.io.DataInputStream
import java.io.IOException
import java.io.OutputStream
import java.net.InetSocketAddress
import java.net.ServerSocket
import java.net.Socket
import java.nio.ByteBuffer
import java.nio.ByteOrder
import kotlin.concurrent.thread

/** Her voice for the rest of the home, over the Wyoming protocol. The orchestrator asks for it here. */
class VoiceServer(
    private val port: Int,
    private val styles: Set<String>,
    private val say: (sentence: String, style: String?) -> Flow<ShortArray>,
    private val log: (String) -> Unit,
) : AutoCloseable {
    @Volatile private var closed = false
    @Volatile private var server: ServerSocket? = null

    // Listening means ready, so this starts only once the voice is loaded.
    fun start() = thread(name = "voice server") {
        while (!closed) try {
            ServerSocket().use {
                it.reuseAddress = true
                it.bind(InetSocketAddress(port))
                server = it
                while (!closed) it.accept().let { client -> thread(name = "voice client") { serve(client) } }
            }
        } catch (e: IOException) {
            if (closed) break
            log("Port $port is taken. Is the voice in Termux still running? (${e.message})")
            Thread.sleep(5_000)
        }
    }

    // An exception that gets out of here closes the whole app, and anyone on the network can connect.
    private fun serve(client: Socket) = client.use {
        try {
            client.soTimeout = 60_000
            val input = DataInputStream(client.getInputStream().buffered())
            val out = client.getOutputStream().buffered(1 shl 16)
            while (true) {
                val (type, data) = read(input) ?: break
                when (type) {
                    "describe" -> send(out, "info", describe())
                    "synthesize" -> speak(data, out)
                }
            }
        } catch (_: IOException) {   // it hung up
        } catch (e: JSONException) {
            log("${client.inetAddress.hostAddress} doesn't speak Wyoming: ${e.message?.take(80)}")
        }
    }

    private fun speak(request: JSONObject, out: OutputStream) = runBlocking {
        val format = JSONObject().put("rate", Voice.RATE).put("width", 2).put("channels", 1)
        val style = request.optJSONObject("voice")?.optString("name")
        val parts = SpeechText.sentences(SpeechText.clean(request.optString("text"))).map { say(it, style) }
        val gap = ShortArray(Voice.RATE / 6)
        var started = false
        suspend fun play(sound: ShortArray) {
            if (!started) send(out, "audio-start", format)
            started = true
            for (from in sound.indices step CHUNK) {
                val bytes = ByteBuffer.allocate(2 * minOf(CHUNK, sound.size - from)).order(ByteOrder.LITTLE_ENDIAN)
                bytes.asShortBuffer().put(sound, from, bytes.capacity() / 2)
                send(out, "audio-chunk", format, bytes.array())
            }
        }
        try {
            for (part in parts) {
                part.collect(::play)
                play(gap)
            }
        } catch (e: IOException) {
            throw e
        } catch (e: Exception) {
            // Before the first sound, this lets the orchestrator try the next machine.
            send(out, "error", JSONObject().put("text", "$e").put("code", e.javaClass.simpleName))
            return@runBlocking
        }
        if (!started) play(gap)   // nothing to say, such as a lone emoji
        send(out, "audio-stop", JSONObject())
    }

    private fun describe(): JSONObject {
        fun named(name: String, text: String) = JSONObject().put("name", name).put("description", text).put("installed", true)
            .put("version", JSONObject.NULL)
            .put("attribution", JSONObject().put("name", "WarriorMama777").put("url", "https://huggingface.co/WarriorMama777/GLaDOS_TTS"))
        val voices = JSONArray((listOf("glados") + styles).map { named(it, it).put("languages", JSONArray(listOf("en"))) })
        return JSONObject().put("tts", JSONArray().put(named("glados-phone", "GLaDOS, on a phone").put("voices", voices)))
    }

    // Each event is a line of JSON, then the rest of its data as JSON, then sound.

    private fun read(input: DataInputStream): Pair<String, JSONObject>? {
        val line = StringBuilder()
        while (true) {
            val byte = input.read()
            if (byte < 0) return null
            if (byte == '\n'.code) break
            line.append(byte.toChar())
            if (line.length > MAX_LINE) throw IOException("too long")
        }
        val head = JSONObject(String(line.toString().toByteArray(Charsets.ISO_8859_1)))
        val data = head.optJSONObject("data") ?: JSONObject()
        val more = ByteArray(head.optInt("data_length").coerceIn(0, MAX_LINE)).also(input::readFully)
        if (more.isNotEmpty()) JSONObject(String(more)).let { for (key in it.keys()) data.put(key, it.get(key)) }
        input.skipBytes(head.optInt("payload_length"))
        return head.getString("type") to data
    }

    private fun send(out: OutputStream, type: String, data: JSONObject, sound: ByteArray? = null) {
        val body = data.toString().toByteArray()
        val head = JSONObject().put("type", type).put("version", "1.12.0").put("data_length", body.size)
        if (sound != null) head.put("payload_length", sound.size)
        out.write("$head\n".toByteArray())
        out.write(body)
        if (sound != null) out.write(sound)
        out.flush()
    }

    override fun close() {
        closed = true
        server?.close()
    }

    private companion object {
        const val CHUNK = 4096
        const val MAX_LINE = 1 shl 20
    }
}
