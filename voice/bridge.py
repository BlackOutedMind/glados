#!/usr/bin/env python3
"""Lets Open WebUI use the voice nodes: OpenAI-style HTTP in, Wyoming out.

Runs on the management server and does no speech work itself. Each request goes
to the first node in the list that accepts it, so she keeps talking when one
machine is off or busy.
"""

import asyncio
import io
import logging
import os
import wave

import av
from aiohttp import web
from wyoming.asr import Transcribe, Transcript
from wyoming.audio import AudioChunk, AudioStart, AudioStop
from wyoming.client import AsyncTcpClient
from wyoming.error import Error
from wyoming.tts import Synthesize

log = logging.getLogger("glados-bridge")

CONNECT_SECONDS = 2
STT_RATE = 16000

TTS_NODES = web.AppKey("tts_nodes", list)
STT_NODES = web.AppKey("stt_nodes", list)
TIMEOUT = web.AppKey("timeout", float)


class NodeError(Exception):
    pass


def parse_nodes(value):
    nodes = []
    for item in filter(None, (part.strip() for part in value.split(","))):
        host, _, port = item.rpartition(":")
        if not host or not port.isdigit():
            raise ValueError(f"Expected host:port, got {item!r}")
        nodes.append((host, int(port)))
    if not nodes:
        raise ValueError("No voice nodes set")
    return nodes


async def ask(node, events, collect):
    """Send events to one node and pass its replies to collect() until it returns a result."""
    client = AsyncTcpClient(*node)
    try:
        await asyncio.wait_for(client.connect(), CONNECT_SECONDS)
        for event in events:
            await client.write_event(event)
        while event := await client.read_event():
            if Error.is_type(event.type):
                raise NodeError(Error.from_event(event).text)
            result = collect(event)
            if result is not None:
                return result
        raise NodeError("closed the connection without an answer")
    finally:
        try:
            await client.disconnect()
        except OSError:
            pass


async def first_answer(nodes, events, make_collect, timeout):
    problems = []
    for node in nodes:
        name = "%s:%d" % node
        try:
            return await asyncio.wait_for(ask(node, events, make_collect()), timeout)
        except (NodeError, OSError, asyncio.TimeoutError) as e:
            problems.append(f"{name}: {e or type(e).__name__}")
            log.warning("Skipping %s", problems[-1])
    raise web.HTTPBadGateway(
        text=web.json_response({"error": {"message": "No voice node answered. " + "; ".join(problems)}}).text,
        content_type="application/json",
    )


def collect_wav():
    pcm, fmt = bytearray(), {}

    def collect(event):
        if AudioStart.is_type(event.type):
            start = AudioStart.from_event(event)
            fmt.update(rate=start.rate, width=start.width, channels=start.channels)
        elif AudioChunk.is_type(event.type):
            pcm.extend(AudioChunk.from_event(event).audio)
        elif AudioStop.is_type(event.type):
            if not fmt:
                raise NodeError("sent no audio")
            out = io.BytesIO()
            with wave.open(out, "wb") as w:
                w.setnchannels(fmt["channels"])
                w.setsampwidth(fmt["width"])
                w.setframerate(fmt["rate"])
                w.writeframes(pcm)
            return out.getvalue()
        return None

    return collect


def collect_text():
    return lambda event: Transcript.from_event(event).text if Transcript.is_type(event.type) else None


def decode(data):
    """Any audio file to 16 kHz mono 16-bit samples."""
    resampler = av.AudioResampler(format="s16", layout="mono", rate=STT_RATE)
    pcm = bytearray()
    with av.open(io.BytesIO(data)) as container:
        for frame in container.decode(audio=0):
            for out in resampler.resample(frame):
                pcm += bytes(out.planes[0])[:out.samples * 2]  # the buffer can be padded
        for out in resampler.resample(None):
            pcm += bytes(out.planes[0])[:out.samples * 2]  # the buffer can be padded
    return bytes(pcm)


def bad_request(message):
    return web.json_response({"error": {"message": message}}, status=400)


async def speech(request):
    try:
        text = (await request.json())["input"]
    except (ValueError, KeyError, TypeError):
        return bad_request("Send JSON with an 'input' text.")
    if not isinstance(text, str) or not text.strip():
        return bad_request("'input' is empty.")
    app = request.app
    wav = await first_answer(app[TTS_NODES], [Synthesize(text=text).event()], collect_wav, app[TIMEOUT])
    return web.Response(body=wav, content_type="audio/wav")


async def transcriptions(request):
    if not request.content_type.startswith("multipart/"):
        return bad_request("Send the audio as multipart form data.")
    upload = (await request.post()).get("file")
    if not isinstance(upload, web.FileField):
        return bad_request("No 'file' in the form.")
    try:
        pcm = await asyncio.to_thread(decode, upload.file.read())
    except (av.FFmpegError, IndexError):
        return bad_request("Could not read that audio file.")
    fmt = {"rate": STT_RATE, "width": 2, "channels": 1}
    events = [Transcribe().event(), AudioStart(**fmt).event()]
    events += [AudioChunk(audio=pcm[i:i + 32000], **fmt).event() for i in range(0, len(pcm), 32000)]
    events.append(AudioStop().event())
    app = request.app
    return web.json_response({"text": await first_answer(app[STT_NODES], events, collect_text, app[TIMEOUT])})


async def voices(_):
    return web.json_response({"voices": [{"id": "glados", "name": "GLaDOS"}]})


async def models(_):
    return web.json_response({"object": "list", "data": [{"id": "glados", "object": "model"}]})


async def audio_models(_):
    return web.json_response({"models": [{"id": "glados", "name": "GLaDOS"}]})


async def health(_):
    return web.json_response({"ok": True})


def make_app(tts_nodes, stt_nodes, timeout=120):
    app = web.Application(client_max_size=25 * 1024 * 1024)
    app[TTS_NODES], app[STT_NODES], app[TIMEOUT] = parse_nodes(tts_nodes), parse_nodes(stt_nodes), timeout
    app.router.add_post("/v1/audio/speech", speech)
    app.router.add_post("/v1/audio/transcriptions", transcriptions)
    app.router.add_get("/v1/audio/voices", voices)
    app.router.add_get("/v1/audio/models", audio_models)
    app.router.add_get("/v1/models", models)
    app.router.add_get("/health", health)
    return app


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    web.run_app(
        make_app(os.environ["TTS_NODES"], os.environ["STT_NODES"], float(os.environ.get("NODE_TIMEOUT") or 120)),
        port=int(os.environ.get("PORT") or 8770),
        access_log=None,
    )
