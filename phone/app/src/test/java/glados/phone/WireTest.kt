package glados.phone

import com.google.protobuf.MessageLite
import glados.phone.home.Entities
import glados.phone.home.EspHomeServer
import glados.phone.proto.*
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Test
import java.io.DataInputStream
import java.net.ServerSocket
import java.net.Socket
import java.util.concurrent.LinkedBlockingQueue
import java.util.concurrent.TimeUnit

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
}
