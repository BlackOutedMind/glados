"""Talking to the voice nodes (Wyoming) and serving speech as HTTP and Wyoming.

No speech work happens here. She speaks sentence by sentence: each one goes to the
first voice node that accepts it, and to the next one as well if that takes too
long. So she keeps talking when one machine is off, busy or frozen, even halfway.
"""

import asyncio
import io
import logging
import math
import re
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
from wyoming.tts import Synthesize, SynthesizeChunk, SynthesizeStart, SynthesizeStop, SynthesizeStopped, SynthesizeVoice

log = logging.getLogger("glados-orchestrator")

CONNECT_SECONDS = 2
ANSWER_SECONDS = 120
PATIENCE_SECONDS = 3       # how long a machine may take for a sentence, plus the next line, before another one is asked as well
PATIENCE_PER_LETTER = 0.05 # about twice what the phone needs. The server's processor is slower still, but it comes last
HEARING_SECONDS = 15       # the same for speech-to-text, which takes 1 to 3
AVOID_SECONDS = 60         # how long a machine that was too slow is only used when no other is left
SHORTEST_PIECE = 12        # letters. Shorter sentences are made together with the next one
FIRST_PIECE = 25           # letters. A long first sentence is cut at commas, each after this many, so that she starts sooner
LONG_SENTENCE = 60         # letters
STT_RATE = 16000
CHUNK_BYTES = 8192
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


async def answers(address):
    """Whether a voice node says what it is when asked."""
    async with aclosing(talk(address, [Describe().event()])) as replies:
        return await anext(replies, None) is not None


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


class Pieces:
    """Cuts a text that arrives bit by bit into sentences, as voice/speech_text.py does with a whole one."""

    def __init__(self):
        self.text, self.first = "", True

    def add(self, text):
        """The sentences that are complete now."""
        self.text += text
        done = []
        # The phone makes about 26 letters a second and she says about 11, so each part is ready before she gets there.
        while self.first and "```" not in self.text:
            sentence = re.match(r".*?[.!?](?=\s)|[^\n]*", self.text)[0]
            comma = re.compile(r"[,;:](?=\s)").search(sentence, FIRST_PIECE)
            if not comma or len(sentence) < LONG_SENTENCE or len(sentence) - comma.end() < SHORTEST_PIECE:
                break
            done.append(self.text[:comma.end()].strip())
            self.text = self.text[comma.end():].lstrip()
        start = 0
        for end in re.finditer(r"(?<=[.!?])\s+|\n+", self.text):
            piece = self.text[start:end.start()]
            # A piece of code stays in one piece, or the voice nodes can't tell that it isn't for reading out.
            if len(piece.strip()) >= SHORTEST_PIECE and piece.count("```") % 2 == 0:
                done.append(piece.strip())
                start = end.end()
        self.text = self.text[start:]
        self.first = self.first and not start
        return done

    def rest(self):
        rest, self.text = self.text.strip(), ""
        return [rest] if rest else []


async def say_at(address, text, style):
    """(AudioStart, samples) for one sentence from one voice node."""
    voice = SynthesizeVoice(name=style) if style in STYLES else None
    pcm, start = bytearray(), None
    async with aclosing(talk(address, [Synthesize(text=text, voice=voice).event()])) as replies:
        async for event in replies:
            if AudioStart.is_type(event.type):
                start = AudioStart.from_event(event)
            elif AudioChunk.is_type(event.type):
                pcm += AudioChunk.from_event(event).audio
            elif Error.is_type(event.type):
                raise ConnectionError(Error.from_event(event).text)
            elif AudioStop.is_type(event.type) and start:
                return start, bytes(pcm)
    raise ConnectionError("stopped halfway")


async def say_sentence(addresses, text, style=None):
    """The same from whichever node is ready first. They are asked one after another, best first."""
    began = time.monotonic()
    waiting = sorted(addresses, key=lambda a: too_slow.get(a, 0) > began)
    patience = PATIENCE_SECONDS + PATIENCE_PER_LETTER * len(text)
    problems, asked = [], {}
    try:
        while waiting or asked:
            if waiting:
                address = waiting.pop(0)
                asked[asyncio.create_task(say_at(address, text, style))] = address
            done, _ = await asyncio.wait(asked, timeout=patience if waiting else None, return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                address = asked.pop(task)
                try:
                    sound = task.result()
                except OSError as e:
                    problems.append("%s:%d: %s" % (*address, e or type(e).__name__))
                    log.warning("Voice: skipping %s", problems[-1])
                    continue
                too_slow.pop(address, None)
                for slow in asked.values():
                    log.warning("Voice: %s:%d is too slow, used %s:%d", *slow, *address)
                    too_slow[slow] = time.monotonic() + AVOID_SECONDS
                log.info("Voice: %d letters by %s in %.1f s", len(text), address[0], time.monotonic() - began)
                return sound
    finally:
        for task in asked:
            task.cancel()
        await asyncio.gather(*asked, return_exceptions=True)
    raise VoiceOffline("; ".join(problems) or "no voice machine is free")


async def speak(addresses, text, style=None):
    """Her voice as a WAV file. `addresses` is a function that lists the nodes to try right now."""
    pieces, sound, converter = Pieces(), bytearray(), None
    for piece in [*pieces.add(text), *pieces.rest()]:
        start, pcm = await say_sentence(addresses(), piece, style)
        if not converter:
            first, converter = start, AudioChunkConverter(rate=start.rate, width=start.width, channels=start.channels)
        sound += converter.convert(chunk_of(start, pcm)).audio
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(first.channels)
        w.setsampwidth(first.width)
        w.setframerate(first.rate)
        w.writeframes(sound)
    return out.getvalue()


def chunk_of(start, pcm):
    return AudioChunk(rate=start.rate, width=start.width, channels=start.channels, audio=pcm)


async def transcribe(addresses, pcm, language=None, model=None):
    """Text for 16 kHz mono 16-bit samples. A voice machine that doesn't know the model uses Whisper."""
    fmt = {"rate": STT_RATE, "width": 2, "channels": 1}
    events = [Transcribe(name=model, language=language).event(), AudioStart(**fmt).event()]
    events += [AudioChunk(audio=pcm[i:i + 32000], **fmt).event() for i in range(0, len(pcm), 32000)]
    events.append(AudioStop().event())
    began = time.monotonic()
    async with aclosing(first_answer(addresses, events, HEARING_SECONDS)) as replies:
        async for event in replies:
            if Transcript.is_type(event.type):
                text = Transcript.from_event(event).text
                log.info("Hearing: %.1f s of sound in %.1f s, %d letters", len(pcm) / 2 / STT_RATE, time.monotonic() - began, len(text))
                return text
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
            return web.Response(body=await speak(tts_addresses, text, style), content_type="audio/wav")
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
    supports_synthesize_streaming=True,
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


class NewestFirst:
    """Lets the newest answer be spoken before the rest of an older one.

    When somebody calls her again before she is done, nobody hears the old answer any more,
    but Home Assistant still asks for all of it. A long one would hold up the new one.
    """

    def __init__(self):
        self.answers, self.changed = [], asyncio.Event()

    def begin(self, answer):
        self.end(answer)
        self.answers.append(answer)

    def end(self, answer):
        if answer in self.answers:
            self.answers.remove(answer)
            self.changed.set()

    async def turn(self, answer):
        while self.answers and self.answers[-1] is not answer:
            self.changed.clear()
            await self.changed.wait()


newest = NewestFirst()


class TtsServer(AsyncEventHandler):
    """Speaks a whole text, or one that Home Assistant passes on while she is still thinking of the rest."""

    def __init__(self, addresses, *args):
        super().__init__(*args)
        self.addresses = addresses
        self.pieces = None      # set while a text arrives bit by bit
        self.begin(None)

    def begin(self, voice):
        self.style, self.said, self.converter = voice and voice.name, "", None

    async def disconnect(self):
        newest.end(self)

    async def handle_event(self, event):
        try:
            if Describe.is_type(event.type):
                await self.write_event(TTS_INFO.event())
            elif SynthesizeStart.is_type(event.type):
                self.begin(SynthesizeStart.from_event(event).voice)
                self.pieces = Pieces()
            elif SynthesizeChunk.is_type(event.type) and self.pieces:
                await self.say(self.pieces.add(SynthesizeChunk.from_event(event).text))
            elif SynthesizeStop.is_type(event.type) and self.pieces:
                await self.say(self.pieces.rest())
                await self.end()
                await self.write_event(SynthesizeStopped().event())
                self.pieces = None
            elif Synthesize.is_type(event.type) and not self.pieces:   # with the pieces comes the whole text, for older services
                request, pieces = Synthesize.from_event(event), Pieces()
                self.begin(request.voice)
                await self.say(pieces.add(request.text))
                await self.say(pieces.rest())
                await self.end()
        except VoiceOffline as e:
            # Home Assistant keeps every sound it gets for a sentence and plays it again the next time.
            # An error is the only thing it doesn't keep, so no silence here.
            log.warning("Voice offline: %s", e)
            newest.end(self)
            await self.write_event(Error(text=str(e), code="voice-offline").event())
            return False
        return True

    async def say(self, pieces):
        for piece in pieces:
            if not self.said:
                newest.begin(self)
            await newest.turn(self)
            await self.play(*await say_sentence(self.addresses(), piece, self.style))
            self.said = piece

    async def play(self, start, pcm):
        if not self.converter:
            await self.write_event(start.event())
            self.format = start
            self.converter = AudioChunkConverter(rate=start.rate, width=start.width, channels=start.channels)
        pcm = self.converter.convert(chunk_of(start, pcm)).audio
        for i in range(0, len(pcm), CHUNK_BYTES):
            await self.write_event(chunk_of(self.format, pcm[i:i + CHUNK_BYTES]).event())

    async def end(self):
        if not self.converter:   # nothing to say
            await self.play(AudioStart(rate=22050, width=2, channels=1), b"\0\0" * 2205)
        elif self.said.endswith("?"):   # as Home Assistant decides whether to listen on
            await self.play(self.format, your_turn(self.format.rate, self.format.width, self.format.channels))
        newest.end(self)
        await self.write_event(AudioStop().event())


class SttServer(AsyncEventHandler):
    def __init__(self, addresses, model, *args):
        super().__init__(*args)
        self.addresses, self.model = addresses, model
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
                text = await transcribe(self.addresses(), bytes(self.audio), self.language, self.model) if self.audio else ""
                await self.write_event(Transcript(text=text).event())
            except VoiceOffline as e:
                await self.write_event(Error(text=str(e), code="voice-offline").event())
            self.reset()
        return True
