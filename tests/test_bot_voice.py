"""Run with: python3 -m unittest discover tests

Needs bot/requirements.txt and libopus installed and is skipped without them.
"""

import io
import math
import struct
import sys
import unittest
import wave
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "bot"))
try:
    import davey
    import nacl.secret
    from discord import opus
    import hearing
    import mixer
    if not opus.is_loaded():
        opus._load_default()
except ImportError:
    raise unittest.SkipTest("bot/requirements.txt is not installed")

KEY = bytes(range(32))
TONE = b"".join(struct.pack("<hh", *[int(9000 * math.sin(i * 0.05))] * 2) for i in range(960))


def packet(payload, ssrc=7, sequence=1, extension=b"", padding=0):
    first = 0x80 | (0x10 if extension else 0) | (0x20 if padding else 0)
    header = struct.pack(">BBHII", first, 0x78, sequence, sequence * 960, ssrc)
    if extension:
        header += struct.pack(">HH", 0xBEDE, len(extension) // 4)
    nonce = struct.pack(">I", sequence)
    body = extension + payload + (bytes(padding - 1) + bytes([padding]) if padding else b"")
    return header + nacl.secret.Aead(KEY).encrypt(body, header, nonce + bytes(20)).ciphertext + nonce


class Packets(unittest.TestCase):
    def test_open(self):
        reader = hearing.PacketReader(KEY)
        self.assertEqual(reader.open(packet(b"opus data")), (7, b"opus data"))
        self.assertEqual(reader.open(packet(b"opus data", extension=b"\x10\xff\0\0" * 2)), (7, b"opus data"))
        self.assertEqual(reader.open(packet(b"opus data", padding=5)), (7, b"opus data"))
        self.assertIsNone(reader.open(b"\x81\xc9" + bytes(40)))   # RTCP
        self.assertIsNone(reader.open(b""))


class FakeConnection:
    dave_session, dave_protocol_version = None, 0


def client():
    c = object.__new__(hearing.HearingClient)
    c._connection = FakeConnection()
    c._connection.secret_key = list(KEY)
    c.users, c.decoders, c.reader, c.key = {7: 42}, {}, None, None
    c.deaf_since, c.last_failure = None, 0.0
    c.heard = []
    c.on_sound = lambda user, pcm: c.heard.append((user, pcm))
    return c


class Hearing(unittest.TestCase):
    def test_sound_comes_out_as_16k_mono(self):
        c, encoder = client(), opus.Encoder()
        for i in range(20):
            c._packet(packet(encoder.encode(TONE, 960), sequence=i))
        self.assertEqual({user for user, _ in c.heard}, {42})
        self.assertAlmostEqual(sum(len(pcm) for _, pcm in c.heard) / 2, 20 * 320, delta=60)
        self.assertGreater(hearing.audioop.rms(c.heard[-1][1], 2), 3000)

    def test_unknown_speakers_and_silence_are_ignored(self):
        c = client()
        c._packet(packet(b"\xf8\xff\xfe"))
        c._packet(packet(b"some opus", ssrc=8))
        self.assertEqual(c.heard, [])

    def test_encrypted_call_that_cannot_be_read_counts_as_deaf(self):
        c = client()
        c._connection.dave_session, c._connection.dave_protocol_version = davey.DaveSession(1, 1, 1), 1
        c._packet(packet(b"not decryptable"))
        self.assertEqual(c.heard, [])
        self.assertIsNotNone(c.deaf_since)
        self.assertFalse(c.is_deaf)
        c.deaf_since -= 9
        self.assertTrue(c.is_deaf)

    def test_utterances(self):
        u = hearing.Utterances(threshold=100)
        frame, quiet = b"\x00\x20" * 320, bytes(640)
        u.add(1, quiet, 0)
        self.assertEqual(u.talking, {})
        for i in range(50):
            u.add(1, frame, i * 0.02)
            if i < 10:
                u.add(2, frame, i * 0.02)   # 0.2 s, too short
        self.assertEqual(u.finished(1.5), [])
        done = u.finished(2.0)
        self.assertEqual([(user, len(pcm)) for user, pcm in done], [(1, 32000)])
        for i in range(1001):
            u.add(3, frame, 5)
        self.assertEqual(len(u.finished(5)), 1)   # 20 s without a pause
        u.add(4, frame, 6)
        u.add(4, frame, 6.52)
        u.add(4, frame, 6.6)      # late, but no pause
        self.assertAlmostEqual(len(u.talking[4][0]) / 2 / hearing.RATE, 0.56, 2)   # Discord leaves pauses out


class Tone(mixer.discord.AudioSource):
    def __init__(self, frames):
        self.frames, self.closed = frames, False

    def read(self):
        self.frames -= 1
        return TONE if self.frames >= 0 else b""

    def cleanup(self):
        self.closed = True


class Mixing(unittest.TestCase):
    def test_music_ducks_under_speech(self):
        m, music = mixer.Mixer(volume=1.0), Tone(60)
        m.set_music(music)
        loud = mixer.audioop.rms(m.read(), 2)
        m.say(bytes(mixer.FRAME * 20))
        during = [mixer.audioop.rms(m.read(), 2) for _ in range(20)][-1]
        self.assertAlmostEqual(during / loud, 0.3, delta=0.02)
        after = [mixer.audioop.rms(m.read(), 2) for _ in range(30)][-1]
        self.assertAlmostEqual(after / loud, 1.0, delta=0.02)
        while m.read():
            pass
        self.assertTrue(music.closed)
        self.assertFalse(m.active)

    def test_a_clip_pauses_the_song_and_only_the_songs_end_is_reported(self):
        ended = []
        m = mixer.Mixer(volume=1.0, on_end=lambda source, heard: ended.append((source, heard)))
        song, clip, broken = Tone(3), Tone(2), Tone(0)
        m.set_music(song)
        m.read()
        m.set_clip(clip)
        for _ in range(3):
            m.read()
        self.assertEqual((clip.closed, song.frames, ended), (True, 2, []))
        for _ in range(3):
            m.read()
        self.assertEqual(ended, [(song, True)])
        self.assertEqual(m.read(), b"")
        m.set_music(broken)
        m.read()
        self.assertEqual(ended[1:], [(broken, False)])
        m.set_music(Tone(5))
        m.set_music(None)       # stopped, so it didn't end by itself
        self.assertEqual(len(ended), 2)

    def test_wav(self):
        out = io.BytesIO()
        with wave.open(out, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(44100)
            w.writeframes(bytes(2 * 44100))
        self.assertAlmostEqual(len(mixer.wav_to_pcm(out.getvalue())), 48000 * 4, delta=16)


if __name__ == "__main__":
    unittest.main()
