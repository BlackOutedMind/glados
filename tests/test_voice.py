"""Run with: python3 -m unittest discover tests

The bridge tests need voice/requirements-bridge.txt installed and are skipped without it.
"""

import importlib.util
import io
import json
import sys
import unittest
import wave
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "voice"))
from speech_text import MAX_CHARS, clean, sentences  # noqa: E402

spec = importlib.util.spec_from_file_location("apply", ROOT / "openwebui" / "apply.py")
apply = importlib.util.module_from_spec(spec)
spec.loader.exec_module(apply)

try:
    import bridge
    from aiohttp import FormData
    from aiohttp.test_utils import TestClient, TestServer
    from wyoming.asr import Transcript
    from wyoming.audio import AudioChunk, AudioStart, AudioStop
    from wyoming.error import Error
    from wyoming.server import AsyncEventHandler, AsyncServer
    from wyoming.tts import Synthesize
except ImportError:
    bridge = None


class SpeechText(unittest.TestCase):
    def test_clean(self):
        for text, spoken in {
            "**Oh.** It's _you_.": "Oh. It's you.",
            "See [the docs](http://x.y/z) now": "See the docs now",
            "Before ```rm -rf /``` after": "Before after",
            "- one\n- two": "one\ntwo",
            "It is 21°C at 98%.": "It is 21 degrees Celsius at 98 percent.",
            "At 8:05, 8:45 and 9:00": "At 8 oh 5, 8 45 and 9 o'clock",
            "Host 192.168.1.90": "Host 192 dot 168 dot 1 dot 90",
            "Café 😀 olá": "Cafe ola",
            "I am GLaDOS.": "I am Glad oss.",
            "3.5 is a number": "3.5 is a number",
        }.items():
            with self.subTest(text):
                self.assertEqual(clean(text), spoken)

    def test_sentences(self):
        self.assertEqual(sentences("Oh. It's you!\nHello"), ["Oh.", "It's you!", "Hello"])
        self.assertEqual(sentences("... 😀 !"), [])
        long = sentences("word " * 200)
        self.assertTrue(all(0 < len(p) <= MAX_CHARS for p in long))
        self.assertEqual(" ".join(long).split(), ["word"] * 200)
        self.assertEqual("".join(sentences("x" * 1000)), "x" * 1000)


class OpenWebuiVoice(unittest.TestCase):
    def test_keeps_other_settings_but_not_the_old_key(self):
        voice = {"bridge_url": "http://b/v1/", "tts": {"ENGINE": "openai"}, "stt": {"ENGINE": "openai"}}
        current = {
            "tts": {"ENGINE": "azure", "OPENAI_API_KEY": "secret", "OPENAI_PARAMS": {"speed": 2}, "API_KEY": "kept"},
            "stt": {"WHISPER_MODEL": "base"},
        }
        audio = apply.build_audio(voice, current)
        self.assertEqual(audio["tts"]["OPENAI_API_BASE_URL"], "http://b/v1")
        self.assertEqual(audio["tts"]["ENGINE"], "openai")
        self.assertEqual(audio["tts"]["API_KEY"], "kept")
        self.assertEqual(audio["tts"]["OPENAI_PARAMS"], {})
        self.assertEqual(audio["stt"]["WHISPER_MODEL"], "base")
        self.assertNotIn("secret", json.dumps(audio))


@unittest.skipUnless(bridge, "bridge dependencies not installed")
class Bridge(unittest.IsolatedAsyncioTestCase):
    async def node(self, busy=False):
        """A stand-in voice node that says 0.1s of silence and hears how many bytes it got."""

        class Handler(AsyncEventHandler):
            heard = 0

            async def handle_event(self, event):
                if busy:
                    await self.write_event(Error(text="This machine is busy: gaming", code="busy").event())
                    return False
                if Synthesize.is_type(event.type):
                    await self.write_event(AudioStart(rate=44100, width=2, channels=1).event())
                    await self.write_event(AudioChunk(rate=44100, width=2, channels=1, audio=b"\0\0" * 4410).event())
                    await self.write_event(AudioStop().event())
                elif AudioChunk.is_type(event.type):
                    self.heard += len(AudioChunk.from_event(event).audio)
                elif AudioStop.is_type(event.type):
                    await self.write_event(Transcript(text=str(self.heard)).event())
                return True

        server = AsyncServer.from_uri("tcp://127.0.0.1:0")
        await server.start(Handler)
        self.addAsyncCleanup(server.stop)
        return "127.0.0.1:%d" % server._server.sockets[0].getsockname()[1]

    async def client(self, nodes):
        client = TestClient(TestServer(bridge.make_app(nodes, nodes, timeout=5)))
        await client.start_server()
        self.addAsyncCleanup(client.close)
        return client

    async def test_skips_dead_and_busy_nodes(self):
        client = await self.client(f"127.0.0.1:1,{await self.node(busy=True)},{await self.node()}")
        response = await client.post("/v1/audio/speech", json={"input": "Hello."})
        self.assertEqual(response.status, 200)
        with wave.open(io.BytesIO(await response.read())) as w:
            self.assertEqual((w.getframerate(), w.getnframes()), (44100, 4410))

    async def test_says_why_when_nobody_answers(self):
        client = await self.client(await self.node(busy=True))
        response = await client.post("/v1/audio/speech", json={"input": "Hello."})
        self.assertEqual(response.status, 502)
        self.assertIn("gaming", (await response.json())["error"]["message"])

    async def test_transcription_resamples_to_16k_mono(self):
        client = await self.client(await self.node())
        out = io.BytesIO()
        with wave.open(out, "wb") as w:
            w.setnchannels(2)
            w.setsampwidth(2)
            w.setframerate(48000)
            w.writeframes(b"\0" * 4 * 48000)
        form = FormData()
        form.add_field("model", "glados")
        form.add_field("file", out.getvalue(), filename="a.wav")
        response = await client.post("/v1/audio/transcriptions", data=form)
        self.assertAlmostEqual(int((await response.json())["text"]), 32000, delta=100)

    async def test_bad_requests(self):
        client = await self.client(await self.node())
        self.assertEqual((await client.post("/v1/audio/speech", json={"input": " "})).status, 400)
        self.assertEqual((await client.post("/v1/audio/speech", data="x")).status, 400)
        form = FormData()
        form.add_field("file", b"not audio", filename="a.wav")
        self.assertEqual((await client.post("/v1/audio/transcriptions", data=form)).status, 400)

    def test_parse_nodes(self):
        self.assertEqual(bridge.parse_nodes("a:1, b:2"), [("a", 1), ("b", 2)])
        for bad in ("", "a", "a:x"):
            with self.assertRaises(ValueError):
                bridge.parse_nodes(bad)


if __name__ == "__main__":
    unittest.main()
