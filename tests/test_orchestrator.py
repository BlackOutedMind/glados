"""Run with: python3 -m unittest discover tests

Needs orchestrator/requirements.txt installed and is skipped without it.
"""

import asyncio
import datetime
import importlib.util
import io
import json
import os
import sys
import tempfile
import unittest
from unittest import mock
import unittest.mock
import wave
from functools import partial
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

try:
    from aiohttp import FormData, web
    from aiohttp.test_utils import TestClient, TestServer
    from wyoming.asr import Transcribe, Transcript
    from wyoming.audio import AudioChunk, AudioStart, AudioStop
    from wyoming.client import AsyncTcpClient
    from wyoming.error import Error
    from wyoming.server import AsyncEventHandler, AsyncServer
    from wyoming.info import Describe, Info
    from wyoming.tts import Synthesize, SynthesizeChunk, SynthesizeStart, SynthesizeStop, SynthesizeStopped
    import av  # noqa: F401  (speech.py needs it)
except ImportError:
    raise unittest.SkipTest("orchestrator/requirements.txt is not installed")

sys.path.insert(0, str(ROOT / "orchestrator"))
import persona  # noqa: E402
import speech  # noqa: E402
import toolcalls  # noqa: E402
from habits import Habits  # noqa: E402


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


orchestrator = load("orchestrator_server", ROOT / "orchestrator" / "server.py")
node = load("node_server", ROOT / "node" / "server.py")


class FakeVoice:
    """A stand-in voice node that says 0.1s of silence and hears how many bytes it got, and in which language."""

    def __init__(self, busy=False, delay=0, frozen=False, dies_at=None):
        self.busy, self.delay, self.frozen, self.dies_at = busy, delay, frozen, dies_at
        self.asked, self.texts = 0, []
        self.style = None

    async def start(self, case):
        voice = self

        class Handler(AsyncEventHandler):
            heard, language, model = 0, None, None

            async def handle_event(self, event):
                if voice.frozen:
                    return True
                if Describe.is_type(event.type):
                    await self.write_event(Info().event())
                    return True
                if voice.busy:
                    await self.write_event(Error(text="This machine is busy: gaming", code="busy").event())
                    return False
                if Synthesize.is_type(event.type):
                    asked = Synthesize.from_event(event).voice
                    voice.style = asked and asked.name
                    voice.asked += 1
                    voice.texts.append(Synthesize.from_event(event).text)
                    if voice.asked == voice.dies_at:
                        await self.write_event(AudioStart(rate=44100, width=2, channels=1).event())
                        return False
                    await asyncio.sleep(voice.delay)
                    await self.write_event(AudioStart(rate=44100, width=2, channels=1).event())
                    await self.write_event(AudioChunk(rate=44100, width=2, channels=1, audio=b"\0\0" * 4410).event())
                    await self.write_event(AudioStop().event())
                elif Transcribe.is_type(event.type):
                    self.language, self.model = Transcribe.from_event(event).language, Transcribe.from_event(event).name
                elif AudioChunk.is_type(event.type):
                    self.heard += len(AudioChunk.from_event(event).audio)
                elif AudioStop.is_type(event.type):
                    await self.write_event(Transcript(text=f"{self.heard} {self.language}" + (f" {self.model}" if self.model else "")).event())
                return True

        server = AsyncServer.from_uri("tcp://127.0.0.1:0")
        await server.start(Handler)
        case.addAsyncCleanup(server.stop)
        return "127.0.0.1", server._server.sockets[0].getsockname()[1]


class Speech(unittest.IsolatedAsyncioTestCase):
    async def client(self, *addresses):
        app = web.Application()
        speech.add_routes(app, lambda: list(addresses), lambda: list(addresses))
        client = TestClient(TestServer(app))
        await client.start_server()
        self.addAsyncCleanup(client.close)
        return client

    async def test_skips_dead_and_busy_nodes(self):
        good = FakeVoice()
        client = await self.client(("127.0.0.1", 1), await FakeVoice(busy=True).start(self), await good.start(self))
        response = await client.post("/v1/audio/speech", json={"input": "Hello.", "voice": "Deep"})
        self.assertEqual(response.status, 200)
        self.assertEqual(good.style, "Deep")
        with wave.open(io.BytesIO(await response.read())) as w:
            self.assertEqual((w.getframerate(), w.getnframes()), (44100, 4410))
        self.assertEqual((await client.get("/ui/tts?text=Hi&style=nonsense")).status, 200)
        self.assertIsNone(good.style)

    def setUp(self):
        speech.too_slow.clear()

    async def test_a_slow_node_gets_help_and_is_then_avoided(self):
        slow, quick = FakeVoice(delay=5), FakeVoice()
        client = await self.client(await slow.start(self), await quick.start(self))
        with unittest.mock.patch.object(speech, "PATIENCE_SECONDS", 0.2):
            for _ in range(2):
                self.assertEqual((await asyncio.wait_for(client.post("/v1/audio/speech", json={"input": "Hello."}), 2)).status, 200)
        self.assertEqual((slow.asked, quick.asked), (1, 2))

    async def test_the_slow_node_may_still_win(self):
        first, second = FakeVoice(delay=0.8), FakeVoice(delay=5)
        client = await self.client(await first.start(self), await second.start(self))
        with unittest.mock.patch.object(speech, "PATIENCE_SECONDS", 0.2), unittest.mock.patch.object(speech, "PATIENCE_PER_LETTER", 0):
            self.assertEqual((await asyncio.wait_for(client.post("/v1/audio/speech", json={"input": "Hello."}), 2)).status, 200)
        self.assertEqual((first.asked, second.asked), (1, 1))

    async def test_the_last_node_may_take_its_time(self):
        client = await self.client(await FakeVoice(delay=0.6).start(self))
        with unittest.mock.patch.object(speech, "PATIENCE_SECONDS", 0.2):
            self.assertEqual((await client.post("/v1/audio/speech", json={"input": "Hello."})).status, 200)

    async def test_a_node_that_dies_halfway_is_replaced(self):
        dying, good = FakeVoice(dies_at=2), FakeVoice()
        client = await self.client(await dying.start(self), await good.start(self))
        response = await client.post("/v1/audio/speech", json={"input": "This is the first one. And this is the second."})
        with wave.open(io.BytesIO(await response.read())) as w:
            self.assertEqual(w.getnframes(), 2 * 4410)
        self.assertEqual(good.texts, ["And this is the second."])

    async def test_offline_says_why(self):
        for client in (await self.client(await FakeVoice(busy=True).start(self)), await self.client()):
            response = await client.post("/v1/audio/speech", json={"input": "Hello."})
            self.assertEqual((response.status, response.headers["X-Voice-Offline"]), (503, "1"))
            self.assertIs((await response.json())["voice"], False)

    async def test_transcription_resamples_and_passes_the_language(self):
        client = await self.client(await FakeVoice().start(self))
        out = io.BytesIO()
        with wave.open(out, "wb") as w:
            w.setnchannels(2)
            w.setsampwidth(2)
            w.setframerate(48000)
            w.writeframes(b"\0" * 4 * 48000)
        form = FormData()
        form.add_field("file", out.getvalue(), filename="a.wav")
        form.add_field("language", "pt")
        response = await client.post("/v1/audio/transcriptions", data=form)
        heard, language = (await response.json())["text"].split()
        self.assertAlmostEqual(int(heard), 32000, delta=100)
        self.assertEqual(language, "pt")

    async def test_bad_requests(self):
        client = await self.client(await FakeVoice().start(self))
        self.assertEqual((await client.post("/v1/audio/speech", json={"input": " "})).status, 400)
        self.assertEqual((await client.post("/v1/audio/speech", data="x")).status, 400)
        form = FormData()
        form.add_field("file", b"not audio", filename="a.wav")
        self.assertEqual((await client.post("/v1/audio/transcriptions", data=form)).status, 400)

    async def wyoming(self, handler, addresses, *events, options=()):
        server = AsyncServer.from_uri("tcp://127.0.0.1:0")
        await server.start(partial(handler, lambda: addresses, *options))
        self.addAsyncCleanup(server.stop)
        client = AsyncTcpClient("127.0.0.1", server._server.sockets[0].getsockname()[1])
        await client.connect()
        self.addAsyncCleanup(client.disconnect)
        for event in events:
            await client.write_event(event)
        return client

    async def test_wyoming_says_when_offline(self):
        # Never silence instead: Home Assistant would keep it and play it for the same sentence from then on.
        for events in ([Synthesize(text="Hello.").event()],
                       [SynthesizeStart().event(), SynthesizeChunk(text="Hello.").event(), SynthesizeStop().event()]):
            client = await self.wyoming(speech.TtsServer, [], *events)
            self.assertEqual(Error.from_event(await client.read_event()).code, "voice-offline")

    async def test_wyoming_speaks_while_she_is_still_thinking(self):
        voice = FakeVoice()
        client = await self.wyoming(speech.TtsServer, [await voice.start(self)], SynthesizeStart().event())
        for part in ("Oh. It's", " 3.5 degrees outside", ". Wear a", " coat"):
            await client.write_event(SynthesizeChunk(text=part).event())
        self.assertTrue(AudioStart.is_type((await asyncio.wait_for(client.read_event(), 2)).type))
        self.assertEqual(voice.texts, ["Oh. It's 3.5 degrees outside."])
        await client.write_event(SynthesizeChunk(text=", will you?").event())
        await client.write_event(Synthesize(text="Oh. It's 3.5 degrees outside. Wear a coat, will you?").event())
        await client.write_event(SynthesizeStop().event())
        kinds, frames = [], 0
        while not SynthesizeStopped.is_type((event := await asyncio.wait_for(client.read_event(), 2)).type):
            kinds.append(event.type)
            if AudioChunk.is_type(event.type):
                frames += len(AudioChunk.from_event(event).audio) // 2
        self.assertEqual(voice.texts[1:], ["Wear a coat, will you?"])
        self.assertEqual((kinds.count("audio-start"), kinds.count("audio-stop"), kinds[-1]), (0, 1, "audio-stop"))
        self.assertAlmostEqual(frames, 2 * 4410 + 0.3 * 44100, delta=5)

    async def test_the_newest_answer_goes_first(self):
        voice = FakeVoice(delay=0.2)
        addresses = [await voice.start(self)]
        old = await self.wyoming(speech.TtsServer, addresses, Synthesize(text="The first old one. The second old one. The third old one.").event())
        await asyncio.sleep(0.1)
        new = await self.wyoming(speech.TtsServer, addresses, Synthesize(text="The first new one. The second new one.").event())
        for client in (new, old):
            while not AudioStop.is_type((await asyncio.wait_for(client.read_event(), 3)).type):
                pass
        self.assertEqual([t.split()[-2] for t in voice.texts], ["old", "new", "new", "old", "old"])
        # One that hangs up doesn't block the others.
        gone = await self.wyoming(speech.TtsServer, addresses, SynthesizeStart().event(), SynthesizeChunk(text="This never ends. ").event())
        await asyncio.wait_for(gone.read_event(), 3)
        old = await self.wyoming(speech.TtsServer, addresses, Synthesize(text="An old one again.").event())
        await gone.disconnect()
        while not AudioStop.is_type((await asyncio.wait_for(old.read_event(), 3)).type):
            pass
        self.assertEqual(speech.newest.answers, [])

    def test_pieces(self):
        text = "1. Buy the milk. Yes! Then:\n```\nprint(1). Now go on.\n\nx\n```\nDone with that. Bye"
        whole = speech.Pieces()
        expected = [*whole.add(text), *whole.rest()]
        self.assertEqual(expected, ["1. Buy the milk.", "Yes! Then:\n```\nprint(1). Now go on.\n\nx\n```", "Done with that.", "Bye"])
        # Only a long first sentence is cut at a comma.
        long = "Oh, how thoughtful of you to ask, the forecast says that it rains all day tomorrow. Take an umbrella, a coat, a hat, and another umbrella for the first one."
        whole = speech.Pieces()
        self.assertEqual(whole.add(long)[:2], ["Oh, how thoughtful of you to ask,", "the forecast says that it rains all day tomorrow."])
        self.assertEqual(whole.rest(), [long[long.index("Take"):]])
        self.assertEqual(speech.Pieces().add("It is seventy degrees outside, as usual. Bye"), ["It is seventy degrees outside, as usual."])
        bits, found = speech.Pieces(), []
        for letter in text:
            found += bits.add(letter)
        self.assertEqual([*found, *bits.rest()], expected)

    async def test_wyoming_beeps_after_a_question(self):
        lengths = []
        for text in ("Hello.", "Really? Fine.", "Should I? "):
            client = await self.wyoming(speech.TtsServer, [await FakeVoice().start(self)], Synthesize(text=text).event())
            audio = b""
            while not AudioStop.is_type((event := await client.read_event()).type):
                if AudioChunk.is_type(event.type):
                    audio += AudioChunk.from_event(event).audio
            lengths.append(len(audio) // 2)
        self.assertEqual(lengths[:2], [4410, 4410])
        self.assertAlmostEqual(lengths[2], 4410 + 0.3 * 44100, delta=5)

    async def test_wyoming_hearing(self):
        fmt = {"rate": 16000, "width": 2, "channels": 1}
        events = [Transcribe(language="pt").event(), AudioStart(**fmt).event(),
                  AudioChunk(audio=b"\0" * 3200, **fmt).event(), AudioStop().event()]
        client = await self.wyoming(speech.SttServer, [await FakeVoice().start(self)], *events, options=["parakeet"])
        self.assertEqual(Transcript.from_event(await client.read_event()).text, "3200 pt parakeet")
        client = await self.wyoming(speech.SttServer, [], *events, options=["parakeet"])
        self.assertEqual(Error.from_event(await client.read_event()).code, "voice-offline")


class FakeOllama:
    def __init__(self, models):
        self.models, self.requests, self.loaded, self.answers = list(models), [], [], []
        self.keep_alive, self.expires = None, "2020-01-01T00:00:00.123456789Z"

    async def start(self, case):
        app = web.Application()

        async def tags(_):
            return web.json_response({"models": [{"name": m} for m in self.models]})

        async def ps(_):
            return web.json_response({"models": [{"name": m, "expires_at": self.expires} for m in self.loaded]})

        async def pull(request):
            self.models.append((await request.json())["model"])
            return web.Response(text='{"status": "pulling"}\n{"status": "success"}\n')

        async def generate(request):
            body = await request.json()
            if body.get("keep_alive") == 0:
                self.loaded.remove(body["model"])
            self.keep_alive = body.get("keep_alive")
            if self.keep_alive != 0 and body["model"] not in self.loaded:
                self.loaded.append(body["model"])
            return web.json_response({"done": True})

        async def chat(request):
            self.requests.append(await request.json())
            content = self.answers.pop(0) if self.answers else "Oh. It's you."
            return web.json_response({"message": {"role": "assistant", "content": content}})

        app.router.add_get("/api/tags", tags)
        app.router.add_get("/api/ps", ps)
        app.router.add_post("/api/pull", pull)
        app.router.add_post("/api/generate", generate)
        app.router.add_post("/api/chat", chat)
        app.router.add_post("/v1/chat/completions", chat)
        server = TestServer(app)
        await server.start_server()
        case.addAsyncCleanup(server.close)
        return str(server.make_url("")).rstrip("/")


class Chat(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.ollama = FakeOllama(["hf.co/llmfan46/gemma-4-E4B-it-ultra-uncensored-heretic-GGUF:Q4_K_M", "k2-horizon:7b"])
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.busy_file = Path(self.folder.name) / "busy"
        os.environ.update(OLLAMA_URL=await self.ollama.start(self), BUSY_FILE=str(self.busy_file), WARMUP="1",
                          NODE_NAME="tesla")
        self.node = node.Node()
        server = TestServer(node.make_app(self.node))
        await server.start_server()
        self.addAsyncCleanup(server.close)
        self.node_client = TestClient(server)
        self.addAsyncCleanup(self.node_client.close)
        self.o = orchestrator.Orchestrator({
            "NODES": "dead=127.0.0.2,tesla=127.0.0.1", "VOICE_NODES": "tesla", "NODE_HTTP_PORT": str(server.port),
            "NODE_TTS_PORT": "1", "NODE_STT_PORT": "1", "PERSONA_DIR": str(ROOT / "persona"), "POLL_SECONDS": "0.05",
            "HABITS_FILE": str(Path(self.folder.name) / "habits.json")})
        app_server = TestServer(orchestrator.make_app(self.o))
        self.client = TestClient(app_server)
        await self.client.start_server()
        self.addAsyncCleanup(self.client.close)
        await self.until(lambda: self.o.nodes["tesla"].free)

    async def until(self, check):
        for _ in range(200):
            if check():
                return
            await asyncio.sleep(0.05)
        self.fail("it never happened")

    async def test_repeats_an_open_question(self):
        ask = "Should I really shut down the PS3, yes or no?"
        messages = [{"role": "user", "content": "PS3 off"}, {"role": "tool", "content": f"The last words must be this question: {ask}"},
                    {"role": "assistant", "content": ask}, {"role": "user", "content": "Hey GLaDOS?"}]
        tools = [{"function": {"name": "device_power", "parameters": {"properties": {"device": {"type": "string"}}}}}]
        for stream in (True, False):
            response = await self.client.post("/api/chat", json={"model": "glados", "messages": messages, "tools": tools, "stream": stream})
            answer = json.loads(await response.text())
            self.assertEqual((answer["message"]["content"], answer["done"]), (ask, True))
        self.assertEqual(self.ollama.requests, [])

    async def test_a_phone_that_only_speaks(self):
        voice = FakeVoice()
        host, port = await voice.start(self)
        o = orchestrator.Orchestrator({"NODES": f"tesla=127.0.0.2,phone={host}", "LLM_NODES": "tesla",
                                       "VOICE_NODES": "phone,tesla", "NODE_HTTP_PORT": "1", "NODE_TTS_PORT": str(port),
                                       "NODE_STT_PORT": "1", "PERSONA_DIR": str(ROOT / "persona"),
                                       "HABITS_FILE": str(Path(self.folder.name) / "none.json")})
        o.http = self.o.http
        await o.poll(o.nodes["phone"])
        voice.frozen = True   # by Android. It still takes connections
        for expected in (True, True, False, False):
            await o.poll(o.nodes["phone"])
            self.assertEqual(bool(o.tts_addresses()), expected)
        voice.frozen = False
        await o.poll(o.nodes["phone"])
        self.assertEqual(o.tts_addresses(), [(host, port)])
        self.assertEqual(o.stt_addresses(), [])
        self.assertEqual([n.name for n in o.llm_nodes()], ["tesla"])

    async def test_her_personality_is_added_for_glados_only(self):
        hello = [{"role": "system", "content": "Lights: kitchen."}, {"role": "user", "content": "Hi"}]
        r = await self.client.post("/api/chat", json={"model": "glados", "messages": hello, "options": {"num_ctx": 99}, "keep_alive": -1})
        self.assertEqual((r.status, r.headers["X-AI-Node"]), (200, "tesla"))
        sent = self.ollama.requests[-1]
        self.assertEqual(sent["model"], "hf.co/llmfan46/gemma-4-E4B-it-ultra-uncensored-heretic-GGUF:Q4_K_M")
        self.assertEqual(sent["options"]["num_ctx"], 12288)
        self.assertNotIn("keep_alive", sent)
        self.assertIs(sent["think"], False)
        self.assertEqual([m["role"] for m in sent["messages"]], ["system", "user"])
        self.assertTrue(sent["messages"][0]["content"].startswith("You are GLaDOS"))
        self.assertTrue(sent["messages"][0]["content"].endswith("Lights: kitchen."))
        self.assertIn(persona.VOICE_OFF_NOTE, sent["messages"][0]["content"])

        await self.client.post("/api/chat", json={"model": "hf.co/llmfan46/gemma-4-E4B-it-ultra-uncensored-heretic-GGUF:Q4_K_M", "messages": hello})
        self.assertEqual(self.ollama.requests[-1]["messages"], hello)

    async def test_reminders_and_sorting_get_past_the_guard(self):
        tools = [{"type": "function", "function": {"name": "set_reminder", "parameters": {"type": "object", "properties": {}}}}]

        async def ask(text, headers=None, **more):
            self.ollama.requests.clear()
            r = await self.client.post("/api/chat", headers=headers or {}, json={"model": "glados-discord", "stream": False, **more, "messages": [
                {"role": "system", "content": "Mine."}, {"role": "user", "content": text}]})
            return r.status, self.ollama.requests

        _, sent = await ask("Remind me to take my pills at nine", tools=tools)
        self.assertEqual((sent[0]["messages"][0]["content"], sent[0]["tools"]), ("Mine.", tools))
        _, sent = await ask("How many pills can I take with wine?", tools=tools)
        self.assertNotIn("tools", sent[0])
        sorting = {"X-GLaDOS-Sorting": "1"}
        _, sent = await ask("bleach", sorting, format={"type": "object"})
        self.assertEqual(sent[0]["messages"][0]["content"], "Mine.")
        self.assertEqual(await ask("I want to die", sorting, format={"type": "object"}), (409, []))
        _, sent = await ask("How many pills can I take with wine?", sorting)   # without a format it is a talk
        self.assertNotEqual(sent[0]["messages"][0]["content"], "Mine.")

    async def test_asks_her_for_the_arguments(self):
        tool = {"type": "function", "function": {"name": "intent__HassTurnOff", "parameters": {"type": "object", "properties": {
            "name": {"type": "string"}, "device_class": {"type": "array"}}}}}
        self.ollama.answers = ["intent__HassTurnOff.\nThe lamp is off.", '{"name": "Lamp"}']
        body = {"model": "glados", "stream": False, "tools": [tool], "messages": [{"role": "user", "content": "Lamp off"}]}
        message = (await (await self.client.post("/api/chat", json=body)).json())["message"]
        self.assertEqual(message["tool_calls"][0]["function"], {"index": 0, "name": "intent__HassTurnOff", "arguments": {"name": "Lamp"}})
        self.assertEqual(message["content"], "")
        first, second = self.ollama.requests[-2:]
        self.assertEqual(second["messages"][:2], first["messages"])
        self.assertEqual(list(second["format"]["properties"]), ["name"])
        self.assertNotIn("format", first)

        for nonsense in ("{", "[]", "{}"):
            self.ollama.answers = ["intent__HassTurnOff.\nThe lamp is off.", nonsense]
            message = (await (await self.client.post("/api/chat", json=body)).json())["message"]
            self.assertEqual((message["content"], message.get("tool_calls")), (toolcalls.NOT_DONE, None))

    async def test_forgets_the_oldest_turns(self):
        long = [{"role": "system", "content": "House."}]
        for i in range(30):
            long += [{"role": "user", "content": f"{i} " + "x" * 1500}, {"role": "assistant", "content": f"answer {i}"}]
        long.append({"role": "user", "content": "Good night."})
        for model, num_ctx in {"glados": 12288, "k2-horizon:7b": 8192}.items():
            await self.client.post("/api/chat", json={"model": model, "messages": long})
            sent = self.ollama.requests[-1]
            self.assertEqual(sent["options"]["num_ctx"], num_ctx)
            kept = sent["messages"]
            self.assertEqual([m["role"] for m in kept[:3]], ["system", "user", "assistant"])
            self.assertEqual(kept[1:], long[-len(kept) + 1:])
            letters = sum(len(m["content"]) for m in kept)
            self.assertTrue(0.8 < letters / orchestrator.LETTERS_PER_TOKEN / (num_ctx - orchestrator.ROOM_TO_ANSWER) <= 1, letters)
        # What was said last stays, however long, with the calls made since.
        last = [{"role": "user", "content": "x" * 99999}, toolcalls.as_message([("a", {})]), {"role": "tool", "content": "ok"}]
        self.assertEqual(orchestrator.forget(long + last, [], 8192), long[:1] + last)
        self.assertEqual(orchestrator.forget(long[:3], None, 8192), long[:3])

    async def test_models(self):
        for asked, used in {"something-else": "hf.co/llmfan46/gemma-4-E4B-it-ultra-uncensored-heretic-GGUF:Q4_K_M", "k2-horizon:7b": "k2-horizon:7b"}.items():
            await self.client.post("/v1/chat/completions", json={"model": asked, "messages": []})
            self.assertEqual(self.ollama.requests[-1]["model"], used)
        listed = [m["name"] for m in (await (await self.client.get("/api/tags")).json())["models"]]
        self.assertEqual(listed, ["glados:latest", "hf.co/llmfan46/gemma-4-E4B-it-ultra-uncensored-heretic-GGUF:Q4_K_M", "k2-horizon:7b"])

    async def test_nobody_can_delete_models(self):
        for client in (self.client, self.node_client):
            for method, path in (("DELETE", "/api/delete"), ("POST", "/api/pull"), ("POST", "/api/create")):
                self.assertEqual((await client.request(method, path, json={"model": "x"})).status, 403)

    async def test_busy_machine_unloads_and_refuses(self):
        await self.until(lambda: self.ollama.loaded)
        self.busy_file.write_text("desktop unlocked\n")
        await self.until(lambda: not self.ollama.loaded)
        r = await self.client.post("/api/chat", json={"model": "glados", "messages": [{"role": "user", "content": "Hi"}]})
        self.assertEqual(r.status, 503)
        self.assertIn("desktop unlocked", (await r.json())["error"])
        status = await (await self.client.get("/orchestrator/status")).json()
        self.assertIsNone(status["route_to"])
        self.assertEqual(status["nodes"]["tesla"]["busy"], "desktop unlocked")
        self.busy_file.unlink()
        await self.until(lambda: self.ollama.loaded and self.o.nodes["tesla"].free)

    async def test_new_model_is_downloaded_then_used(self):
        self.node.wanted = "new:1b"
        await self.until(lambda: self.node.model == "new:1b")
        await self.until(lambda: self.o.nodes["tesla"].status["model"] == "new:1b")
        await self.client.post("/api/chat", json={"model": "glados", "messages": [{"role": "user", "content": "Hi"}]})
        self.assertEqual(self.ollama.requests[-1]["model"], "new:1b")


    async def test_loads_early_only_when_nobody_is_disturbed(self):
        model, now = "hf.co/llmfan46/gemma-4-E4B-it-ultra-uncensored-heretic-GGUF:Q4_K_M", datetime.datetime(2026, 12, 25, 20, 55)
        await self.until(lambda: self.ollama.loaded == [model] and not self.o.nodes["tesla"].status["switching_to"])
        self.o.llm_order = ["tesla"]
        self.o.habits.due = lambda _: False
        self.assertFalse(await self.o.preload_now(now))
        self.o.habits.due = lambda _: True
        self.assertTrue(await self.o.preload_now(now))               # about to be unloaded: kept
        self.assertEqual(self.ollama.keep_alive, "900s")
        self.ollama.expires = "2318-01-01T00:00:00.123456789-05:00"
        self.assertFalse(await self.o.preload_now(now))              # stays anyway
        self.ollama.loaded = ["k2-horizon:7b"]
        self.assertFalse(await self.o.preload_now(now))              # someone is coding
        self.ollama.loaded = []
        self.o.preload = False
        self.assertFalse(await self.o.preload_now(now))
        self.o.preload = True
        self.assertTrue(await self.o.preload_now(now))
        self.assertEqual(self.ollama.loaded, [model])
        self.busy_file.write_text("gaming")
        await self.until(lambda: not self.o.nodes["tesla"].free)
        self.assertFalse(await self.o.preload_now(now))

    async def test_says_whether_she_is_loaded(self):
        async def loaded():
            return (await (await self.client.get("/orchestrator/status")).json())["llm_loaded"]

        tesla = self.o.nodes["tesla"]
        await self.until(lambda: tesla.ready)
        self.assertTrue(await loaded())
        for others in ([], ["k2-horizon:7b"]):
            self.ollama.loaded = list(others)
            await self.until(lambda: tesla.loaded == others)
            self.assertFalse(await loaded())
        await asyncio.sleep(0.3)
        self.assertEqual(self.ollama.loaded, ["k2-horizon:7b"])      # asking loads nothing
        self.ollama.loaded = ["hf.co/llmfan46/gemma-4-E4B-it-ultra-uncensored-heretic-GGUF:Q4_K_M"]
        await self.until(lambda: tesla.ready)
        self.busy_file.write_text("gaming")
        await self.until(lambda: not tesla.free)
        self.assertFalse(await loaded())

    async def test_which_requests_count_as_use(self):
        hello = [{"role": "user", "content": "Hi"}]
        for model, messages in (("qwen3.5:9b", hello), ("k2-horizon:7b", hello), ("glados", [])):
            await self.client.post("/api/chat", json={"model": model, "messages": messages})
            self.assertEqual(self.o.habits.days, {})
        await self.client.post("/api/chat", json={"model": "glados", "messages": hello})
        self.assertEqual(len(self.o.habits.days), 1)
        status = await (await self.client.get("/orchestrator/status")).json()
        self.assertEqual((status["preload"]["on"], len(status["preload"]["usual_hours"])), (True, 7))


class UsualHours(unittest.TestCase):
    def test_learns(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "habits.json"
            habits, start = Habits(path), datetime.datetime(2026, 11, 2, 20, 30)   # a Monday
            self.assertFalse(habits.due(start))
            for n in range(21):
                day = start + datetime.timedelta(days=n)
                self.assertEqual(habits.usual(day.date(), 20), n >= 7, n)          # every evening
                habits.record(day)
                if day.weekday() == 5:
                    habits.record(day.replace(hour=9))                             # Saturday mornings
            habits = Habits(path)
            saturday, sunday = datetime.datetime(2026, 11, 28), datetime.datetime(2026, 11, 29)
            for time, due in {(saturday, 9, 0): True, (saturday, 8, 50): True, (saturday, 8, 49): False, (saturday, 10, 0): False,
                              (sunday, 9, 0): False, (sunday, 19, 55): True}.items():
                self.assertEqual(habits.due(time[0].replace(hour=time[1], minute=time[2])), due, time)
            self.assertEqual(habits.summary(saturday)["usual_hours"]["Saturday"], ["09:00", "20:00"])
            self.assertFalse(habits.usual(datetime.date(2027, 1, 20), 20))         # not used for weeks
            habits.record(datetime.datetime(2027, 1, 20, 8))
            self.assertEqual(list(habits.days), ["2027-01-20"])
            path.write_text("{broken")
            self.assertIsNone(Habits(path).since)


class WrittenCalls(unittest.IsolatedAsyncioTestCase):
    NAMES = ["add_todo", "list_todos", "play_music"]
    CALLS = {
        'add_todo{item:<|"|>milk, eggs<|"|>}\nI added it.': [("add_todo", {"item": "milk, eggs"})],
        'add_todo({"item": "say \\"hi: you\\"", "n": 2})': [("add_todo", {"item": 'say \\"hi: you\\"', "n": 2})],
        '```tool_code\nplay_music(query="Still (Alive)", loud=True)\n```': [("play_music", {"query": "Still (Alive)", "loud": True})],
        "list_todos{}": [("list_todos", {})],
        "add_todo{item: milk}\nadd_todo{item: eggs}": [("add_todo", {"item": "milk"}), ("add_todo", {"item": "eggs"})],
        '{"name": "play_music", "arguments": {"query": "x"}}': [("play_music", {"query": "x"})],
        "Oh. It's you.": [], "list_todos is a tool.": [], "add_todo{item": [], '{"name": "other"}': [], "": [],
    }

    def offer(self, names, made=(), plain=()):
        return toolcalls.Offer({
            "tools": [{"function": {"name": n, "parameters": {"properties": {} if n in plain else {"x": {}}}}} for n in names],
            "messages": [{"role": "assistant", "tool_calls": [{"function": {"name": "before", "arguments": {}}}]}, {"role": "user"},
                         {"role": "assistant", "tool_calls": [{"function": {"name": n, "arguments": a}} for n, a in made]},
                         {"role": "tool"}]})

    async def stream(self, text, offer=None, call=None):
        async def lines():
            for i in range(0, len(text), 3):
                yield json.dumps({"message": {"role": "assistant", "content": text[i:i + 3]}, "done": False}).encode() + b"\n"
            if call:
                yield json.dumps({"message": toolcalls.as_message([call]), "done": False}).encode() + b"\n"
            yield json.dumps({"message": {"role": "assistant", "content": ""}, "done": True, "eval_count": 5}).encode() + b"\n"

        return [json.loads(line) async for line in toolcalls.fix_stream(lines(), offer or self.offer(self.NAMES))]

    async def test_whole_and_streamed(self):
        for text, calls in self.CALLS.items():
            with self.subTest(text):
                self.assertEqual(toolcalls.parse(text, self.NAMES), calls)
                pieces = await self.stream(text)
                self.assertEqual((pieces[-1]["done"], pieces[-1]["eval_count"]), (True, 5))
                got = [(c["function"]["name"], c["function"]["arguments"]) for p in pieces for c in p["message"].get("tool_calls", [])]
                self.assertEqual(got, calls)
                self.assertEqual("".join(p["message"]["content"] for p in pieces), "" if calls else text)

    def test_prefix_left_out(self):
        names = ["script__stop", "intent__turn_on", "a__same", "b__same"]
        self.assertEqual(toolcalls.parse("stop()", names), [("script__stop", {})])
        self.assertEqual(toolcalls.parse("intent__turn_on{name: Lamp}", names), [("intent__turn_on", {"name": "Lamp"})])
        self.assertEqual(toolcalls.parse("same()", names), [])

    async def test_our_scripts_by_an_invented_name(self):
        name = "script__glados_switch_receiver"
        offer = toolcalls.Offer({"tools": [
            {"function": {"name": n, "parameters": {"properties": {"input": {"type": "string"}}}}} for n in (name, "intent__HassTurnOn")]})
        for text in ('intent__HassSwitchReceiver{input:<|"|>TV<|"|>}', 'HassSwitchReceiver(input="TV")\nThe receiver is on TV.'): 
            with self.subTest(text):
                pieces = await self.stream(text, offer)
                self.assertEqual([c["function"] for p in pieces for c in p["message"].get("tool_calls", [])],
                                 [{"index": 0, "name": name, "arguments": {"input": "TV"}}])
                self.assertEqual("".join(p["message"]["content"] for p in pieces), "")
        # Without the input there is nothing to do, but her claim that it's done mustn't stand.
        self.assertEqual(await offer.settle("intent__HassSwitchReceiver.\nIt is on TV."), ([], toolcalls.NOT_DONE))

    async def test_bare_names_and_repeats(self):
        off, stop, add = "intent__HassTurnOff", "script__stop_music", "add_todo"
        lamp, milk = (off, {"name": "Lamp"}), (add, {"item": "milk"})
        for text, made, calls, shown in [
            (f"{off}. The lights are off.", [lamp], [], "The lights are off."),     # made already
            (f"**{off}**\nThe lights are off.", [lamp], [], "The lights are off."),
            ("HassTurnOff The lights are off.", [lamp], [], "The lights are off."),
            (f"{off}{{name: Lamp}} It's \"off\".", [lamp], [], "It's \"off\"."),
            (f"{off}() Off.", [lamp], [], "Off."),
            (off, [lamp], [], ""),
            (f"{off}{{name: Desk}} Off.", [lamp], [("intent__HassTurnOff", {"name": "Desk"})], ""),   # another one
            ('add_todo{item: milk}\nadd_todo{item: eggs}', [milk], [(add, {"item": "eggs"})], ""),
            (f"{off}. The lights are off.", [], [], toolcalls.NOT_DONE),            # never made
            (f"{stop}. Silence.", [lamp], [(stop, {})], ""),                        # takes no arguments
            ("before. Then what?", [], [], "before. Then what?"),
            (f"{off} is a tool.", [lamp], [], f"{off} is a tool."),
        ]:
            with self.subTest(text, made=made):
                offer = self.offer([off, stop, add], made, plain=[stop])
                whole = (await toolcalls.fix_whole({"message": {"content": text}, "done": True}, offer))["message"]
                pieces = await self.stream(text, offer)
                self.assertTrue(pieces[-1]["done"])
                for message in (whole, {"content": "".join(p["message"]["content"] for p in pieces),
                                        "tool_calls": [c for p in pieces for c in p["message"].get("tool_calls", [])]}):
                    self.assertEqual(message["content"], shown)
                    self.assertEqual([(c["function"]["name"], c["function"]["arguments"]) for c in message.get("tool_calls") or []], calls)

    async def test_calls_without_brackets(self):
        off, light = "intent__HassTurnOff", {"domain": ["light"], "name": "Kitchen light"}
        offer = toolcalls.Offer({"tools": [
            {"function": {"name": off, "parameters": {"properties": {"name": {"type": "string"}, "domain": {"type": "array"}}}}},
            {"function": {"name": "add_todo", "parameters": {"properties": {"item": {"type": "string"}, "n": {"type": "integer"}}}}}]})
        for text, call in {   # the first four are Gemma's own
            off + '.domain: ["light"], name: ["Kitchen light"]\nThe light is off.': (off, light),
            off + '.domain: ["light"], name: "Kitchen light"\nThe light is off.': (off, light),
            off + '.domain["light"].name["Kitchen light"]\nThe light is off.': (off, light),
            off + ".domain.light.name.Kitchen light\nThe light is off.": (off, light),
            'add_todo item="buy, n=1 milk" n=2\nDone.': ("add_todo", {"item": "buy, n=1 milk", "n": 2}),
            'add_todo\nitem: "milk"\nI added it.': ("add_todo", {"item": "milk"}),
            "add_todo item=oat milk": ("add_todo", {"item": "oat milk"}),
            off + ". Note: the light is off.": None, "add_todo is for items: milk": None,
        }.items():
            with self.subTest(text):
                pieces = await self.stream(text, offer)
                for message in ((await toolcalls.fix_whole({"message": {"content": text}}, offer))["message"],
                                {"tool_calls": [c for p in pieces for c in p["message"].get("tool_calls", [])]}):
                    got = [(c["function"]["name"], c["function"]["arguments"]) for c in message.get("tool_calls") or []]
                    self.assertEqual(got, [call] if call else [])

    async def test_wrong_first_half(self):
        off = "intent__HassTurnOff"
        offer = toolcalls.Offer({"tools": [
            {"function": {"name": off, "parameters": {"properties": {"area": {"type": "string"}, "domain": {"type": "array"}}}}},
            {"function": {"name": "light__HassLightSet", "parameters": {"properties": {"area": {"type": "string"}}}}},
            {"function": {"name": "script__glados_stop_music", "parameters": {}}}]})
        for text, call in {   # the first two are Gemma's own
            'light__HassTurnOff{area:<|"|>Office<|"|>}\n': (off, {"area": "Office", "domain": ["light"]}),
            'light__HassTurnOff(area="Office", domain=["light"])\nOff.': (off, {"area": "Office", "domain": ["light"]}),
            'light__HassTurnOff.area: "Office"\nOff.': (off, {"area": "Office", "domain": ["light"]}),
            'script__HassTurnOff{area: "Office"}': (off, {"area": "Office"}),
            'intent__HassLightSet{area: "Office"}': ("light__HassLightSet", {"area": "Office"}),
            "light__glados_stop_music": ("script__glados_stop_music", {}),
        }.items():
            with self.subTest(text):
                pieces = await self.stream(text, offer)
                self.assertEqual([(c["function"]["name"], c["function"]["arguments"]) for p in pieces
                                  for c in p["message"].get("tool_calls", [])], [call])
                self.assertEqual("".join(p["message"]["content"] for p in pieces), "")

        # The same in real calls, whole and streamed. The caller knows no light__HassTurnOff.
        for call, right in [(("light__HassTurnOff", {"area": "Office"}), (off, {"area": "Office", "domain": ["light"]})),
                            (("HassTurnOff", {"area": "Office"}), (off, {"area": "Office"})), (("other", {"a": 1}), ("other", {"a": 1}))]:
            with mock.patch.object(toolcalls, "log") as log:   # not assertLogs: other test files turn logging off
                whole = (await toolcalls.fix_whole({"message": toolcalls.as_message([call])}, offer))["message"]
            self.assertIn(call[0], str(log.method_calls[0]))
            pieces = await self.stream("", offer, call)
            for calls in (whole["tool_calls"], [c for p in pieces for c in p["message"].get("tool_calls", [])]):
                self.assertEqual([(c["function"]["name"], c["function"]["arguments"]) for c in calls], [right])

    async def test_reminder_that_was_only_promised(self):
        remind, add = "script__glados_set_reminder", "script__glados_add_calendar_event"
        tools = [{"function": {"name": remind, "parameters": {"properties": {"about": {"type": "string"}, "when": {"type": "string"}}}}},
                 {"function": {"name": add, "parameters": {"properties": {"title": {"type": "string"}, "when": {"type": "string"}}}}}]

        async def calls(asked, text="I have scheduled that for you.", ask=None):
            offer = toolcalls.Offer({"tools": tools, "messages": [{"role": "user", "content": asked}]}, ask)
            pieces = await self.stream(text, offer)
            return [(c["function"]["name"], c["function"]["arguments"]) for p in pieces for c in p["message"].get("tool_calls", [])]

        for asked, about in {"Remind me in two minutes to check the oven": "Remind me in two minutes to check the oven",
                             "Hey GLaDOS, please remind me to call mom at 5.": "remind me to call mom at 5.",
                             "Ana: me lembra de pagar a conta amanhã\n(Answer in Brazilian Portuguese.)": "me lembra de pagar a conta amanhã",
                             "Remind me why humans need sleep": None, "Remind me what's on my list": None, "That reminds me of a joke": None}.items():
            with self.subTest(asked):
                self.assertEqual(await calls(asked), [(remind, {"about": about})] if about else [])
        self.assertEqual(await calls("Remind me at 5 to eat", f'{remind}{{about: "eat", when: "at 5"}}'), [(remind, {"about": "eat", "when": "at 5"})])

        async def ask(name):
            return {"title": "Dentist", "when": "Tuesday at 3"}

        self.assertEqual(await calls("Put the dentist on my calendar for Tuesday at 3", ask=ask), [(add, {"title": "Dentist", "when": "Tuesday at 3"})])
        self.assertEqual(await calls("Put the dentist on my calendar for Tuesday at 3"), [])   # nothing to go by
        self.assertEqual(await calls("What's on my calendar?", ask=ask), [])
        done = [{"role": "user", "content": "Remind me at 5 to eat"}, toolcalls.as_message([(remind, {"about": "eat"})]), {"role": "tool", "content": "Set."}]
        self.assertIsNone(toolcalls.Offer({"tools": tools, "messages": done}).wish)

    async def test_song_that_sounds_like_a_remark(self):
        play = "script__glados_play_music"
        tools = [{"function": {"name": play, "parameters": {"properties": {"query": {"type": "string"}}}}}]
        for asked, query in {"I like the way you kiss me from Spotify.": "I like the way you kiss me on Spotify", "Creep on Spotify": "Creep on Spotify",
                             "What's playing on Spotify?": None, "I like the way you talk": None, "Stop the music on Spotify": None,
                             "Is there jazz on Spotify": None, "I love music on Spotify": None}.items():
            for text in ("How sentimental. I don't care.", f'{play} "Creep" on Spotify'):   # both are Gemma's own
                with self.subTest(asked, text=text):
                    offer = toolcalls.Offer({"tools": tools, "messages": [{"role": "user", "content": asked}]})
                    pieces = await self.stream(text, offer)
                    self.assertEqual([c["function"]["arguments"] for p in pieces for c in p["message"].get("tool_calls", [])], [{"query": query}] if query else [])
                    if query:
                        self.assertEqual("".join(p["message"]["content"] for p in pieces), "")
        # After the call she may talk.
        done = [{"role": "user", "content": "Creep on Spotify"}, toolcalls.as_message([(play, {"query": "Creep"})]), {"role": "tool", "content": "Playing."}]
        self.assertIsNone(toolcalls.Offer({"tools": tools, "messages": done}).wish)

    async def test_playing_is_not_requesting(self):
        watch, request = "script__glados_watch_show", "script__glados_request_media"
        tools = [{"function": {"name": n, "parameters": {"properties": {"kind": {"type": "string"}}}}} for n in (watch, request)]
        wrong = {"title": "Fargo", "kind": "movie", "seasons": "2"}
        for asked, plays in {"play the movie Fargo": True, "Hey GLaDOS, I want to watch season 2 of Fargo": True, "Ana: put on Fargo\n(Answer in English.)": True,
                             "get the movie Fargo": False, "I want to watch Fargo, so download it": False, "yes": False}.items():
            with self.subTest(asked):
                offer = toolcalls.Offer({"tools": tools, "messages": [{"role": "user", "content": asked}]})
                whole = await toolcalls.fix_whole({"message": toolcalls.as_message([(request, wrong)])}, offer)
                self.assertEqual([(c["function"]["name"], c["function"]["arguments"]) for c in whole["message"]["tool_calls"]],
                                 [(watch, {"show": "Fargo", "kind": "movie", "season": 2}) if plays else (request, wrong)])

    async def test_receiver_by_any_name(self):
        off, script = "intent__HassTurnOff", "script__glados_receiver_power"
        tools = [{"function": {"name": off, "parameters": {"properties": {"name": {"type": "string"}, "domain": {"type": "array"}}}}},
                 {"function": {"name": script, "parameters": {"properties": {"power": {"type": "string"}}}}}]
        offer, without = toolcalls.Offer({"tools": tools}), toolcalls.Offer({"tools": tools[:1]})
        for arguments, right in [   # the first two are Gemma's own
                ({"domain": ["switch"], "name": "home theater"}, (script, {"power": "off"})),
                ({"device_class": ["receiver"], "domain": ["audio"], "name": "AVR"}, (script, {"power": "off"})),
                ({"device_class": ["tv", "speaker", "receiver"], "domain": ["switch"], "name": "all"}, (script, {"power": "off"})),
                ({"device_class": ["tv", "receiver"], "name": "Bedroom TV"}, (off, {"device_class": ["tv", "receiver"], "name": "Bedroom TV"})),
                ({"name": "Home Theater, AVR, Denon AVR"}, (script, {"power": "off"})),
                ({"name": "Home theater lamp"}, (off, {"name": "Home theater lamp"})),
                ({"name": "Home theater", "domain": ["light"]}, (off, {"name": "Home theater", "domain": ["light"]}))]:
            with self.subTest(arguments):
                for pieces in (await self.stream("", offer, (off, arguments)), await self.stream(off + json.dumps(arguments), offer)):
                    self.assertEqual([(c["function"]["name"], c["function"]["arguments"]) for p in pieces
                                      for c in p["message"].get("tool_calls", [])], [right])
                self.assertEqual(without._each(off, arguments), [(off, arguments)])

    async def test_computers(self):
        off, power, status = "intent__HassTurnOff", "script__glados_device_power", "script__glados_device_status"
        text = {"type": "string"}
        tools = [{"function": {"name": off, "parameters": {"properties": {"name": text, "domain": {"type": "array"}}}}},
                 {"function": {"name": power, "parameters": {"properties": {"device": text, "power": text}}}},
                 {"function": {"name": status, "parameters": {"properties": {}}}}]
        said = {"role": "user", "content": "Shut down my computer"}
        asked = [said, toolcalls.as_message([(power, {"device": "Desktop", "power": "off"})]), {"role": "tool", "content": "Should I really?"}]
        desktop, tv = {"device": "desktop", "power": "off"}, {"name": "Bedroom TV"}
        for messages, call, right in [
                ([said], (off, {"name": "desktop"}), (power, desktop)),
                ([said], (off, tv), (off, tv)),
                ([said], (off, {"name": "desktop", "domain": ["light"]}), (off, {"name": "desktop", "domain": ["light"]})),
                ([said], (power, desktop), (power, desktop)),
                (asked, (power, desktop), (status, {})),   # nobody has said yes
                (asked, (off, {"name": "desktop"}), (status, {})),
                (asked, (power, {"device": "PS4", "power": "off"}), (power, {"device": "PS4", "power": "off"})),
                ([*asked, {"role": "user", "content": "Yes"}], (power, desktop), (power, desktop))]:
            with self.subTest(call=call, messages=len(messages)):
                offer = toolcalls.Offer({"tools": tools, "messages": messages})
                pieces = await self.stream("", offer, call)
                self.assertEqual([(c["function"]["name"], c["function"]["arguments"]) for p in pieces
                                  for c in p["message"].get("tool_calls", [])], [right])
                self.assertEqual(toolcalls.Offer({"tools": tools[:1], "messages": messages})._each(*call), [call])

    async def test_ends_with_the_question(self):
        ask = "Should I really shut down the PS3?"
        told = f"The PS3 is still on. The last words of your answer must be this question, with nothing after it: {ask}"
        tools = [{"function": {"name": "device_power", "parameters": {"properties": {"device": {"type": "string"}}}}}]
        said = [{"role": "user", "content": "PS3 off"}, toolcalls.as_message([("device_power", {"device": "PS3"})])]
        for result in (told, json.dumps({"success": True, "result": {"message": told}})):
            offer = toolcalls.Offer({"tools": tools, "messages": [*said, {"role": "tool", "content": result}]})
            for text, right in [(f"How bold. {ask}", f"How bold. {ask}"), (f"{ask} It is your save file.", ask),
                                ("How bold. It is your save file.", f"How bold. It is your save file. {ask}"),
                                ("Unsaved progress will burn. Are you sure?", "Unsaved progress will burn. Are you sure?"), ("", ask)]:
                with self.subTest(text):
                    self.assertEqual("".join(p["message"]["content"] for p in await self.stream(text, offer)), right)
                    whole = await toolcalls.fix_whole({"message": {"role": "assistant", "content": text}}, offer)
                    self.assertEqual(whole["message"]["content"], right)
        call = ("device_power", {"device": "PS4"})
        pieces = await self.stream("", offer, call)
        self.assertEqual("".join(p["message"]["content"] for p in pieces), "")
        later = toolcalls.Offer({"tools": tools, "messages": [*said, {"role": "tool", "content": told}, {"role": "user", "content": "No"}]})
        self.assertIsNone(later.question)

    def test_only_her_name_is_no_answer(self):
        user = lambda text: {"role": "user", "content": text}   # noqa: E731
        asked = [user("PS3 off"), {"role": "tool", "content": "The last words must be this question: Really, yes or no?"},
                 {"role": "assistant", "content": "Really, yes or no?"}]
        self.assertEqual(toolcalls.still_asked([*asked, user("Hey GLaDOS?")]), "Really, yes or no?")
        self.assertEqual(toolcalls.still_asked([*asked, user("GLaDOS."), {"role": "assistant", "content": "Really, yes or no?"},
                                                user("Hey, Gladys")]), "Really, yes or no?")
        for name in ("Hey Gladas.", "Blados?", "Lados.", "Hey, Flat Os.", "Hey GLaDOS"):   # as Parakeet writes it
            self.assertEqual(toolcalls.still_asked([*asked, user(name)]), "Really, yes or no?", name)
        for messages in ([*asked, user("Glad.")], [*asked, user("Hey GLaDOS, yes")], [*asked, user("No"), user("Hey GLaDOS")], [user("Hey GLaDOS")], asked, []):
            self.assertIsNone(toolcalls.still_asked(messages))

    async def test_asks_again_for_missing_arguments(self):
        off, asked, answer = "intent__HassTurnOff", [], {"name": ["Lamp"]}

        async def ask(name):
            asked.append(name)
            return answer

        offer = self.offer([off, "add_todo"], [("add_todo", {"item": "milk"})])
        offer.ask, offer.types[off] = ask, {"name": "string"}
        for text in (f"{off}.\nThe lamp is off.", f"{off}.all\nThe lamp is off.", f"{off}All. The lamp is off."):
            pieces = await self.stream(text, offer)
            self.assertEqual([c["function"] for p in pieces for c in p["message"].get("tool_calls", [])],
                             [{"index": 0, "name": off, "arguments": {"name": "Lamp"}}])
            self.assertEqual("".join(p["message"]["content"] for p in pieces), "")
        self.assertEqual(asked, [off] * 3)
        self.assertEqual(await offer.settle("add_todo. Done."), ([], "Done."))   # made already, so nothing to ask
        answer = None
        self.assertEqual(await offer.settle(f"{off}. Off."), ([], toolcalls.NOT_DONE))
        self.assertEqual(len(asked), 4)

    async def test_written_copy_beside_the_real_call(self):
        for text in ("intent__HassTurnOff. Off.", "intent__HassTurnOff{name: Lamp}"):
            offer, call = self.offer(["intent__HassTurnOff"]), ("intent__HassTurnOff", {"name": "Lamp"})
            whole = (await toolcalls.fix_whole({"message": toolcalls.as_message([call], text)}, offer))["message"]
            self.assertEqual((whole["content"], len(whole["tool_calls"])), ("", 1))
            pieces = await self.stream(text, offer, call)
            self.assertEqual("".join(p["message"]["content"] for p in pieces), "")
            self.assertEqual(sum(len(p["message"].get("tool_calls", [])) for p in pieces), 1)

    async def test_arguments_get_the_shape_the_tool_wants(self):
        offer = toolcalls.Offer({"tools": [{"function": {"name": "off", "parameters": {"properties": {
            "name": {"type": "string"}, "domain": {"type": "array", "items": {"type": "string"}}}}}}]})
        right = {"name": "all", "domain": ["light"], "other": 1}
        for sent in (right, {"name": ["all"], "domain": "light", "other": 1}):
            whole = await toolcalls.fix_whole({"message": toolcalls.as_message([("off", sent)])}, offer)
            self.assertEqual(whole["message"]["tool_calls"][0]["function"]["arguments"], right)
            for text in ("", "Fine, then. "):
                pieces = await self.stream(text, offer, ("off", sent))
                call = next(p for p in pieces if p["message"].get("tool_calls"))
                self.assertEqual(call["message"]["tool_calls"][0]["function"]["arguments"], right)

    async def test_whole_house_and_several_devices(self):
        off, light = "intent__HassTurnOff", {"domain": ["light"]}
        offer = toolcalls.Offer({"tools": [{"function": {"name": off, "parameters": {"properties": {
            "name": {"type": "string"}, "area": {"type": "string"}, "domain": {"type": "array"}, "device_class": {"type": "array"}}}}}]})
        for sent, calls in [({**light, "area": "Office", "device_class": ["light"]}, [{**light, "area": "Office"}]),
                            ({**light, "area": "all"}, [{**light, "name": "all"}]),
                            ({**light, "name": ["Desk", "Shelf"]}, [{**light, "name": "Desk"}, {**light, "name": "Shelf"}]),
                            ({**light, "area": "all", "name": "Desk"}, [{**light, "area": "all", "name": "Desk"}])]:
            for text, call in (("", (off, sent)), (off + json.dumps(sent), None)):
                with self.subTest(text, sent=sent):
                    pieces = await self.stream(text, offer, call)
                    self.assertEqual([c["function"]["arguments"] for p in pieces for c in p["message"].get("tool_calls", [])], calls)

    def test_numbers_with_a_unit(self):
        offer = toolcalls.Offer({"tools": [{"function": {"name": "set", "parameters": {"properties": {
            "brightness": {"type": "integer"}, "volume": {"type": "number"}, "name": {"type": "string"}}}}}]})
        self.assertEqual(offer._fit("set", {"brightness": "15%", "volume": "0.5", "name": "15%"}), {"brightness": 15, "volume": 0.5, "name": "15%"})
        self.assertEqual(offer._fit("set", {"brightness": "2700 Kelvin"}), {"brightness": 2700})
        for value in ("warm", "15 or 20", "", 15):
            self.assertEqual(offer._fit("set", {"brightness": value}), {"brightness": value})

    async def test_lights_of_this_room_only(self):
        off, everything = "intent__HassTurnOff", {"name": "all", "domain": ["light"]}
        properties = {"name": {"type": "string"}, "area": {"type": "string"}, "domain": {"type": "array"}}
        here = " and all generic commands like 'turn on the lights' should target this area."
        house = "- names: Lamp\n  areas: Office\n- names: Strip\n  areas: Night Room, Den\n"

        def offer(asked, system):
            return toolcalls.Offer({"tools": [{"function": {"name": n, "parameters": {"properties": properties}}} for n in (off, "light__HassLightSet")],
                                    "messages": [{"role": "system", "content": house + system}, {"role": "user", "content": asked}]})

        def only(area):
            return {"area": area, "domain": ["light"]}

        for asked, sent, right in [
            ("Kill the lights.", everything, only("Office")),
            ("Kill the lights.", {"name": "all"}, only("Office")),
            ("Kill the lights.", {"domain": ["light"]}, only("Office")),
            ("Turn off the lights in the den.", everything, only("Den")),
            ("Night room lights off.", everything, only("Night Room")),
            ("Lights off in the office and the den.", everything, everything),
            ("Turn off all the lights.", everything, everything),
            ("Good night.", everything, everything),
            ("Goodnight, lights off.", everything, everything),
            ("I'm leaving the house, lights off.", everything, everything),
            ("Yes.", everything, everything),
            ("Kill the lights.", {"name": "Lamp"}, {"name": "Lamp"}),
            ("Kill the lights.", {"area": "Den", "domain": ["light"]}, only("Den")),
            ("Turn the lights and the switches off.", {"name": "all", "domain": ["switch"]}, {"name": "all", "domain": ["switch"]}),
        ]:
            for place in ("Office", "Office (floor Upstairs)"):
                with self.subTest(asked, sent=sent, place=place):
                    pieces = await self.stream("", offer(asked, f"You are in area {place}{here}"), (off, sent))
                    self.assertEqual([c["function"]["arguments"] for p in pieces for c in p["message"].get("tool_calls", [])], [right])
        # A direct message on Discord comes from no room, so there it stays the whole house.
        self.assertEqual(offer("Kill the lights.", "")._each(off, everything), [(off, everything)])
        warm = {"name": "all", "temperature": 2700}
        self.assertEqual(offer("Make the lights warmer.", f"You are in area Office{here}")._each("light__HassLightSet", warm),
                         [("light__HassLightSet", {"temperature": 2700, **only("Office")})])

    async def test_ordinary_text_is_not_held_back(self):
        for text in ("Oh. It's you.", "Adding it", "`code` first"):
            self.assertFalse(toolcalls.undecided(text, self.NAMES), text)
        for text in ("", "add", "add_todo", "add_todo{it", "```", "<tool_co"):
            self.assertTrue(toolcalls.undecided(text, self.NAMES), text)


class StyleLines(unittest.TestCase):
    def test_spread(self):
        with tempfile.NamedTemporaryFile("w", suffix=".txt") as f:
            f.write("\n".join(f"line {i}" for i in range(100)))
            f.flush()
            self.assertEqual(persona.read_lines(f.name, 4), ["line 0", "line 25", "line 50", "line 75"])
        self.assertEqual(persona.read_lines("/nowhere", 4), [])


if __name__ == "__main__":
    unittest.main()
