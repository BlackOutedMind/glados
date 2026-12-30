"""The memes a server taught her: a phrase, an answer and up to 30 seconds of sound."""

import asyncio
import re
import time
import uuid
from pathlib import Path
from urllib.parse import urlsplit

from days import plain
from store import read_json, write_json

YOUTUBE = ("youtube.com", "youtu.be")


class MemeError(Exception):
    pass


def is_youtube(link):
    parts = urlsplit(link)
    host = (parts.hostname or "").lower()
    return parts.scheme in ("http", "https") and any(host == h or host.endswith("." + h) for h in YOUTUBE)


def seconds(text):
    """'1:05', '65' or '1:02:03' as seconds."""
    total = 0
    for part in text.split(":"):
        total = total * 60 + int(part)
    return total


def parse(words):
    """'[link] [0:10-0:25] trigger | trigger => answer' to (link, (start, end), triggers, answer)."""
    link = span = None
    match = re.search(r"https?://\S+", words)
    if match:
        link, words = match[0].strip("<>"), words.replace(match[0], " ")
    match = re.search(r"(?<!\S)(\d+(?::\d{2}){0,2})-(\d+(?::\d{2}){0,2})(?!\S)", words)
    if match:
        span, words = (seconds(match[1]), seconds(match[2])), words.replace(match[0], " ")
        if span[1] <= span[0]:
            raise MemeError("That clip ends before it starts.")
    triggers, _, answer = words.partition("=>")
    return link, span, [t.strip() for t in triggers.split("|") if t.strip()], answer.strip()


async def run(*command, timeout=180):
    process = await asyncio.create_subprocess_exec(
        *command, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE)
    try:
        _, errors = await asyncio.wait_for(process.communicate(), timeout)
    except TimeoutError:
        process.kill()
        await process.wait()
        raise MemeError("That took too long.") from None
    if process.returncode:
        raise MemeError((errors.decode(errors="replace").strip().splitlines() or ["unknown error"])[-1][:300])


class Memes:
    """One server's memes. The main server's are in the data folder itself, as before."""

    def __init__(self, folder, longest=30, most=200, cooldown=60):
        self.folder, self.longest, self.most, self.cooldown = Path(folder), longest, most, cooldown
        self.items = read_json(self.folder / "memes.json", [])
        self.played = {}

    def save(self):
        write_json(self.folder / "memes.json", self.items)

    def find(self, name):
        """By title or trigger, exact first."""
        name = plain(name).strip()
        names = [([plain(m.get("title") or ""), *map(plain, m.get("triggers") or [])], m) for m in self.items]
        return (next((m for n, m in names if name in n), None)
                or next((m for n, m in names if name and any(name in x for x in n)), None))

    def triggered(self, text):
        """The meme whose phrase was said, unless it just played."""
        words = f" {re.sub(r'[^a-z0-9]+', ' ', plain(text)).strip()} "
        for meme in self.items:
            for trigger in meme.get("triggers") or []:
                phrase = re.sub(r"[^a-z0-9]+", " ", plain(trigger)).strip()
                if phrase and f" {phrase} " in words and self.ready(meme):
                    return meme
        return None

    def ready(self, meme):
        return time.monotonic() - self.played.get(meme["id"], -1e9) >= self.cooldown

    def mark(self, meme):
        self.played[meme["id"]] = time.monotonic()

    def clip(self, meme):
        path = self.folder / "memes" / meme["audio"] if meme.get("audio") else None
        return path if path and path.is_file() else None

    async def add_clip(self, source, span):
        """Cut a downloaded file or a YouTube link to a short Opus clip. Returns its name."""
        folder = self.folder / "memes"
        folder.mkdir(parents=True, exist_ok=True)
        name = f"{uuid.uuid4().hex[:12]}.opus"
        start, end = span or (0, self.longest)
        length = min(end - start, self.longest)
        temporary = None
        try:
            if isinstance(source, str):
                if not is_youtube(source):
                    raise MemeError("I only take YouTube links.")
                temporary = folder / f"{name}.download"
                await run("yt-dlp", "--no-playlist", "-f", "bestaudio/best", "--max-filesize", "200M",
                          "-o", str(temporary), "--", source)
                source = temporary
            await run("ffmpeg", "-y", "-loglevel", "error", "-protocol_whitelist", "file", "-ss", str(start),
                      "-i", str(source), "-t", str(length), "-vn", "-ac", "2", "-c:a", "libopus", "-b:a", "96k",
                      str(folder / name))
        finally:
            if temporary:
                temporary.unlink(missing_ok=True)
        return name

    def add(self, triggers, text="", says="", audio=None, source=None, title=None, added_by=None):
        if len(self.items) >= self.most:
            raise MemeError(f"I already know {self.most} memes. Delete one with !unlearn first.")
        meme = {"id": uuid.uuid4().hex[:8], "triggers": triggers, "title": title or triggers[0], "text": text,
                "says": says, "audio": audio, "source": source, "added_by": added_by, "added_at": int(time.time())}
        self.items.append(meme)
        self.save()
        return meme

    def remove(self, meme):
        self.items.remove(meme)
        self.save()
        clip = self.clip(meme)
        if clip:
            clip.unlink()
