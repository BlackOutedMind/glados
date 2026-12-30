"""The songs of one call: what plays now, what comes next, and where to go from there."""

import asyncio
import collections
import dataclasses
import logging
import random

log = logging.getLogger("glados-bot")

ONCE, SONG, QUEUE = "off", "song", "queue"   # what is repeated
MAX_SILENT = 5                                # radio songs in a row without a sound, before it gives up


@dataclasses.dataclass(eq=False)
class Song:
    title: str
    url: str
    radio: bool = False


@dataclasses.dataclass(eq=False)
class Radio:
    """Songs from the library whenever nobody's request is waiting. pick(query, avoid) gets (id, title, url)."""

    pick: object
    query: str = ""
    recent: collections.deque = dataclasses.field(default_factory=lambda: collections.deque(maxlen=200))
    silent: int = 0

    async def next(self):
        key, title, url = await self.pick(self.query, list(self.recent))
        self.recent.append(key)
        return Song(title, url, radio=True)


class Jukebox:
    """start(song) plays a song and returns something that stands for this playing of it, halt() stops the sound, and
    tell(text) is a coroutine that tells the people in the call. Everything here runs in the event loop."""

    def __init__(self, start, halt, tell):
        self._start, self._halt, self._tell = start, halt, tell
        self.current, self.playing = None, None
        self.waiting = collections.deque()
        self.repeat, self.radio = ONCE, None
        self.tasks = set()

    @property
    def active(self):
        return self.current is not None or self.radio is not None

    def add(self, song):
        """Play a song, or put it in line. Returns how many songs come before it."""
        if self.current is None:
            self._play(song)
            return 0
        self.waiting.append(song)
        return len(self.waiting)

    def start_radio(self, radio, first):
        """Turn the radio on. `first` plays at once if nothing else does. Returns whether it does."""
        self.radio = radio
        if self.repeat == QUEUE:      # a queue that goes round never gets to the radio
            self.repeat = ONCE
        if self.current is not None:
            radio.recent.clear()      # never heard
            return False
        self._play(first)
        return True

    def set_repeat(self, what):
        self.repeat = what
        if what == QUEUE:
            self.radio = None

    def shuffle(self):
        songs = list(self.waiting)
        random.shuffle(songs)
        self.waiting = collections.deque(songs)
        return len(songs)

    def clear(self):
        """Forget what is waiting. The song that is on stays. Returns how many songs that were."""
        count = len(self.waiting)
        self.waiting.clear()
        if self.repeat == QUEUE:      # it would put this song back in line
            self.repeat = ONCE
        return count

    def skip(self):
        """On to the next song. Returns the skipped one."""
        skipped = self.current
        if self.repeat == SONG:       # they've had enough of it
            self.repeat = ONCE
        self._advance()
        return skipped

    def stop(self):
        self.waiting.clear()
        self.repeat, self.radio, self.current, self.playing = ONCE, None, None, None
        self._halt()

    def ended(self, playing, heard):
        """A song ran out by itself. `heard` is False if not a single sound came out of it."""
        if playing is not self.playing or self.current is None:
            return                    # skipped or stopped in the same moment
        if heard and self.repeat == SONG:
            self._play(self.current)
            return
        if self.radio and self.current.radio:
            self.radio.silent = 0 if heard else self.radio.silent + 1
        if not heard:
            log.warning("No sound from %s", self.current.title)
            if not self.current.radio:
                self._later(self._tell(f"I couldn't play {self.current.title}."))
            if self.repeat == SONG:
                self.repeat = ONCE
        self._advance(keep=heard)

    def _play(self, song):
        self.current = song
        self.playing = self._start(song)

    def _advance(self, keep=True):
        if keep and self.repeat == QUEUE and self.current:
            self.waiting.append(self.current)
        self.current = self.playing = None
        if self.waiting:
            self._play(self.waiting.popleft())
            return
        self._halt()
        if self.radio:
            self._later(self._tune(self.radio))

    async def _tune(self, radio):
        try:
            if radio.silent >= MAX_SILENT:
                raise RuntimeError("its songs make no sound")
            song = await radio.next()
        except Exception as e:        # whatever it is, silence without a word would be worse
            log.warning("Radio: %r", e)
            if self.radio is radio:
                self.radio = None
                await self._tell(f"The radio is off: {e}")
            return
        # Someone may have stopped the radio or asked for a song in the meantime.
        if self.radio is radio and self.current is None:
            self._play(song)

    def _later(self, coroutine):
        task = asyncio.ensure_future(coroutine)
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)

    def describe(self, limit=10):
        """What plays, what follows and how, in lines."""
        lines = [f"Playing: {self.current.title}"] if self.current else []
        waiting = list(self.waiting)
        lines += [f"{i}. {song.title}" for i, song in enumerate(waiting[:limit], 1)]
        if len(waiting) > limit:
            lines.append(f"and {len(waiting) - limit} more")
        if self.repeat != ONCE:
            lines.append("On repeat: " + ("this song" if self.repeat == SONG else "the whole queue"))
        if self.radio:
            lines.append("Radio: on" + (f", {self.radio.query}" if self.radio.query else ""))
        return lines
