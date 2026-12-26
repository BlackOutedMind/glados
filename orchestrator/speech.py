"""Talking to the voice nodes (Wyoming) and serving speech as HTTP and Wyoming.

No speech work happens here. Each request goes to the first voice node that
accepts it, so she keeps talking when one machine is off or busy.
"""

import asyncio
import io
import logging
import math
import struct
import time
import wave
from contextlib import aclosing

import av
from aiohttp import web
from wyoming.asr import Transcribe, Transcript
from wyoming.audio import AudioChunk, AudioChunkConverter, AudioStart, AudioStop
from wyoming.client import AsyncTcpClient
from wyoming.error import Error
from wyoming.info import AsrModel, AsrProgram, Attribution, Describe, Info, TtsProgram, TtsVoice
from wyoming.server import AsyncEventHandler
from wyoming.tts import Synthesize, SynthesizeVoice

log = logging.getLogger("glados-orchestrator")

CONNECT_SECONDS = 2
ANSWER_SECONDS = 120
FIRST_SOUND_SECONDS = 30   # the desktop needs 12 when it loads its voice first; the last machine has ANSWER_SECONDS
AVOID_SECONDS = 600        # how long a machine that was too slow is only used when no other is left
STT_RATE = 16000
STYLES = ["Neutral", "Standard", "Deep", "Light", "Standard_02"]  # as in voice/server.py
VOICES = [("glados", "GLaDOS"), *((style, f"GLaDOS, {style}") for style in STYLES)]


too_slow = {}  # address: until when to avoid it


class VoiceOffline(Exception):
    """No voice node could take the request. The message says why."""


async def talk(address, events):
    """Send events to one voice node and yield its replies."""
    client = AsyncTcpClient(*address)
    try:
        try:
            await asyncio.wait_for(client.connect(), CONNECT_SECONDS)
        except asyncio.TimeoutError:
            raise ConnectionError("didn't connect in time") from None
        for event in events:
            await client.write_event(event)
        while event := await asyncio.wait_for(client.read_event(), ANSWER_SECONDS):
            yield event
    finally:
        try:
            await client.disconnect()
        except OSError:
            pass


async def first_answer(addresses, events, patience=ANSWER_SECONDS):
    """Yield the replies of the first node that accepts. Never switches once a reply has begun.

    A node that says nothing for `patience` seconds is passed over, unless it's the last one.
    """
    problems = []
    addresses = sorted(addresses, key=lambda a: too_slow.get(a, 0) > time.monotonic())
    for address in addresses:
        replies = talk(address, events)
        try:
            limit = ANSWER_SECONDS if address == addresses[-1] else patience
            try:
                first = await asyncio.wait_for(anext(replies, None), limit)
            except asyncio.TimeoutError:
                too_slow[address] = time.monotonic() + AVOID_SECONDS
                raise ConnectionError(f"silent for {limit} s") from None
            too_slow.pop(address, None)
            if first is None:
                raise ConnectionError("closed the connection without an answer")
            if Error.is_type(first.type):
                raise ConnectionError(Error.from_event(first).text)
        except OSError as e:
            await replies.aclose()
            problems.append("%s:%d: %s" % (*address, e or type(e).__name__))
            log.warning("Voice: skipping %s", problems[-1])
            continue
        try:
            yield first
            async for event in replies:
                yield event
        finally:
            await replies.aclose()
        return
    raise VoiceOffline("; ".join(problems) or "no voice machine is free")


def synthesize_event(text, style=None):
    voice = SynthesizeVoice(name=style) if style in STYLES else None
    return Synthesize(text=text, voice=voice).event()


async def speak(addresses, text, style=None):
    """Her voice as a WAV file."""
    pcm, start = bytearray(), None
    async with aclosing(first_answer(addresses, [synthesize_event(text, style)], FIRST_SOUND_SECONDS)) as replies:
        async for event in replies:
            if AudioStart.is_type(event.type):
                start = AudioStart.from_event(event)
            elif AudioChunk.is_type(event.type):
                pcm += AudioChunk.from_event(event).audio
            elif Error.is_type(event.type):
                raise VoiceOffline(Error.from_event(event).text)
            elif AudioStop.is_type(event.type):
                break
        else:
            raise VoiceOffline("the voice stopped halfway")
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(start.channels)
        w.setsampwidth(start.width)
        w.setframerate(start.rate)
        w.writeframes(pcm)
    return out.getvalue()


async def transcribe(addresses, pcm, language=None):
    """Text for 16 kHz mono 16-bit samples."""
    fmt = {"rate": STT_RATE, "width": 2, "channels": 1}
    events = [Transcribe(language=language).event(), AudioStart(**fmt).event()]
    events += [AudioChunk(audio=pcm[i:i + 32000], **fmt).event() for i in range(0, len(pcm), 32000)]
    events.append(AudioStop().event())
    async with aclosing(first_answer(addresses, events)) as replies:
        async for event in replies:
            if Transcript.is_type(event.type):
                return Transcript.from_event(event).text
            if Error.is_type(event.type):
                raise VoiceOffline(Error.from_event(event).text)
    raise VoiceOffline("no transcript came back")


def decode(data):
    """Any audio file to 16 kHz mono 16-bit samples."""
    resampler = av.AudioResampler(format="s16", layout="mono", rate=STT_RATE)
    pcm = bytearray()
    with av.open(io.BytesIO(data)) as container:
        for frame in container.decode(audio=0):
            for out in resampler.resample(frame):
                pcm += bytes(out.planes[0])[:out.samples * 2]  # the buffer can be padded
        for out in resampler.resample(None):
            pcm += bytes(out.planes[0])[:out.samples * 2]
    return bytes(pcm)


# HTTP, in the shape OpenAI uses

def bad_request(message):
    return web.json_response({"error": {"message": message}}, status=400)


def offline(e):
    return web.json_response({"error": {"message": f"Her voice is offline: {e}"}, "voice": False}, status=503,
                             headers={"X-Voice-Offline": "1"})


def add_routes(app, tts_addresses, stt_addresses):
    """tts_addresses and stt_addresses are functions that list the nodes to try right now."""

    async def say(text, style):
        if not isinstance(text, str) or not text.strip():
            return bad_request("The text is empty.")
        try:
            return web.Response(body=await speak(tts_addresses(), text, style), content_type="audio/wav")
        except VoiceOffline as e:
            return offline(e)

    async def speech(request):
        try:
            body = await request.json()
            text = body["input"]
        except (ValueError, KeyError, TypeError):
            return bad_request("Send JSON with an 'input' text.")
        return await say(text, body.get("voice"))

    async def ui_tts(request):
        return await say(request.query.get("text", ""), request.query.get("style"))

    async def transcriptions(request):
        if not request.content_type.startswith("multipart/"):
            return bad_request("Send the audio as multipart form data.")
        form = await request.post()
        upload = form.get("file")
        if not isinstance(upload, web.FileField):
            return bad_request("No 'file' in the form.")
        try:
            pcm = await asyncio.to_thread(decode, upload.file.read())
        except (av.FFmpegError, IndexError):
            return bad_request("Could not read that audio file.")
        try:
            return web.json_response({"text": await transcribe(stt_addresses(), pcm, form.get("language") or None)})
        except VoiceOffline as e:
            return offline(e)

    async def voices(_):
        return web.json_response({"voices": [{"id": id, "name": name} for id, name in VOICES]})

    async def models(_):
        return web.json_response({"models": [{"id": "tts-1", "name": "GLaDOS"}]})

    app.router.add_post("/v1/audio/speech", speech)
    app.router.add_post("/v1/audio/transcriptions", transcriptions)
    app.router.add_get("/v1/audio/voices", voices)
    app.router.add_get("/v1/audio/models", models)
    app.router.add_get("/ui/tts", ui_tts)


# Wyoming, for Home Assistant

CREDIT = Attribution(name="GLaDOS", url="https://github.com/BlackOutedMind/glados")
TTS_INFO = Info(tts=[TtsProgram(
    name="glados", description="GLaDOS speech", attribution=CREDIT, installed=True, version=None,
    voices=[TtsVoice(name=id, description=name, attribution=CREDIT, installed=True, version=None, languages=["en"])
            for id, name in VOICES],
)])
STT_INFO = Info(asr=[AsrProgram(
    name="faster-whisper", description="GLaDOS hearing", attribution=CREDIT, installed=True, version=None,
    models=[AsrModel(name="whisper", description="Whisper", attribution=CREDIT, installed=True, version=None,
                     languages=["en", "pt"])],
)])


def your_turn(rate, width, channels):
    """A short rising beep. After a question, Home Assistant's phones listen for the answer without a sound of their own."""
    if width != 2:
        return b""
    samples = [0] * int(rate * 0.12)
    for pitch in (660, 880):
        length = int(rate * 0.09)
        samples += [int(6000 * math.sin(math.pi * i / length) * math.sin(2 * math.pi * pitch * i / rate)) for i in range(length)]
    return struct.pack(f"<{len(samples) * channels}h", *(s for s in samples for _ in range(channels)))


class TtsServer(AsyncEventHandler):
    def __init__(self, addresses, *args):
        super().__init__(*args)
        self.addresses = addresses

    async def handle_event(self, event):
        if Describe.is_type(event.type):
            await self.write_event(TTS_INFO.event())
        elif Synthesize.is_type(event.type):
            try:
                async with aclosing(first_answer(self.addresses(), [event], FIRST_SOUND_SECONDS)) as replies:
                    question = Synthesize.from_event(event).text.rstrip().endswith("?")   # as Home Assistant decides it
                    sound = None
                    async for reply in replies:
                        if AudioStart.is_type(reply.type):
                            sound = AudioStart.from_event(reply)
                        elif AudioStop.is_type(reply.type) and question and sound:
                            beep = your_turn(sound.rate, sound.width, sound.channels)
                            await self.write_event(AudioChunk(rate=sound.rate, width=sound.width, channels=sound.channels, audio=beep).event())
                        await self.write_event(reply)
                        if AudioStop.is_type(reply.type):
                            break
            except VoiceOffline as e:
                # Home Assistant shows an error for no audio at all, so she is briefly silent instead.
                log.warning("Voice offline: %s", e)
                await self.write_event(AudioStart(rate=22050, width=2, channels=1).event())
                await self.write_event(AudioChunk(rate=22050, width=2, channels=1, audio=b"\0\0" * 4410).event())
                await self.write_event(AudioStop().event())
        return True


class SttServer(AsyncEventHandler):
    def __init__(self, addresses, *args):
        super().__init__(*args)
        self.addresses = addresses
        self.language = None
        self.reset()

    def reset(self):
        self.audio = bytearray()
        self.converter = AudioChunkConverter(rate=STT_RATE, width=2, channels=1)

    async def handle_event(self, event):
        if Describe.is_type(event.type):
            await self.write_event(STT_INFO.event())
        elif Transcribe.is_type(event.type):
            self.language = Transcribe.from_event(event).language
        elif AudioStart.is_type(event.type):
            self.reset()
        elif AudioChunk.is_type(event.type):
            self.audio += self.converter.convert(AudioChunk.from_event(event)).audio
        elif AudioStop.is_type(event.type):
            try:
                text = await transcribe(self.addresses(), bytes(self.audio), self.language) if self.audio else ""
                await self.write_event(Transcript(text=text).event())
            except VoiceOffline as e:
                await self.write_event(Error(text=str(e), code="voice-offline").event())
            self.reset()
        return True
