"""Gets songs and albums for the library through slskd, a Soulseek client that runs on the server.

slskd puts finished downloads in its own folder, which has to be in the library (MUSIC_FOLDER).
People there go offline or say no, so the next best offer is tried until one arrives.
"""

import asyncio
import logging
import re
import secrets
import time
import uuid
from pathlib import PureWindowsPath
from urllib.parse import quote

import aiohttp

from library import SOUND, meaning, words
from players import PlayerError
from wishes import _OTHERS, alike

log = logging.getLogger("glados-music")

SEARCH_SECONDS, POLL_SECONDS = 25, 5
STALLED_SECONDS = 10 * 60    # nothing arrived for this long: try someone else
OFFERS = 4                   # how many people to try
LONGEST_SONG = 20 * 60
FEWEST, MOST = 3, 60         # songs in an album
KEPT = 100                   # wishes remembered, for whoever asks how it went


class Offer:
    """What one person has: a song, or the folder of an album."""

    def __init__(self, response, files):
        self.user, self.files = response["username"], files
        self.free = bool(response.get("hasFreeUploadSlot"))
        self.queue, self.speed = response.get("queueLength") or 0, response.get("uploadSpeed") or 0

    @property
    def rank(self):
        """The lowest is best."""
        name = " ".join(words(self.files[0]["filename"]))
        good = all(extension(f) == ".flac" or (f.get("bitRate") or 0) >= 256 for f in self.files)
        return (sum(bool(re.search(rf"\b{w}\b", name)) for w in _OTHERS - {"remastered"}), not good, not self.free, self.queue, -self.speed)


def extension(file):
    return PureWindowsPath(file["filename"]).suffix.lower()


def offers(responses, title, artist, album):
    """The offers that fit, best first."""
    wanted, name, asked = {*meaning(title), *meaning(artist)}, meaning(title), {*words(title), *words(artist)}
    found = []
    for response in responses:
        folders = {}
        for file in response.get("files") or []:   # lockedFiles are for that person's friends
            path = PureWindowsPath(file["filename"])
            if path.suffix.lower() not in SOUND or not wanted <= set(words(str(path))):
                continue
            if album:
                if set(name) <= set(words(str(path.parent))):
                    folders.setdefault(path.parent, []).append(file)
            elif set(name) <= set(words(path.stem)) and (file.get("length") or 1) <= LONGEST_SONG:
                found.append(Offer(response, [file]))
        found += [Offer(response, files) for files in folders.values() if FEWEST <= len(files) <= MOST]
    if not album:
        # "Creep" is not "Creep (Live)", unless that is all there is.
        exact = {id(o): (_OTHERS - {"remastered"} - asked) & set(words(PureWindowsPath(o.files[0]["filename"]).stem)) for o in found}
        found.sort(key=lambda o: (len(exact[id(o)]), *o.rank[1:]))
    else:
        # Most people have the album in full. Fewer songs is half of it, many more is a box set.
        sizes = sorted(len(o.files) for o in found)
        usual = max(sizes, key=sizes.count) if sizes else 0
        found.sort(key=lambda o: (abs(len(o.files) - usual), *o.rank))
    people, best = set(), []
    for offer in found:
        if offer.user not in people:
            people.add(offer.user)
            best.append(offer)
    return best[:OFFERS]


class Slskd:
    def __init__(self, url, key, http=None):
        self.url, self.key, self.http = url.rstrip("/"), key, http

    @property
    def configured(self):
        return bool(self.url and self.key)

    async def call(self, method, path, body=None):
        """(status, answer)."""
        try:
            async with self.http.request(method, f"{self.url}/api/v0{path}", json=body, headers={"X-API-Key": self.key},
                                         timeout=aiohttp.ClientTimeout(total=60)) as r:
                if r.status == 401 or r.status == 403:
                    raise PlayerError("slskd refused the key. SLSKD_KEY in music/.env has to be one of its API keys.")
                text = await r.text()
                try:
                    return r.status, (await r.json(content_type=None)) if text else None
                except ValueError:
                    return r.status, text
        except (aiohttp.ClientError, TimeoutError) as e:
            raise PlayerError("slskd, which gets the music, doesn't answer.") from e

    async def search(self, text):
        key = str(uuid.uuid4())
        status, answer = await self.call("POST", "/searches", {"id": key, "searchText": text, "searchTimeout": 10000})
        if status == 409:
            raise PlayerError("slskd isn't signed in to Soulseek right now.")
        if status >= 400:
            raise PlayerError(f"slskd refused the search: {str(answer)[:200]}")
        try:
            for _ in range(SEARCH_SECONDS):
                await asyncio.sleep(1)
                status, state = await self.call("GET", f"/searches/{key}")
                if status == 200 and state.get("isComplete"):
                    break
            status, responses = await self.call("GET", f"/searches/{key}/responses")
            return responses if status == 200 and isinstance(responses, list) else []
        finally:
            try:   # or every wish stays in its list of searches
                await self.call("DELETE", f"/searches/{key}")
            except PlayerError:
                pass

    async def download(self, offer):
        """Whether that person's files are in the queue now."""
        status, answer = await self.call("POST", f"/transfers/downloads/{quote(offer.user, safe='')}",
                                         [{"filename": f["filename"], "size": f["size"]} for f in offer.files])
        if status >= 400:
            log.info("slskd couldn't ask for the files: %s", str(answer)[:200])
        return status < 400

    async def transfers(self, offer):
        """The latest transfer of each file."""
        status, answer = await self.call("GET", f"/transfers/downloads/{quote(offer.user, safe='')}")
        names = {f["filename"] for f in offer.files}
        found = {}
        if status == 200 and isinstance(answer, dict):
            for folder in answer.get("directories") or []:
                for file in folder.get("files") or []:
                    if file["filename"] in names and (file.get("requestedAt") or "") >= (found.get(file["filename"], {}).get("requestedAt") or ""):
                        found[file["filename"]] = file
        return list(found.values())

    async def cancel(self, offer, transfers):
        for t in transfers:
            if not t["state"].startswith("Completed"):
                await self.call("DELETE", f"/transfers/downloads/{quote(offer.user, safe='')}/{t['id']}?remove=true")


class Fetcher:
    """Wishes for the library. They go on in the background, and are forgotten when the service restarts."""

    def __init__(self, slskd, library, rescan):
        self.slskd, self.library, self.rescan = slskd, library, rescan
        self.wishes = {}    # key: {"name", "state": working, done or failed, "message"}
        self.tasks = set()

    def in_library(self, title, artist, album):
        def is_artist(track):
            return not artist or set(meaning(artist)) <= {*words(track.get("artist") or ""), *words(track["path"])}

        if album:
            return sum(alike(title, track.get("album") or "") > 0.9 and is_artist(track) for track in self.library.tracks) >= FEWEST
        return any(alike(title, re.sub(r"\s*[(\[].*?[)\]]", "", track.get("title") or "") or track.get("title") or "") > 0.93 and is_artist(track)
                   for track in self.library.tracks)

    async def fetch(self, title, artist="", album=False):
        """Start getting it. Returns (key of the wish or "", what to tell them)."""
        if not self.slskd.configured:
            raise PlayerError("Getting music isn't set up: SLSKD_URL and SLSKD_KEY are missing in music/.env. Nothing was requested.")
        if not meaning(title):
            raise PlayerError("Nothing was requested. Which song or album? An artist alone is too much.")
        name = ("the album " if album else "") + title + (f" by {artist}" if artist else "")
        if self.in_library(title, artist, album):
            return "", f"{name[0].upper()}{name[1:]} is already in the library. Nothing had to be downloaded."
        for key, wish in self.wishes.items():
            if wish["state"] == "working" and wish["name"].casefold() == name.casefold():
                return key, f"{name[0].upper()}{name[1:]} is already on its way."
        key = secrets.token_urlsafe(9)
        wish = self.wishes[key] = {"name": name, "state": "working", "message": f"{name} is on its way."}
        while len(self.wishes) > KEPT:
            self.wishes.pop(next(iter(self.wishes)))
        try:
            found = offers(await self.slskd.search(" ".join([*words(artist), *words(title)])), title, artist, album)
            if not found:
                raise PlayerError(f"Nobody on Soulseek offers {name} right now. Nothing was downloaded.")
        except BaseException:
            del self.wishes[key]
            raise
        task = asyncio.create_task(self.follow(wish, found))
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)
        count = f", {len(found[0].files)} songs" if album else ""
        return key, f"Found {name}{count}. It is downloading, and comes to the library when it is done."

    async def follow(self, wish, found):
        try:
            for offer in found:
                arrived = await self.get(offer)
                if arrived:
                    await self.rescan()
                    missing = len(offer.files) - arrived
                    wish.update(state="done", message=f"{wish['name']} is in the library now" + (
                        f", without {missing} of its {len(offer.files)} songs." if missing else "."))
                    break
            else:
                wish.update(state="failed", message=f"{wish['name']} couldn't be downloaded: nobody who has it sent it.")
        except (PlayerError, OSError, KeyError, TypeError) as e:
            log.warning("Getting music: %r", e)
            wish.update(state="failed", message=f"{wish['name']} couldn't be downloaded. {e if isinstance(e, PlayerError) else ''}".strip())
        log.info("A wish for the library: %s", wish["state"])

    async def get(self, offer):
        """How many files arrived from this person. An album counts from three quarters of it."""
        if not await self.slskd.download(offer):
            return 0
        moved, before = time.monotonic(), None
        while True:
            await asyncio.sleep(POLL_SECONDS)
            transfers = await self.slskd.transfers(offer)
            now = sum(t.get("bytesTransferred") or 0 for t in transfers), sum(t["state"].startswith("Completed") for t in transfers)
            if now != before:
                moved, before = time.monotonic(), now
            over = len(transfers) == len(offer.files) and all(t["state"].startswith("Completed") for t in transfers)
            if over or time.monotonic() - moved > STALLED_SECONDS:
                break
        done = sum("Succeeded" in t["state"] for t in transfers)
        if not over:
            await self.slskd.cancel(offer, transfers)
        return done if done >= 0.75 * len(offer.files) else 0
