package glados.phone

import com.google.protobuf.MessageLite
import glados.phone.home.Entities
import glados.phone.home.EspHomeServer
import glados.phone.proto.*
import glados.phone.voice.VoiceServer
import kotlinx.coroutines.flow.flowOf
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config
import java.io.DataInputStream
import java.net.ServerSocket
import java.net.Socket
import java.net.SocketException
import java.util.concurrent.CopyOnWriteArrayList
import java.util.concurrent.LinkedBlockingQueue
import java.util.concurrent.TimeUnit

@RunWith(RobolectricTestRunner::class)   // for Android's JSON
@Config(sdk = [34])
class WireTest {
    private fun Socket.ask(vararg bytes: Int) = getOutputStream().write(ByteArray(bytes.size) { bytes[it].toByte() })
    private fun Socket.answer(n: Int) = ByteArray(n).also { DataInputStream(getInputStream()).readFully(it) }

    @Test
    fun `a connection that was left behind doesn't keep Home Assistant out`() {
        val port = ServerSocket(0).use { it.localPort }
        val assistants = LinkedBlockingQueue<Boolean>()
        val messages = LinkedBlockingQueue<MessageLite>()
        val entities = object : Entities {
            override val device = DeviceInfoResponse.newBuilder().setName("x").build()
            override fun list() = emptyList<MessageLite>()
            override fun states() = emptyList<MessageLite>()
        }
        EspHomeServer(port, entities, assistants::add, messages::add, {}, ::println).use { server ->
            server.start()
            Thread.sleep(300)
            val old = Socket("localhost", port)
            old.ask(0, 0, 7)
            assertArrayEquals(byteArrayOf(0, 0, 8), old.answer(3))
            old.ask(0, 2, 89, 8, 1)
            assertEquals(true, assistants.poll(2, TimeUnit.SECONDS))

            val new = Socket("localhost", port)
            new.ask(0, 3, 99, 1, 2, 3, 0, 2, 89, 8, 1)   // the first is unknown and skipped
            assertEquals(true, assistants.poll(2, TimeUnit.SECONDS))
            server.send(VoiceAssistantRequest.newBuilder().setStart(true).build())
            assertArrayEquals(byteArrayOf(0, 2, 90, 8, 1), new.answer(5))

            // Losing the old one changes nothing, losing the new one does.
            old.close()
            assertEquals(null, assistants.poll(300, TimeUnit.MILLISECONDS))
            new.close()
            assertEquals(false, assistants.poll(2, TimeUnit.SECONDS))
        }
    }

    /** What the app would have crashed on. Android closes an app when any of its threads fails. */
    private fun crashes(act: () -> Unit): List<Throwable> {
        val found = CopyOnWriteArrayList<Throwable>()
        val before = Thread.getDefaultUncaughtExceptionHandler()
        Thread.setDefaultUncaughtExceptionHandler { _, e -> found += e }
        try {
            act()
        } finally {
            Thread.setDefaultUncaughtExceptionHandler(before)
        }
        return found
    }

    private fun Socket.waitForEnd() {
        soTimeout = 2_000
        try {
            while (getInputStream().read() >= 0) Unit
        } catch (_: SocketException) {   // also an end
        }
    }

    /** Hangs up at once and rudely, as port scanners do. */
    private fun knock(port: Int) = repeat(50) { Socket("localhost", port).apply { setSoLinger(true, 0) }.close() }

    @Test
    fun `a stray program on Home Assistant's port does no harm`() {
        val port = ServerSocket(0).use { it.localPort }
        val entities = object : Entities {
            override val device = DeviceInfoResponse.getDefaultInstance()
            override fun list() = emptyList<MessageLite>()
            override fun states() = emptyList<MessageLite>()
        }
        val problems = LinkedBlockingQueue<String>()
        EspHomeServer(port, entities, {}, {}, { if (it != null) problems += it }, ::println).use { server ->
            server.start()
            Thread.sleep(300)
            assertEquals(emptyList<Throwable>(), crashes {
                Socket("localhost", port).use { it.ask(0, 0xff, 0xff, 0xff, 0xff, 0x0f, 7); it.waitForEnd() }   // a size of -1
                Socket("localhost", port).use { it.getOutputStream().write("GET / HTTP/1.1\r\n\r\n".toByteArray()); it.waitForEnd() }
                knock(port)
                Thread.sleep(300)
            })
            assertEquals(emptyList<String>(), problems.toList())
            Socket("localhost", port).use { it.ask(0, 0, 7); assertArrayEquals(byteArrayOf(0, 0, 8), it.answer(3)) }
        }
    }

    @Test
    fun `a stray program on the voice's port does no harm`() {
        val port = ServerSocket(0).use { it.localPort }
        VoiceServer(port, setOf("Neutral"), { _, _ -> flowOf(ShortArray(10)) }, ::println).use { server ->
            server.start()
            Thread.sleep(300)
            assertEquals(emptyList<Throwable>(), crashes {
                for (nonsense in listOf("GET / HTTP/1.1\r\n\r\n", "\n", "{}\n", "{\"type\": \"synthesize\", \"data_length\": 3}\nabc"))
                    Socket("localhost", port).use { it.getOutputStream().write(nonsense.toByteArray()); it.waitForEnd() }
                knock(port)
                Thread.sleep(300)
            })
            Socket("localhost", port).use {
                it.soTimeout = 5_000
                it.getOutputStream().write("{\"type\": \"synthesize\", \"data\": {\"text\": \"Hello.\"}}\n".toByteArray())
                assertTrue(it.getInputStream().bufferedReader().readLine().contains("audio-start"))
            }
        }
    }
}
