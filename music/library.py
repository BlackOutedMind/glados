"""The songs on the music share, and finding the one someone means."""

import json
import logging
import os
import random
import re
import time
import unicodedata
from pathlib import Path

import mutagen

log = logging.getLogger("glados-music")

SOUND = {".mp3", ".flac", ".m4a", ".ogg", ".opus", ".wav", ".aac", ".wma", ".aif", ".aiff"}
# Words that say nothing about which song it is.
FILLER = set("a o as os the an um uma de do da dos das by por pelo pela com song musica music track faixa play toca toque "
             "bota coloca put on some please favor pra para mim me aquela called chamada feat ft".split())


def words(text):
    """Lower-case words without accents or punctuation."""
    text = "".join(c for c in unicodedata.normalize("NFKD", text.lower()) if not unicodedata.combining(c))
    return re.findall(r"[a-z0-9]+", re.sub(r"['’]", "", text))


def meaning(text):
    """The words that matter, or all of them for a song called "The The"."""
    found = words(text)
    return [w for w in found if w not in FILLER] or found


def read_tags(path):
    try:
        tags = mutagen.File(path, easy=True) or {}
        return {name: str((tags.get(name) or [""])[0]) for name in ("title", "artist", "album")}
    except Exception as e:  # mutagen raises many kinds for a damaged file
        log.debug("No tags in %s: %s", path, e)
        return {"title": "", "artist": "", "album": ""}


def from_name(path):
    """Title and artist from "03 - Artist - Title.mp3"."""
    name = re.sub(r"^\d{1,3}[ ._-]+", "", Path(path).stem).replace("_", " ")
    artist, dash, title = name.partition(" - ")
    return (title, artist) if dash else (name, "")


class Library:
    def __init__(self, folder, index, use_tags=True):
        self.folder, self.index, self.use_tags = Path(folder), Path(index), use_tags
        self.tracks, self.scanned_at = [], 0
        try:
            saved = json.loads(self.index.read_text(encoding="utf-8"))
            self.tracks, self.scanned_at = saved["tracks"], saved["scanned_at"]
        except (FileNotFoundError, ValueError, KeyError, TypeError):
            pass

    def scan(self):
        """Look through the folder again. Files that haven't changed aren't opened."""
        known = {t["path"]: t for t in self.tracks}
        found = []
        for folder, _, names in os.walk(self.folder, followlinks=True):
            for name in names:
                path = Path(folder, name)
                if path.suffix.lower() not in SOUND:
                    continue
                relative = str(path.relative_to(self.folder))
                try:
                    mtime = path.stat().st_mtime
                except OSError:
                    continue
                old = known.get(relative)
                if old and old.get("mtime") == mtime:
                    found.append(old)
                    continue
                tags = read_tags(path) if self.use_tags else {"title": "", "artist": "", "album": ""}
                title, artist = from_name(relative)
                found.append({"path": relative, "mtime": mtime, "title": tags["title"] or title,
                              "artist": tags["artist"] or artist, "album": tags["album"]})
        if not found and self.tracks:
            # An unmounted share looks like an empty one. Keep what is known.
            log.warning("%s has no songs. Is it mounted?", self.folder)
            return len(self.tracks)
        self.tracks, self.scanned_at = sorted(found, key=lambda t: t["path"]), time.time()
        self.index.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.index.with_suffix(".tmp")
        temporary.write_text(json.dumps({"scanned_at": self.scanned_at, "tracks": self.tracks}, ensure_ascii=False))
        temporary.replace(self.index)
        log.info("%d songs in the library", len(found))
        return len(found)

    def find(self, query):
        """The best match, or None. Every word must be in the tags or the path."""
        wanted = meaning(query)
        if not wanted:
            return None
        best = None
        for track in self.tracks:
            title, artist = meaning(track.get("title") or ""), meaning(track.get("artist") or "")
            everything = {*title, *artist, *words(track.get("album") or ""), *words(track["path"])}
            if not all(w in everything for w in wanted):
                continue
            score = (
                wanted in (title, title + artist, artist + title),   # the exact title, alone or with the artist
                all(w in {*title, *artist} for w in wanted),
                sum(w in title for w in wanted),
                -len(title),                                         # the song before its remixes
            )
            if best is None or score > best[0]:
                best = (score, track)
        return best and best[1]

    def pick(self, query="", avoid=()):
        """A random song, of everything or of what has all the words, or None. `avoid` lists paths, the latest last."""
        wanted = set(meaning(query)) if query else set()
        pool = [t for t in self.tracks if wanted <= {
            *words(t.get("title") or ""), *words(t.get("artist") or ""), *words(t.get("album") or ""), *words(t["path"])}]
        # Half of the songs at most, or a small choice would come in the same order every time.
        recent = set(avoid[-(len(pool) // 2):]) if len(pool) > 1 else set()
        return random.choice([t for t in pool if t["path"] not in recent]) if pool else None

    def path(self, track):
        return self.folder / track["path"]


def label(track):
    return f"{track['title']} by {track['artist']}" if track.get("artist") else track["title"]
