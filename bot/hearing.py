"""Receiving voice in a Discord call, which discord.py doesn't do itself.

Every packet is decrypted twice: once for the connection to Discord, once for the
end-to-end encryption (DAVE) that all calls use since March 2026.
"""

import logging
import struct
import time

import audioop
import davey
import nacl.exceptions
import nacl.secret
from discord import VoiceClient, opus
from discord.voice_state import VoiceConnectionState

log = logging.getLogger("glados-bot")

RATE = 16000        # what speech-to-text gets, mono
FRAME_MS = 20
SPEAKING, CLIENT_DISCONNECT = 5, 13   # voice websocket opcodes
OPUS_PAYLOAD = 120
SHORTEST_PAUSE = 0.1   # seconds. Less is only the network


class PacketReader:
    """Turns Discord's voice packets into sound. One per connection key."""

    def __init__(self, secret_key):
        self.box = nacl.secret.Aead(bytes(secret_key))

    def open(self, packet):
        """(ssrc, payload) or None if it isn't speech."""
        if len(packet) < 16 or packet[0] >> 6 != 2 or packet[1] & 0x7F != OPUS_PAYLOAD:
            return None
        ssrc = struct.unpack_from(">I", packet, 8)[0]
        extended = packet[0] & 0x10
        header = 12 + 4 * (packet[0] & 0x0F) + (4 if extended else 0)
        nonce = packet[-4:] + bytes(20)
        data = self.box.decrypt(packet[header:-4], packet[:header], nonce)
        if packet[0] & 0x20:  # padded; the last byte says how much
            data = data[:-data[-1]]
        if extended:
            data = data[4 * struct.unpack_from(">H", packet, header - 2)[0]:]
        return ssrc, data


class HearingClient(VoiceClient):
    """A voice connection that calls on_sound(user_id, pcm) from another thread, 20 ms at a time."""

    supported_modes = ("aead_xchacha20_poly1305_rtpsize",)

    def __init__(self, client, channel):
        self.users = {}       # ssrc: user id
        self.decoders = {}
        self.on_sound = None
        self.reader, self.key = None, None
        self.deaf_since = None    # when decryption started failing without one success
        self.last_failure = 0.0
        super().__init__(client, channel)

    def create_connection_state(self):
        async def hook(_, message):
            data = message.get("d") or {}
            if message["op"] == SPEAKING and "user_id" in data:
                self.users[data["ssrc"]] = int(data["user_id"])
            elif message["op"] == CLIENT_DISCONNECT and "user_id" in data:
                gone = int(data["user_id"])
                for ssrc in [s for s, user in self.users.items() if user == gone]:
                    self.users.pop(ssrc, None)
                    self.decoders.pop(ssrc, None)

        return VoiceConnectionState(self, hook=hook)

    def listen(self, on_sound):
        if self.on_sound is None:
            self._connection.add_socket_listener(self._packet)
        self.on_sound = on_sound

    def stop_listening(self):
        if self.on_sound is not None:
            self._connection.remove_socket_listener(self._packet)
        self.on_sound = None

    @property
    def is_deaf(self):
        """People have been talking for a while and nothing could be decrypted. Reconnecting fixes it."""
        return (self.deaf_since is not None and self.last_failure - self.deaf_since > 8
                and time.monotonic() - self.last_failure < 5)

    def _packet(self, packet):
        on_sound, key = self.on_sound, self.secret_key
        if on_sound is None or not key:
            return
        if key != self.key:
            self.key, self.reader = key, PacketReader(key)
        try:
            opened = self.reader.open(packet)
        except nacl.exceptions.CryptoError:
            return  # sent with the key from before a reconnect
        if not opened:
            return
        ssrc, data = opened
        user = self.users.get(ssrc)
        if user is None or len(data) <= 3:  # Discord's own silence frames
            return
        session = self._connection.dave_session
        if session is not None and self._connection.dave_protocol_version:
            now = time.monotonic()
            try:
                data = session.decrypt(user, davey.MediaType.audio, bytes(data))
                self.deaf_since = None
            except Exception as e:  # davey has no error class of its own
                if self.deaf_since is None or now - self.last_failure > 30:
                    self.deaf_since = now
                    log.debug("Could not decrypt a packet from %s: %s", user, e)
                self.last_failure = now
                return
        decoder = self.decoders.get(ssrc)
        if decoder is None:
            decoder = self.decoders[ssrc] = opus.Decoder()
        try:
            stereo = decoder.decode(bytes(data), fec=False)
        except opus.OpusError:
            return
        mono = audioop.tomono(stereo, 2, 0.5, 0.5)
        pcm, _ = audioop.ratecv(mono, 2, 1, 48000, RATE, None)
        on_sound(user, pcm)


class Utterances:
    """Collects one person's frames into sentences. Discord sends nothing while someone is silent."""

    def __init__(self, silence=0.9, shortest=0.5, longest=20.0, threshold=0):
        self.silence, self.shortest, self.longest, self.threshold = silence, shortest, longest, threshold
        self.talking = {}   # user: [pcm, when they last made a sound, when the last frame came]

    def add(self, user, pcm, now):
        loud = audioop.rms(pcm, 2) >= self.threshold
        entry = self.talking.get(user)
        if entry is None:
            if loud:
                self.talking[user] = [bytearray(pcm), now, now]
            return
        # Without the pauses the words run into each other, and "Hey GLaDOS, turn on" is heard as "Glato, stern on".
        pause = now - entry[2] - FRAME_MS / 1000
        if pause > SHORTEST_PAUSE:
            entry[0] += bytes(2 * int(pause * RATE))
        entry[0] += pcm
        entry[2] = now
        if loud:
            entry[1] = now

    def finished(self, now):
        """[(user, pcm)] for everyone who stopped talking, or talked for as long as we listen."""
        done = []
        for user, (pcm, last, _) in list(self.talking.items()):
            seconds = len(pcm) / 2 / RATE
            if now - last >= self.silence or seconds >= self.longest:
                del self.talking[user]
                if seconds >= self.shortest:
                    done.append((user, bytes(pcm)))
        return done

    def forget(self):
        self.talking.clear()
