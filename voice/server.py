#!/usr/bin/env python3
"""GLaDOS voice node: her speech (Style-Bert-VITS2) and speech-to-text (Whisper and Parakeet).

Speaks the Wyoming protocol: TTS on port 10201, STT on port 10301. Runs on a GPU
host, on its CPU by default so the LLM keeps the VRAM. Settings are environment
variables, listed in README.md.
"""

import asyncio
import gc
import logging
import os
import time
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from pathlib import Path

import numpy as np
import onnx_asr
import torch  # before ctranslate2, so its CUDA libraries are already loaded
from faster_whisper import WhisperModel
from huggingface_hub import snapshot_download
from style_bert_vits2.constants import Languages
from style_bert_vits2.nlp import bert_models
from style_bert_vits2.tts_model import TTSModel
from wyoming.asr import Transcribe, Transcript
from wyoming.audio import AudioChunk, AudioChunkConverter, AudioStart, AudioStop
from wyoming.error import Error
from wyoming.info import AsrModel, AsrProgram, Attribution, Describe, Info, TtsProgram, TtsVoice
from wyoming.server import AsyncEventHandler, AsyncServer
from wyoming.tts import Synthesize

from speech_text import clean, sentences

log = logging.getLogger("glados-voice")

# Pinned so that an upstream change can't alter her voice.
VOICE_REPO = "WarriorMama777/GLaDOS_TTS"
VOICE_REVISION = "09e708be473183ce10e4de1447f069e115fe87a0"
VOICE_DIR = "Models/Style-Bert_VITS2/Portal_GLaDOS_v1"
VOICE_FILE = "Portal_GLaDOS_v1_e782_s50000.safetensors"
BERT_REPO = "microsoft/deberta-v3-large"
BERT_REVISION = "64a8c8eab3e352a784c658aef62be1662607476f"
PARAKEET = "parakeet"  # the name callers ask for it by
PARAKEET_REPO = "istupakov/parakeet-tdt-0.6b-v3-onnx"
PARAKEET_REVISION = "14bad591109f9512ad41f964d38c55b3c5d4a67e"

STYLES = ["Neutral", "Standard", "Deep", "Light", "Standard_02"]

STT_RATE = 16000
CHUNK_BYTES = 8192


def env(name, default):
    return os.environ.get(name) or default


class Engine:
    """A model that loads on first use and can be dropped again.

    It always runs in the same thread, one request at a time. Every thread that a model has run in
    keeps memory for itself: with a different one for each sentence, the service grew past 8 GB.
    """

    def __init__(self, name):
        self.name = name
        self.thread = ThreadPoolExecutor(max_workers=1)
        self.loaded = False
        self.last_used = 0.0

    def run(self, *args):
        return self.thread.submit(self._run, *args).result()

    def drop(self, reason):
        self.thread.submit(self._drop, reason).result()

    def _run(self, *args):
        if not self.loaded:
            start = time.monotonic()
            self.load()
            self.loaded = True
            log.info("%s loaded in %.1fs", self.name, time.monotonic() - start)
        try:
            return self.infer(*args)
        finally:
            self.last_used = time.monotonic()

    def _drop(self, reason):
        if self.loaded:
            self.unload()
            self.loaded = False
            gc.collect()
            if torch.cuda.is_available():
                torch.cuda.empty_cache()
            log.info("%s unloaded: %s", self.name, reason)


class Tts(Engine):
    def __init__(self):
        super().__init__("TTS")
        self.device = env("TTS_DEVICE", "cpu")
        self.style = env("TTS_STYLE", "Neutral")
        self.length = float(env("TTS_LENGTH", "1.0"))

    def load(self):
        voice = Path(snapshot_download(VOICE_REPO, revision=VOICE_REVISION, allow_patterns=[f"{VOICE_DIR}/*"])) / VOICE_DIR
        bert = snapshot_download(
            BERT_REPO, revision=BERT_REVISION, allow_patterns=["*config.json", "spm.model", "pytorch_model.bin"]
        )
        # The checkpoint is half precision; the voice model needs full.
        bert_models.load_model(Languages.EN, bert).float()
        bert_models.load_tokenizer(Languages.EN, bert)
        self.model = TTSModel(
            voice / VOICE_FILE, voice / "config.json", voice / "style_vectors.npy", self.device
        )
        self.model.load()

    def unload(self):
        del self.model
        bert_models.unload_model(Languages.EN)

    def infer(self, text, style=None):
        rate, audio = self.model.infer(
            text, language=Languages.EN, style=style if style in STYLES else self.style, length=self.length, line_split=False
        )
        return rate, audio.astype(np.int16).tobytes()


class Stt(Engine):
    def __init__(self):
        super().__init__("STT")
        self.model_name = env("WHISPER_MODEL", "small")
        self.device = env("STT_DEVICE", "cpu")
        self.compute = env("WHISPER_COMPUTE_TYPE", "int8")
        self.language = env("WHISPER_LANGUAGE", "en")  # when the caller names none; "auto" detects it
        self.prompt = env("WHISPER_PROMPT", "Hey GLaDOS, are you there?")  # so that it knows her name

    def load(self):
        self.model = WhisperModel(self.model_name, device=self.device, compute_type=self.compute)

    def unload(self):
        del self.model

    def infer(self, pcm, language=None):
        language = (language or self.language).split("-")[0].lower()  # pt-BR is pt
        audio = np.frombuffer(pcm, np.int16).astype(np.float32) / 32768
        prompt = self.prompt if language == "en" or self.model_name.endswith(".en") else None
        while True:
            segments, info = self.model.transcribe(
                audio,
                language=None if language == "auto" else language,
                beam_size=1,
                vad_filter=True,  # without it Whisper invents words for silence
                condition_on_previous_text=False,
                initial_prompt=prompt,
            )
            text = " ".join(s.text.strip() for s in segments).strip()
            if text or info.duration_after_vad < 0.5:
                return text
            # There was speech, but no words came out. It happened once at home, and nothing showed why.
            log.warning("No words in %.1f s of speech, %s the prompt", info.duration_after_vad, "with" if prompt else "without")
            if not prompt:
                return ""
            prompt = None


class Parakeet(Engine):
    """Faster than Whisper and better at requests, but worse at her name. Always on the CPU."""

    def __init__(self):
        super().__init__("Parakeet")
        self.folder = None  # set once it's downloaded; until then Whisper hears everything

    def fetch(self):
        files = ["config.json", "vocab.txt", "*.int8.onnx"]
        try:
            self.folder = snapshot_download(PARAKEET_REPO, revision=PARAKEET_REVISION, allow_patterns=files)
        except Exception:
            log.exception("No Parakeet until the next start, its download failed")

    def load(self):
        self.model = onnx_asr.load_model(
            "nemo-parakeet-tdt-0.6b-v3", self.folder, quantization="int8", providers=["CPUExecutionProvider"]
        )

    def unload(self):
        del self.model

    def infer(self, pcm):
        audio = np.frombuffer(pcm, np.int16).astype(np.float32) / 32768
        return self.model.recognize(audio, sample_rate=STT_RATE).strip()


def latin(text):
    return all("LATIN" in unicodedata.name(c, "") for c in text if c.isalpha())


class Node:
    def __init__(self):
        self.tts, self.stt = Tts(), Stt()
        self.parakeet = Parakeet() if env("PARAKEET", "1") == "1" else None
        self.engines = [e for e in (self.tts, self.stt, self.parakeet) if e]
        busy = env("BUSY_FILE", "")
        self.busy_file = Path(busy) if busy else None
        self.idle_seconds = float(env("IDLE_UNLOAD_SECONDS", "0"))

    def busy(self):
        """Why the machine is taken, or None. See hosts/desktop/ai-node-busy.sh."""
        try:
            return self.busy_file.read_text().strip() or "busy" if self.busy_file else None
        except FileNotFoundError:
            return None

    def hear(self, pcm, language=None, model=None):
        """Whisper, unless the caller asks for Parakeet. Whisper also steps in when Parakeet fails."""
        if model == PARAKEET and self.parakeet and self.parakeet.folder:
            try:
                text = self.parakeet.run(pcm)
            except Exception:
                log.exception("Parakeet failed, using Whisper")
            else:
                # It can't be told the language, and now and then writes noisy Portuguese in Russian letters.
                if text and latin(text):
                    return text
                log.info("Parakeet heard %s, using Whisper", "another alphabet" if text else "nothing")
        return self.stt.run(pcm, language)

    async def prepare_parakeet(self):
        if not self.parakeet:
            return
        await asyncio.to_thread(self.parakeet.fetch)
        if self.parakeet.folder and env("PRELOAD", "1") == "1" and not self.busy():
            await asyncio.to_thread(self.hear, bytes(STT_RATE * 2), None, PARAKEET)
            log.info("Parakeet ready")

    async def watch(self):
        """Free memory while the machine is busy or she hasn't been used."""
        while True:
            await asyncio.sleep(3)
            reason = self.busy()
            for engine in self.engines:
                idle = self.idle_seconds and time.monotonic() - engine.last_used > self.idle_seconds
                if engine.loaded and (reason or idle):
                    await asyncio.to_thread(engine.drop, reason or "idle")


class Handler(AsyncEventHandler):
    def __init__(self, info, node, *args):
        super().__init__(*args)
        self.info = info
        self.node = node

    async def handle_event(self, event):
        try:
            if Describe.is_type(event.type):
                await self.write_event(self.info.event())
                return True
            return await self.handle(event)
        except (ConnectionError, asyncio.CancelledError):
            raise
        except Exception as e:
            log.exception("Request failed")
            await self.write_event(Error(text=str(e), code=type(e).__name__).event())
            return False

    async def refuse_if_busy(self):
        reason = self.node.busy()
        if reason:
            await self.write_event(Error(text=f"This machine is busy: {reason}", code="busy").event())
        return bool(reason)


class TtsHandler(Handler):
    async def handle(self, event):
        if not Synthesize.is_type(event.type):
            return True
        if await self.refuse_if_busy():
            return False
        request = Synthesize.from_event(event)
        style = request.voice.name if request.voice else None
        started = False
        for sentence in sentences(clean(request.text)):
            rate, pcm = await asyncio.to_thread(self.node.tts.run, sentence, style)
            if not started:
                await self.write_event(AudioStart(rate=rate, width=2, channels=1).event())
                started = True
            # A short gap, as each sentence is made on its own.
            pcm += b"\0\0" * (rate // 6)
            for i in range(0, len(pcm), CHUNK_BYTES):
                await self.write_event(
                    AudioChunk(rate=rate, width=2, channels=1, audio=pcm[i:i + CHUNK_BYTES]).event()
                )
        if not started:  # nothing to say, such as a lone emoji
            await self.write_event(AudioStart(rate=44100, width=2, channels=1).event())
            await self.write_event(AudioChunk(rate=44100, width=2, channels=1, audio=b"\0\0" * 4410).event())
        await self.write_event(AudioStop().event())
        return True


class SttHandler(Handler):
    def __init__(self, *args):
        super().__init__(*args)
        self.reset()

    def reset(self, language=None, model=None):
        self.language, self.model = language, model
        self.audio = bytearray()
        self.converter = AudioChunkConverter(rate=STT_RATE, width=2, channels=1)

    async def handle(self, event):
        if Transcribe.is_type(event.type) or AudioStart.is_type(event.type):
            if await self.refuse_if_busy():
                return False
            # The language and the model come with Transcribe, the audio after it.
            if Transcribe.is_type(event.type):
                asked = Transcribe.from_event(event)
                self.reset(asked.language, asked.name)
            else:
                self.reset(self.language, self.model)
        elif AudioChunk.is_type(event.type):
            self.audio += self.converter.convert(AudioChunk.from_event(event)).audio
        elif AudioStop.is_type(event.type):
            text = await asyncio.to_thread(self.node.hear, bytes(self.audio), self.language, self.model) if self.audio else ""
            self.reset()
            await self.write_event(Transcript(text=text).event())
        return True


def tts_info():
    credit = Attribution(name="WarriorMama777", url=f"https://huggingface.co/{VOICE_REPO}")
    voices = [
        TtsVoice(name=name, description=text, attribution=credit, installed=True, version=None, languages=["en"])
        for name, text in [("glados", "GLaDOS"), *((style, f"GLaDOS, {style}") for style in STYLES)]
    ]
    return Info(tts=[TtsProgram(
        name="glados-tts", description="GLaDOS speech", attribution=credit, installed=True, version=None, voices=voices
    )])


def stt_info(stt, parakeet):
    credit = Attribution(name="SYSTRAN", url="https://github.com/SYSTRAN/faster-whisper")
    languages = ["en"] if stt.model_name.endswith(".en") else ["en", "pt"]  # the ones offered; others work too
    model = AsrModel(name=stt.model_name, description=f"Whisper {stt.model_name}", attribution=credit,
                     installed=True, version=None, languages=languages)
    models = [model]
    if parakeet:
        credit = Attribution(name="NVIDIA", url="https://huggingface.co/nvidia/parakeet-tdt-0.6b-v3")
        models.append(AsrModel(name=PARAKEET, description="Parakeet TDT 0.6B v3", attribution=credit,
                               installed=True, version=None, languages=["en", "pt"]))
    return Info(asr=[AsrProgram(
        name="glados-stt", description="GLaDOS hearing", attribution=models[0].attribution, installed=True, version=None, models=models
    )])


async def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    node = Node()
    tts = AsyncServer.from_uri(f"tcp://0.0.0.0:{env('TTS_PORT', '10201')}")
    stt = AsyncServer.from_uri(f"tcp://0.0.0.0:{env('STT_PORT', '10301')}")
    await tts.start(partial(TtsHandler, tts_info(), node))
    await stt.start(partial(SttHandler, stt_info(node.stt, node.parakeet), node))
    log.info("Listening. TTS on %s, STT on %s (%s)", node.tts.device, node.stt.device, node.stt.model_name)
    if env("PRELOAD", "1") == "1" and not node.busy():
        await asyncio.to_thread(node.tts.run, "Hello.")
        await asyncio.to_thread(node.stt.run, bytes(STT_RATE * 2))
        log.info("Ready")
    # Together, as the first download takes a while and the machine can become busy meanwhile.
    await asyncio.gather(node.watch(), node.prepare_parakeet())


if __name__ == "__main__":
    asyncio.run(main())
