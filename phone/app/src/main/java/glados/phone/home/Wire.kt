package glados.phone.home

import com.google.protobuf.MessageLite
import com.google.protobuf.Parser
import glados.phone.proto.*
import java.io.DataInputStream
import java.io.IOException
import java.io.OutputStream

/** ESPHome's plain framing: a zero, the size, the type, then the message. */
object Wire {
    private val TYPES: Map<Class<out MessageLite>, Int> = mapOf(
        HelloResponse::class.java to 2, AuthenticationResponse::class.java to 4, DisconnectRequest::class.java to 5,
        DisconnectResponse::class.java to 6, PingRequest::class.java to 7, PingResponse::class.java to 8,
        DeviceInfoResponse::class.java to 10, ListEntitiesSwitchResponse::class.java to 17,
        ListEntitiesDoneResponse::class.java to 19, SwitchStateResponse::class.java to 26,
        ListEntitiesMediaPlayerResponse::class.java to 63, MediaPlayerStateResponse::class.java to 64,
        VoiceAssistantRequest::class.java to 90, VoiceAssistantAudio::class.java to 106,
        VoiceAssistantAnnounceFinished::class.java to 120, VoiceAssistantConfigurationResponse::class.java to 122,
    )
    private val PARSERS: Map<Int, Parser<out MessageLite>> = mapOf(
        1 to HelloRequest.parser(), 3 to AuthenticationRequest.parser(), 5 to DisconnectRequest.parser(),
        6 to DisconnectResponse.parser(), 7 to PingRequest.parser(), 8 to PingResponse.parser(), 9 to DeviceInfoRequest.parser(),
        11 to ListEntitiesRequest.parser(), 20 to SubscribeStatesRequest.parser(), 33 to SwitchCommandRequest.parser(),
        65 to MediaPlayerCommandRequest.parser(), 89 to SubscribeVoiceAssistantRequest.parser(),
        91 to VoiceAssistantResponse.parser(), 92 to VoiceAssistantEventResponse.parser(),
        115 to VoiceAssistantTimerEventResponse.parser(), 119 to VoiceAssistantAnnounceRequest.parser(),
        121 to VoiceAssistantConfigurationRequest.parser(), 123 to VoiceAssistantSetConfiguration.parser(),
    )

    fun write(out: OutputStream, message: MessageLite) {
        val body = message.toByteArray()
        val head = ArrayList<Byte>(8)
        for (start in intArrayOf(0, body.size, TYPES.getValue(message.javaClass))) {
            var n = start
            while (n > 0x7f) {
                head += (n and 0x7f or 0x80).toByte()
                n = n ushr 7
            }
            head += n.toByte()
        }
        out.write(head.toByteArray() + body)
        out.flush()
    }

    /** The next message this app knows. Others are skipped. */
    fun read(input: DataInputStream): MessageLite {
        while (true) {
            val start = input.readUnsignedByte()
            if (start != 0) throw IOException("Home Assistant wants an encrypted connection. Remove the encryption key there")
            val size = number(input)
            val type = number(input)
            if (size !in 0..MAX_SIZE)   // a long number can come out negative
                throw IOException("a message of $size bytes")
            val body = ByteArray(size).also(input::readFully)
            return (PARSERS[type] ?: continue).parseFrom(body)
        }
    }

    private fun number(input: DataInputStream): Int {
        var n = 0
        for (shift in 0..28 step 7) {
            val byte = input.readUnsignedByte()
            n = n or (byte and 0x7f shl shift)
            if (byte < 0x80) return n
        }
        throw IOException("a number that is too long")
    }

    private const val MAX_SIZE = 1 shl 20
}
