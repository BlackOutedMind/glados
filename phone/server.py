#!/usr/bin/env python3
"""GLaDOS's speech on an Android phone, in Termux. Speaks the Wyoming protocol on port 10201.

The same voice as voice/, converted by convert.py so that it needs no PyTorch.
Settings are environment variables, see README.md.
"""

import asyncio
import logging
import os
import sys
import threading
import time
from functools import partial
from pathlib import Path

import numpy as np
import onnxruntime as ort
from wyoming.audio import AudioChunk, AudioStart, AudioStop
from wyoming.error import Error
from wyoming.info import Attribution, Describe, Info, TtsProgram, TtsVoice
from wyoming.server import AsyncEventHandler, AsyncServer
from wyoming.tts import Synthesize

HERE = Path(__file__).resolve().parent
sys.path.append(str(HERE.parent / "voice"))  # in the repository; on the phone it is beside this file
from frontend import Frontend  # noqa: E402
from speech_text import clean, sentences  # noqa: E402

log = logging.getLogger("glados-phone")

RATE = 44100
CHUNK_BYTES = 8192
CPUS = Path("/sys/devices/system/cpu")


def pick_cores():
    """All but the slowest kind of core, which would only hold the others up. Empty if unknown."""
    try:
        speed = {c: int((CPUS / f"cpu{c}/cpufreq/cpuinfo_max_freq").read_text()) for c in os.sched_getaffinity(0)}
        cores = {c for c in speed if speed[c] > min(speed.values())}
        if cores:
            os.sched_setaffinity(0, cores)  # threads started from here on inherit it
        return cores
    except (AttributeError, OSError, ValueError):
        return set()


class Voice:
    def __init__(self, folder, threads):
        options = ort.SessionOptions()
        options.intra_op_num_threads = threads
        options.log_severity_level = 3

        def load(name):
            return ort.InferenceSession(str(folder / name), options, providers=["CPUExecutionProvider"])

        self.lock = threading.Lock()  # one sentence at a time
        self.frontend = Frontend(folder)
        self.language, self.voice = load("language.onnx"), load("voice.onnx")
        with np.load(folder / "styles.npz") as styles:
            self.styles = dict(styles)
        self.default = os.environ.get("TTS_STYLE") or "Neutral"
        self.length = np.array([float(os.environ.get("TTS_LENGTH") or 1)], np.float32)

    def say(self, text, style=None):
        """16-bit samples for one sentence."""
        with self.lock:
            start = time.monotonic()
            x = self.frontend(text)
            meaning = self.language.run(None, {"input_ids": x["ids"], "attention_mask": np.ones_like(x["ids"])})[0]
            audio = self.voice.run(None, {
                "sounds": x["sounds"], "tones": x["tones"], "length": self.length,
                "meaning": meaning[x["token"]].T[None].astype(np.float32),
                "style": self.styles.get(style, self.styles[self.default])[None],
            })[0]
            log.info("%.1f s of speech in %.1f s", len(audio) / RATE, time.monotonic() - start)
        # As loud as in voice/, which also scales each sentence to its peak.
        return (audio / max(np.abs(audio).max(), 1e-6) * 32767).astype("<i2").tobytes()


class Handler(AsyncEventHandler):
    def __init__(self, voice, info, *args):
        super().__init__(*args)
        self.voice, self.info = voice, info

    async def handle_event(self, event):
        if Describe.is_type(event.type):
            await self.write_event(self.info.event())
            return True
        if not Synthesize.is_type(event.type):
            return True
        try:
            await self.speak(Synthesize.from_event(event))
        except (ConnectionError, asyncio.CancelledError):
            raise
        except Exception as e:
            log.exception("Request failed")
            await self.write_event(Error(text=str(e), code=type(e).__name__).event())
            return False
        return True

    async def speak(self, request):
        style = request.voice.name if request.voice else None
        fmt = {"rate": RATE, "width": 2, "channels": 1}
        started = False
        for sentence in sentences(clean(request.text)):
            pcm = await asyncio.to_thread(self.voice.say, sentence, style)
            if not started:  # only now, so that a failure lets the orchestrator try the next machine
                await self.write_event(AudioStart(**fmt).event())
                started = True
            pcm += b"\0\0" * (RATE // 6)  # a short gap, as each sentence is made on its own
            for i in range(0, len(pcm), CHUNK_BYTES):
                await self.write_event(AudioChunk(audio=pcm[i:i + CHUNK_BYTES], **fmt).event())
        if not started:  # nothing to say, such as a lone emoji
            await self.write_event(AudioStart(**fmt).event())
            await self.write_event(AudioChunk(audio=b"\0\0" * (RATE // 10), **fmt).event())
        await self.write_event(AudioStop().event())


def describe(styles):
    credit = Attribution(name="WarriorMama777", url="https://huggingface.co/WarriorMama777/GLaDOS_TTS")
    return Info(tts=[TtsProgram(
        name="glados-tts", description="GLaDOS speech", attribution=credit, installed=True, version=None,
        voices=[TtsVoice(name=name, description=name, attribution=credit, installed=True, version=None, languages=["en"])
                for name in ["glados", *styles]],
    )])


async def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    cores = pick_cores()
    threads = int(os.environ.get("THREADS") or len(cores) or min(4, os.cpu_count()))
    voice = Voice(Path(os.environ.get("MODELS") or HERE), threads)
    voice.say("Hello.")  # the first one is slow
    port = os.environ.get("TTS_PORT") or "10201"
    log.info("Ready on port %s, %d threads", port, threads)
    # Listening means ready, so this comes last.
    await AsyncServer.from_uri(f"tcp://0.0.0.0:{port}").run(partial(Handler, voice, describe(voice.styles)))


if __name__ == "__main__":
    asyncio.run(main())
