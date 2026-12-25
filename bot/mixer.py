"""What she plays into a call: music, clips and her voice at the same time."""

import collections
import io
import threading
import wave

import audioop
import discord

FRAME = discord.opus.Encoder.FRAME_SIZE   # 20 ms of 48 kHz stereo
SILENCE = bytes(FRAME)


def wav_to_pcm(data):
    """A WAV file as 48 kHz stereo 16-bit samples."""
    with wave.open(io.BytesIO(data)) as w:
        channels, width, rate = w.getnchannels(), w.getsampwidth(), w.getframerate()
        pcm = w.readframes(w.getnframes())
    if width != 2:
        pcm = audioop.lin2lin(pcm, width, 2)
    if channels == 2:
        pcm = audioop.tomono(pcm, 2, 0.5, 0.5)
    if rate != 48000:
        pcm, _ = audioop.ratecv(pcm, 2, 1, rate, 48000, None)
    return audioop.tostereo(pcm, 2, 1, 1)


class Mixer(discord.AudioSource):
    """Music or a clip, turned down while she speaks. Returns nothing, which ends playback, once both are done."""

    def __init__(self, volume=0.6, duck=0.3):
        self.volume, self.duck = volume, duck
        self.lock = threading.Lock()
        self.music = None
        self.music_title = None
        self.speech = collections.deque()
        self.level = 1.0

    def say(self, pcm):
        with self.lock:
            self.speech.extend(pcm[i:i + FRAME].ljust(FRAME, b"\0") for i in range(0, len(pcm), FRAME))

    def set_music(self, source, title=None):
        with self.lock:
            old, self.music, self.music_title = self.music, source, title
        if old:
            old.cleanup()

    def stop(self):
        with self.lock:
            self.speech.clear()
        self.set_music(None)

    @property
    def speaking(self):
        return bool(self.speech)

    @property
    def active(self):
        return bool(self.speech) or self.music is not None

    def read(self):
        with self.lock:
            speech = self.speech.popleft() if self.speech else None
            source = self.music
        # Outside the lock: a slow download may keep this waiting.
        music = source.read() if source else None
        if source and len(music) < FRAME:
            music = None
            with self.lock:
                if self.music is source:
                    self.music = self.music_title = None
            source.cleanup()
        # Slide between the two levels, so the music doesn't jump.
        target = self.duck if speech else 1.0
        self.level += max(-0.1, min(0.05, target - self.level))
        if music:
            music = audioop.mul(music, 2, self.volume * self.level)
        if speech and music:
            return audioop.add(speech, music, 2)
        return speech or music or (SILENCE if self.active else b"")

    def is_opus(self):
        return False
