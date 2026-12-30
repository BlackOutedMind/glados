package glados.phone.home

import com.google.protobuf.MessageLite
import glados.phone.proto.*
import java.io.DataInputStream
import java.io.IOException
import java.net.InetSocketAddress
import java.net.ServerSocket
import java.net.Socket
import java.util.concurrent.CopyOnWriteArrayList
import java.util.concurrent.LinkedBlockingQueue
import kotlin.concurrent.thread

/** What Home Assistant can see and set besides the voice assistant. */
interface Entities {
    val device: DeviceInfoResponse
    fun list(): List<MessageLite>
    fun states(): List<MessageLite>
}

/**
 * Lets Home Assistant connect, as if the phone were an ESPHome device.
 *
 * Every client gets its own connection, so one left over from a lost Wi-Fi can't lock out the next.
 * The last one to ask for the voice assistant has it.
 */
class EspHomeServer(
    private val port: Int,
    private val entities: Entities,
    private val onAssistant: (Boolean) -> Unit,
    private val onMessage: (MessageLite) -> Unit,
    private val onProblem: (String?) -> Unit,
    private val log: (String) -> Unit,
) : AutoCloseable {
    @Volatile private var closed = false
    @Volatile private var server: ServerSocket? = null
    @Volatile private var assistant: Client? = null
    private val clients = CopyOnWriteArrayList<Client>()

    fun start() = thread(name = "home") {
        while (!closed) try {
            ServerSocket().use {
                it.reuseAddress = true
                it.bind(InetSocketAddress(port))
                server = it
                onProblem(null)
                while (!closed) Client(it.accept()).start()
            }
        } catch (e: IOException) {
            if (closed) break
            onProblem("Port $port is taken. Is Ava still running?")
            log("Port $port: ${e.message}")
            Thread.sleep(RETRY_MS)
        }
    }

    /** To whoever has the voice assistant. */
    fun send(message: MessageLite) {
        assistant?.queue?.add(message)
    }

    fun sendStates() {
        val states = entities.states()
        for (client in clients) if (client.wantsStates) client.queue.addAll(states)
    }

    override fun close() {
        closed = true
        server?.close()
        clients.forEach { it.close() }
    }

    private inner class Client(private val socket: Socket) {
        val queue = LinkedBlockingQueue<MessageLite>()
        @Volatile var wantsStates = false

        fun start() {
            clients += this
            thread(name = "home out") {
                try {
                    val out = socket.getOutputStream()
                    while (!socket.isClosed) {
                        val message = queue.take()
                        Wire.write(out, message)
                        if (message is DisconnectResponse) close()
                    }
                } catch (_: IOException) {
                    close()
                } catch (_: InterruptedException) {
                }
            }.also { writer ->
                thread(name = "home in") {
                    try {
                        // Fails if the other side has already hung up
                        socket.tcpNoDelay = true
                        socket.soTimeout = SILENCE_MS
                        val input = DataInputStream(socket.getInputStream().buffered())
                        while (true) handle(Wire.read(input))
                    } catch (e: IOException) {
                        if (!closed && !socket.isClosed) log("Lost ${socket.inetAddress.hostAddress}: ${e.message ?: "it hung up"}")
                    } finally {
                        close()
                        writer.interrupt()
                    }
                }
            }
        }

        private fun handle(message: MessageLite) {
            when (message) {
                is HelloRequest -> queue += HelloResponse.newBuilder().setApiVersionMajor(1).setApiVersionMinor(10)
                    .setServerInfo("GLaDOS").setName(entities.device.name).build()
                is AuthenticationRequest -> queue += AuthenticationResponse.getDefaultInstance()
                is PingRequest -> queue += PingResponse.getDefaultInstance()
                is DisconnectRequest -> queue += DisconnectResponse.getDefaultInstance()
                is DisconnectResponse -> close()
                is DeviceInfoRequest -> queue += entities.device
                is ListEntitiesRequest -> queue.addAll(entities.list() + ListEntitiesDoneResponse.getDefaultInstance())
                is SubscribeStatesRequest -> {
                    wantsStates = true
                    queue.addAll(entities.states())
                }
                is SubscribeVoiceAssistantRequest -> if (message.subscribe) {
                    assistant = this
                    log("Home Assistant connected from ${socket.inetAddress.hostAddress}")
                    onAssistant(true)
                } else release()
                is PingResponse -> {}
                else -> onMessage(message)
            }
        }

        private fun release() {
            if (assistant !== this) return
            assistant = null
            onAssistant(false)
        }

        fun close() {
            if (!clients.remove(this)) return
            socket.close()
            release()
        }
    }

    private companion object {
        const val RETRY_MS = 5_000L
        const val SILENCE_MS = 90_000   // Home Assistant asks for a sign of life every 20 seconds
    }
}
