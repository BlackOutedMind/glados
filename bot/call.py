"""One voice call: she listens, answers when she hears her name, and plays things."""

import asyncio
import io
import logging
import re
import time
import wave

import aiohttp
import discord

from days import plain
from hearing import RATE, HearingClient, Utterances
from jukebox import Jukebox
from mixer import Mixer, wav_to_pcm

log = logging.getLogger("glados-bot")

# What speech-to-text makes of "GLaDOS", in English and Portuguese.
WAKE_WORDS = ["glados", "gladdos", "glatos", "glattos", "glato", "glatto", "glata", "plattos", "gelados", "glado",
              "glad os", "glad us", "gladus", "gladys", "gladis", "glaudos", "gladios", "guilados", "gulados", "claudos", "cladus", "ei glados"]

# With only these beside her name, the request is still to come. "Thank you" is what "hey" sometimes becomes.
GREETINGS = re.compile(r"\b(?:hey|hi|hello|yo|ok|okay|thank you|oi|ei|ola|e ai)\b")
WAIT_FOR_REQUEST = 5.0    # seconds after hearing only her name
LONGEST_REQUEST = 30.0    # seconds until she answers even if there's still noise


def wake_pattern(extra=()):
    words = sorted({plain(w).strip() for w in [*WAKE_WORDS, *extra] if w.strip()}, key=len, reverse=True)
    return re.compile(r"\b(?:" + "|".join(map(re.escape, words)) + r")\b")


def to_wav(pcm):
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(pcm)
    return out.getvalue()


class Request:
    """What someone wants from her. It may come in several pieces, because people pause after her name."""

    def __init__(self, member, now):
        self.member, self.pieces = member, []
        self.answer_at, self.give_up_at = now, now + LONGEST_REQUEST


class VoiceOffline(Exception):
    pass


class Speech:
    """Her voice and ears, through the orchestrator."""

    def __init__(self, http, url, voice="glados", language="en"):
        self.http, self.url, self.voice, self.language = http, url.rstrip("/"), voice, language

    async def say(self, text):
        try:
            async with self.http.post(self.url + "/v1/audio/speech", json={"input": text, "voice": self.voice},
                                      timeout=aiohttp.ClientTimeout(total=120)) as r:
                if r.status != 200:
                    raise VoiceOffline(f"{r.status}: {(await r.text())[:200]}")
                return await r.read()
        except (aiohttp.ClientError, TimeoutError) as e:
            raise VoiceOffline(str(e) or type(e).__name__) from e

    async def hear(self, data, language=None):
        form = aiohttp.FormData()
        form.add_field("language", language or self.language)
        form.add_field("file", data, filename="audio")
        try:
            async with self.http.post(self.url + "/v1/audio/transcriptions", data=form,
                                      timeout=aiohttp.ClientTimeout(total=180)) as r:
                if r.status != 200:
                    raise VoiceOffline(f"{r.status}: {(await r.text())[:200]}")
                return (await r.json())["text"].strip()
        except (aiohttp.ClientError, TimeoutError, KeyError) as e:
            raise VoiceOffline(str(e) or type(e).__name__) from e


class Call:
    """A connected call in one server."""

    def __init__(self, bot, guild, text_channel):
        self.bot, self.guild, self.text_channel = bot, guild, text_channel
        self.settings = bot.settings
        self.client = None
        s = self.settings
        self.loop = asyncio.get_running_loop()
        self.mixer = Mixer(s.music_volume, s.music_duck, self._song_ended)
        self.jukebox = Jukebox(self._start_song, lambda: self.mixer.set_music(None), self._tell)
        self.utterances = Utterances(s.silence, s.shortest, s.longest, s.threshold)
        self.wake = wake_pattern(s.wake_words)
        self.follow_up_until = 0.0
        self.answering = False
        self.request = None
        self.alone_since = self.lost_since = None
        self.task = None

    @property
    def channel(self):
        return self.client.channel if self.client else None

    @property
    def connected(self):
        return self.client is not None and self.client.is_connected()

    async def join(self, channel):
        if self.connected:
            await self.client.move_to(channel)
        else:
            self.client = await channel.connect(cls=HearingClient, timeout=30)
            if self.task is None:
                self.task = asyncio.create_task(self._watch())
        self.listen(self.bot.listening)

    def listen(self, on):
        if on:
            loop = asyncio.get_running_loop()
            self.client.listen(lambda user, pcm: loop.call_soon_threadsafe(self._sound, user, pcm))
        else:
            self.client.stop_listening()
            self.utterances.forget()
            self.request = None

    async def leave(self):
        self.bot.calls.pop(self.guild.id, None)
        if self.task and self.task is not asyncio.current_task():
            self.task.cancel()
        self.stop()
        if self.client:
            self.client.stop_listening()
            await self.client.disconnect(force=True)

    # Playing

    def _play(self):
        if self.connected and self.mixer.active and not self.client.is_playing():
            loop = asyncio.get_running_loop()
            # Something may be added just as playback runs out, so look again when it ends.
            self.client.play(self.mixer, after=lambda _: loop.call_soon_threadsafe(self._play))

    def _start_song(self, song):
        before = "-reconnect 1 -reconnect_streamed 1 -reconnect_delay_max 5"
        source = discord.FFmpegPCMAudio(song.url, before_options=before, options="-vn")
        self.mixer.set_music(source)
        self._play()
        return source

    def _song_ended(self, source, heard):
        self.loop.call_soon_threadsafe(self.jukebox.ended, source, heard)

    async def _tell(self, text):
        try:
            await self.text_channel.send(text)
        except discord.HTTPException as e:
            log.warning("Could not post in %s: %s", self.text_channel, e)

    def play_clip(self, path):
        """A meme. The song waits for it and then goes on."""
        self.mixer.set_clip(discord.FFmpegPCMAudio(str(path), options="-vn"))
        self._play()

    async def say(self, text):
        """Speak sentence by sentence, so she starts before the whole reply is ready."""
        for part in re.findall(r"[^.!?…\n]+[.!?…]*", text):
            if re.search(r"\w", part):
                self.mixer.say(await asyncio.to_thread(wav_to_pcm, await self.bot.speech.say(part.strip())))
                self._play()

    def stop(self):
        self.jukebox.stop()
        self.mixer.stop()

    # Listening

    def _sound(self, user, pcm):
        if not self.answering:   # talking over her answer is ignored
            self.utterances.add(user, pcm, time.monotonic())

    async def _watch(self):
        while self.bot.calls.get(self.guild.id) is self:
            await asyncio.sleep(0.1)
            try:
                if not await self._still_wanted():
                    return
                if self.client.is_deaf:
                    log.warning("Can't decrypt this call any more, joining again")
                    await self._rejoin()
                for user, pcm in self.utterances.finished(time.monotonic()):
                    await self._heard(user, pcm)
                await self._answer_if_complete()
            except (discord.DiscordException, asyncio.TimeoutError) as e:
                log.warning("Call: %s", e or type(e).__name__)

    async def _still_wanted(self):
        now = time.monotonic()
        # Someone may have disconnected her, or the connection is gone for good.
        self.lost_since = None if self.connected else self.lost_since or now
        if self.lost_since and now - self.lost_since > 30:
            await self.leave()
            return False
        if any(not m.bot for m in self.channel.members):
            self.alone_since = None
        elif self.alone_since is None:
            self.alone_since = now
        elif now - self.alone_since > self.settings.idle_leave:
            await self.leave()
            return False
        return True

    async def _rejoin(self):
        channel = self.channel
        self.client.stop_listening()
        await self.client.disconnect(force=True)
        self.client = await channel.connect(cls=HearingClient, timeout=30)
        self.listen(self.bot.listening)
        self._play()

    async def _heard(self, user_id, pcm):
        member = self.guild.get_member(user_id)
        if member is None or member.bot or self.request and self.request.member.id != user_id:
            return
        try:
            text = await self.bot.speech.hear(to_wav(pcm))
        except VoiceOffline as e:
            log.warning("Hearing is offline: %s", e)
            return
        if not text:
            return
        log.debug("%s said: %s", member, text)
        if self.request is None:
            meme = self.bot.memes(self.guild).triggered(text)
            if meme:
                await self.bot.play_meme(self.guild, meme, self.text_channel)
                return
            if not self.wake.search(plain(text)) and time.monotonic() > self.follow_up_until:
                return
            self.request = Request(member, time.monotonic())
        self.request.pieces.append(text)
        self.request.answer_at = time.monotonic() + (WAIT_FOR_REQUEST if self._only_name(self.request.pieces) else 0)

    def _only_name(self, pieces):
        rest = self.wake.sub(" ", plain(" ".join(pieces)))
        return not re.search(r"\w", GREETINGS.sub(" ", rest))

    async def _answer_if_complete(self):
        request, now = self.request, time.monotonic()
        if request is None or now < request.answer_at:
            return
        if request.member.id in self.utterances.talking and now < request.give_up_at:   # still going on
            return
        self.request, self.answering = None, True
        try:
            # Her name spelled right, or she takes "Gladys" for someone else.
            said = re.sub(self.wake.pattern, "GLaDOS", " ".join(request.pieces), flags=re.IGNORECASE)
            await self.bot.answer_call(self, request.member, said)
            while self.mixer.speaking and self.connected:
                await asyncio.sleep(0.1)
        finally:
            self.answering = False
            self.utterances.forget()
            self.follow_up_until = time.monotonic() + self.settings.follow_up if self.settings.follow_up else 0.0
