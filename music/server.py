#!/usr/bin/env python3
"""GLaDOS's music. One request says what to play and where it came from:

  Discord         the library, then YouTube; answers with a link that the bot plays in the call
  anywhere else   the library, then Spotify, both on the receiver at home

Settings are environment variables, see README.md.
"""

import asyncio
import hmac
import logging
import os
import random
import re
import secrets
import time
from pathlib import Path

import aiohttp
import yt_dlp
from aiohttp import web

from library import Library, label
import wishes
from players import Home, HomeAssistant, PlayerError, Spotify
from soulseek import Fetcher, Slskd

log = logging.getLogger("glados-music")

RADIO = re.compile(r"\bsirius|^(?:the |a |o )?r[aá]dio$", re.IGNORECASE)   # not every song with "radio" in its name
TOOLS = {
    "play_music": ("Play music at home, on the home theater. For \"play Still Alive\", \"put on some jazz\", \"play Sirius XM\""
                   " or just \"play some music\".",
                   {"query": {"type": "string", "description": "The song, artist or station in their words. Leave out if they"
                                                               " named none"},
                    "volume": {"type": "integer", "description": "Only if they named one, as in \"play it at 30\""},
                    "device": {"type": "string", "description": "Only if they named another computer or phone. Leave out for"
                                                                " Spotify, the AVR, the receiver or the home theater"}}),
    "stop_music": ("Stop the music at home. For \"stop the music\" or \"turn that off\".", {}),
    "skip_song": ("Go to the next song at home, or back to the one before. For \"skip\", \"next song\" or \"go back\".",
                  {"direction": {"type": "string", "enum": ["next", "previous"], "description": "Leave out for the next song"}}),
    "clear_queue": ("Empty the music queue at home. The song that is on keeps playing. For \"clear the queue\" or \"forget the other"
                    " songs\".", {}),
    "now_playing": ("Read what is playing at home right now, and the input of the receiver. For \"what's playing?\", \"what song is"
                    " this?\" or \"who sings this?\".", {}),
    "set_volume": ("Change the volume of the receiver (the AVR, the home theater). For \"set the volume to 30\", \"louder\", \"turn it"
                   " down\" or \"mute it\". Without a number or a change it reads the volume.",
                   {"level": {"type": "integer", "description": "The number they said, such as 30"},
                    "change": {"type": "string", "enum": ["up", "down", "mute", "unmute"],
                               "description": "For louder, quieter, mute and unmute. Leave out when they said a number"}}),
    "fetch_music": ("Download a song or an album to the music library on the server, for keeps. For \"download Creep by Radiohead\", \"get the"
                    " album Discovery\" or \"add that song to my library\". Not for playing something.",
                    {"title": {"type": "string", "description": "Only the title of the song or album"},
                     "artist": {"type": "string", "description": "Leave out only if you don't know it"},
                     "kind": {"type": "string", "enum": ["song", "album"], "description": "album only if they said album"}}),
}


def download(query, folder, longest, suffix=""):
    """Get one song with yt-dlp. Returns (path, title). Runs in a thread."""
    options = {
        "format": "bestaudio[ext=m4a]/bestaudio/best", "outtmpl": str(Path(folder) / "%(id)s.%(ext)s"),
        "quiet": True, "no_warnings": True, "noprogress": True, "noplaylist": True, "extract_flat": "in_playlist",
        "max_filesize": 200 * 1024 * 1024,
        "allowed_extractors": ["default", "-generic"],   # known sites only, so a link can't reach into the home network
    }
    target = query if re.match(r"https?://", query) else f"ytsearch5:{query} {suffix}".strip()
    try:
        with yt_dlp.YoutubeDL(options) as ydl:
            found = ydl.extract_info(target, download=False)
            for item in found.get("entries") or [found]:
                if item and 0 < (item.get("duration") or 0) <= longest * 60:
                    done = ydl.extract_info(item.get("webpage_url") or item["url"], download=True)
                    return Path(done["requested_downloads"][0]["filepath"]), done["title"]
    except (yt_dlp.utils.DownloadError, KeyError, IndexError) as e:
        raise PlayerError(f"I couldn't download that: {str(e).removeprefix('ERROR: ')[:200]}") from e
    raise PlayerError(f"I found nothing under {longest:g} minutes.")


class Music:
    def __init__(self, env=os.environ):
        def get(name, default=""):
            return env.get(name) or default

        self.token = get("MUSIC_TOKEN")
        self.public_url = get("PUBLIC_URL", "http://192.168.1.140:8780").rstrip("/")
        data = Path(get("DATA_DIR", "/data"))
        self.library = Library(get("MUSIC_DIR", "/music"), data / "library.json", get("LIBRARY_READ_TAGS", "1") == "1")
        self.rescan_hours = float(get("LIBRARY_RESCAN_HOURS", "6"))
        self.temp, self.temp_days = Path(get("TEMP_DIR", "/temp")), float(get("TEMP_MAX_DAYS", "7"))
        self.longest, self.suffix = float(get("MUSIC_MAX_MINUTES", "15")), get("DOWNLOAD_SEARCH_SUFFIX", "audio")
        self.link_hours = float(get("FILE_LINK_HOURS", "12"))
        self.links = {}    # key: (path, when it stops working)
        self.spotify = Spotify(get("SPOTIFY_CLIENT_ID"), get("SPOTIFY_CLIENT_SECRET"), get("SPOTIFY_REFRESH_TOKEN"),
                               data / "spotify.json")
        self.ha = HomeAssistant(get("HA_URL"), get("HA_TOKEN"))
        self.home = Home(
            self.spotify, self.ha, get("SPOTIFY_AVR_DEVICE", "Home Theater"), get("AVR_ENTITY"), get("HEOS_ENTITY"),
            get("HEOS_DEFAULT_FAVORITE"), [p.strip() for p in get("PHONE_DEVICE_NAMES").split(",") if p.strip()],
            [t.strip() for t in get("PHONE_DEVICE_TYPES", "Smartphone").split(",")], get("PHONE_RESUME", "1") == "1",
            float(get("AVR_WAKE_SECONDS", "25")), int(get("VOLUME_MAX", "60")), int(get("VOLUME_JUMP", "20")),
            int(get("VOLUME_STEP", "5")))
        self.scanning = asyncio.Lock()
        self.fetcher = Fetcher(Slskd(get("SLSKD_URL"), get("SLSKD_KEY")), self.library, self.rescan)
        self.starting = {}        # music that is about to play at home: what was asked for

    def link(self, path):
        """A web address for one file, impossible to guess, that stops working by itself."""
        now = time.time()
        self.links = {k: v for k, v in self.links.items() if v[1] > now}
        key = secrets.token_urlsafe(24)
        self.links[key] = (Path(path), now + self.link_hours * 3600)
        return f"{self.public_url}/files/{key}"

    async def rescan(self):
        async with self.scanning:
            return await asyncio.to_thread(self.library.scan)

    async def upkeep(self):
        while True:
            try:
                if time.time() - self.library.scanned_at > self.rescan_hours * 3600 or not self.library.tracks:
                    await self.rescan()
                for path in self.temp.iterdir() if self.temp.is_dir() else ():
                    if path.is_file() and time.time() - path.stat().st_mtime > self.temp_days * 86400:
                        path.unlink()
            except OSError as e:
                log.warning("Upkeep: %s", e)
            await asyncio.sleep(600)

    async def for_discord(self, query):
        is_link = re.match(r"https?://", query)
        if not query:
            if not self.library.tracks:
                raise PlayerError("The music library is empty.")
            track = random.choice(self.library.tracks)
        else:
            track = None if is_link else self.library.find(query)
        if track:
            path, title, source = self.library.path(track), label(track), "library"
        else:
            self.temp.mkdir(parents=True, exist_ok=True)
            path, title = await asyncio.to_thread(download, query, self.temp, self.longest, self.suffix)
            os.utime(path)   # counts from the last time it was wanted
            source = "download"
        return {"action": "play", "title": title, "url": self.link(path), "from": source, "message": f"Playing {title}."}

    async def for_radio(self, query, avoid):
        """The next song of a call's radio."""
        if not self.library.tracks:
            raise PlayerError("The music library is empty.")
        track = self.library.pick(query, avoid)
        if not track:
            raise PlayerError(f"The library has nothing for {query}.")
        return {"action": "radio", "id": track["path"], "title": label(track), "url": self.link(self.library.path(track)),
                "from": "library", "message": f"Playing {label(track)}."}

    async def at_home(self, query, device="", volume=None):
        """Play at home. The place, "on Spotify" and the volume may be part of their words."""
        named = wishes.read(f"x on {device}") if device else wishes.Wish(query="x")
        if named.query == "x" or device.lower() == self.home.device_name.lower():
            device = ""
        # A song can end like a place, as "TV on the Radio" nearly does: what the library has in full goes first.
        whole = self.library.find(query) if query and not device else None
        wish = wishes.Wish(query, named.source) if whole else wishes.read(query)
        source, volume = wish.source or named.source, wish.volume if volume is None else volume
        if not wish.query and self.home.just_stopped:
            raise PlayerError("The music was only just stopped, so nothing was started again.")
        self.home.expect_music()
        task = asyncio.ensure_future(self.start_at(wish.query, source, device, whole, volume))
        self.starting[task] = wish.query
        try:
            return await task
        except asyncio.CancelledError:
            if asyncio.current_task().cancelling():
                raise
            raise PlayerError("They asked to stop, so it was not started.") from None
        finally:
            self.starting.pop(task, None)

    async def stop_at_home(self):
        """Two microphones can hear one person, so a stop also ends what is only just starting."""
        for task in list(self.starting):
            task.cancel()
        return await self.home.stop()

    def stopped_elsewhere(self):
        """Someone stopped the music in a Discord call. The microphone at home may have heard half of it, as "the music"."""
        self.home.stopped_at = time.monotonic()
        for task, query in list(self.starting.items()):
            if not query:
                task.cancel()

    async def start_at(self, query, source, device, track, volume):
        answer = await self.start(query, source, device, track)
        if volume is not None and not device:
            try:
                answer["message"] += " " + await self.home.volume(volume)
            except PlayerError as e:
                answer["message"] += f" {e}"
        return answer

    async def start(self, query, source, device, track):
        if RADIO.search(query) and not device and source != "spotify":
            name = await self.home.radio(query)
            return {"action": "radio", "title": name, "message": f"Playing {name} on the receiver."}
        # The library first, whoever asks. The receiver fetches the file from here.
        if source == "spotify":
            track = None
        elif query and not device:
            track = track or self.library.find(query)
        if track and self.ha.configured and self.home.heos:
            await self.home.play_url(self.link(self.library.path(track)), label(track))
            return {"action": "play", "title": label(track), "from": "library",
                    "message": f"Playing {label(track)} from the library on the receiver."}
        if track and not self.spotify.configured:
            raise PlayerError(f"{label(track)} is in the library, but the receiver isn't set up yet.")
        if source == "library" and query:
            raise PlayerError(f"{query} isn't in the library. Nothing was started. They can ask for it from Spotify.")
        if query or device:
            return await self.on_spotify(query, device)
        return await self.something(only_spotify=source == "spotify")

    async def on_spotify(self, query, device=""):
        if not self.spotify.configured:
            raise PlayerError(f"{query or 'That'} isn't in the library, and Spotify isn't set up.")
        body, title = await self.spotify.search(query) if query else (await self.spotify.liked(), "liked songs")
        if device:
            where = await self.spotify.device(device)
            if not where:
                raise PlayerError(f"Spotify can't see a device called {device}. It has to be on with Spotify open.")
        else:
            where, device = await self.home.receiver(), self.home.device_name
        await self.spotify.play(where, body)
        return {"action": "play", "title": title, "device": device, "message": f"Playing {title} on {device}."}

    async def something(self, only_spotify=False):
        """Nothing was named: carry on where Spotify was, else the radio, else liked songs."""
        problems = []
        if self.spotify.configured:
            try:
                title = await self.home.resume()
                if title:
                    return {"action": "resume", "title": title, "device": self.home.device_name,
                            "message": f"Resuming {title} on {self.home.device_name}."}
            except PlayerError as e:
                problems.append(str(e))
        if not only_spotify:
            try:
                name = await self.home.radio()
                return {"action": "radio", "title": name, "message": f"Playing {name} on the receiver."}
            except PlayerError as e:
                problems.append(str(e))
        if self.spotify.configured:
            try:
                return await self.on_spotify("")
            except PlayerError as e:
                problems.append(str(e))
        raise PlayerError(" ".join(dict.fromkeys(problems)))


MUSIC = web.AppKey("music", Music)


def openapi():
    paths = {}
    for name, (description, properties) in TOOLS.items():
        paths[f"/{name}"] = {"post": {
            "operationId": name, "summary": description, "description": description,
            "requestBody": {"required": True, "content": {"application/json": {
                "schema": {"type": "object", "properties": properties}}}},
            "responses": {"200": {"description": "What happened", "content": {"application/json": {
                "schema": {"type": "object", "properties": {"result": {"type": "string"}}}}}}}}}
    return {"openapi": "3.1.0", "info": {"title": "GLaDOS music", "version": "1.0.0"}, "paths": paths}


@web.middleware
async def login(request, handler):
    token = request.app[MUSIC].token
    if token and request.path != "/status" and not request.path.startswith("/files/"):
        if not hmac.compare_digest(request.headers.get("Authorization", "").encode(), f"Bearer {token}".encode()):
            return web.json_response({"ok": False, "message": "Wrong or missing token."}, status=401)
    return await handler(request)


async def body_of(request):
    try:
        body = await request.json() if request.can_read_body else {}
    except ValueError:
        body = {}
    return body if isinstance(body, dict) else {}


async def attempt(action):
    """Run something and always answer with what happened."""
    try:
        return {"ok": True, **await action}
    except PlayerError as e:
        return {"ok": False, "action": "none", "title": "", "message": str(e)}


async def start_playing(music, body):
    query, source = str(body.get("query") or "").strip(), str(body.get("source") or "")
    log.info("Play %r for %s (%s)", query, body.get("requester") or "someone", source or "unknown")
    if source == "discord":
        return await attempt(music.for_discord(query))
    answer = await attempt(music.at_home(query, str(body.get("device") or "").strip(), number(body.get("volume"))))
    log.info("%s", answer["message"])
    return answer


def number(value):
    """A whole number from a tool call, or None. She sometimes sends "30" or "30%"."""
    match = re.fullmatch(r"\s*(-?\d{1,4})(?:\.\d+)?\s*(?:%|percent)?\s*", str(value if value is not None else ""))
    return int(match[1]) if match else None


async def change_volume(music, body):
    level, change = number(body.get("level")), str(body.get("change") or "").strip().lower()
    change = {"louder": "up", "quieter": "down", "softer": "down", "lower": "down", "higher": "up"}.get(change, change)
    log.info("Volume %s %s", level, change)
    if change not in ("", "up", "down", "mute", "unmute"):
        return {"ok": False, "message": "Nothing was changed. The volume can go up, down, to a number, or be muted."}

    async def run():
        return {"action": "volume", "title": "", "message": await music.home.volume(level, change)}

    return await attempt(run())


async def what_plays(music):
    async def run():
        return {"action": "playing", "title": "", "message": await music.home.playing()}

    return await attempt(run())


async def stop_playing(music):
    async def run():
        stopped = await music.stop_at_home()
        message = f"Stopped {' and '.join(stopped)}." if stopped else "Nothing was playing."
        return {"action": "stop", "title": "", "message": message}

    return await attempt(run())


async def change_queue(action):
    async def run():
        return {"action": "queue", "title": "", "message": await action}

    answer = await attempt(run())
    log.info("%s", answer["message"])
    return answer


def skip_song(music, body):
    return change_queue(music.home.skip(back=str(body.get("direction") or "").lower() in ("previous", "back", "last", "before")))


async def skip(request):
    return web.json_response(await skip_song(request.app[MUSIC], await body_of(request)))


async def clear(request):
    return web.json_response(await change_queue(request.app[MUSIC].home.clear()))


async def tool_skip(request):
    return web.json_response({"result": (await skip_song(request.app[MUSIC], await body_of(request)))["message"]})


async def tool_clear(request):
    return web.json_response({"result": (await change_queue(request.app[MUSIC].home.clear()))["message"]})


async def play(request):
    return web.json_response(await start_playing(request.app[MUSIC], await body_of(request)))


async def radio(request):
    body = await body_of(request)
    avoid = body.get("avoid") if isinstance(body.get("avoid"), list) else []
    return web.json_response(await attempt(request.app[MUSIC].for_radio(str(body.get("query") or "").strip(), avoid)))


async def stop(request):
    return web.json_response(await stop_playing(request.app[MUSIC]))


async def stopped(request):
    request.app[MUSIC].stopped_elsewhere()
    return web.json_response({"ok": True})


async def volume(request):
    return web.json_response(await change_volume(request.app[MUSIC], await body_of(request)))


async def playing(request):
    return web.json_response(await what_plays(request.app[MUSIC]))


async def tool_volume(request):
    return web.json_response({"result": (await change_volume(request.app[MUSIC], await body_of(request)))["message"]})


async def tool_playing(request):
    return web.json_response({"result": (await what_plays(request.app[MUSIC]))["message"]})


async def tool_play(request):
    body = await body_of(request)
    answer = await start_playing(request.app[MUSIC], {**body, "source": "open_webui"})
    return web.json_response({"result": answer["message"]})


async def tool_stop(request):
    return web.json_response({"result": (await stop_playing(request.app[MUSIC]))["message"]})


async def start_fetching(music, body):
    """{"ok", "message"}, and the "id" to ask about later if something is on its way."""
    title, artist = (" ".join(str(body.get(k) or "").split())[:200] for k in ("title", "artist"))
    album = str(body.get("kind") or "").lower() == "album"
    if not artist and " by " in title and not music.fetcher.in_library(title, "", album):   # "Stand by Me" may be there as it is
        title, _, artist = title.rpartition(" by ")
    try:
        key, message = await music.fetcher.fetch(title, artist, album)
    except PlayerError as e:
        return {"ok": False, "id": "", "message": str(e)}
    return {"ok": True, "id": key, "message": message}


async def fetch(request):
    return web.json_response(await start_fetching(request.app[MUSIC], await body_of(request)))


async def fetched(request):
    """How a wish for the library is going: working, done or failed. Unknown after a restart."""
    wish = request.app[MUSIC].fetcher.wishes.get(str((await body_of(request)).get("id")))
    return web.json_response({"state": wish["state"], "message": wish["message"]} if wish else {"state": "unknown", "message": ""})


async def tool_fetch(request):
    return web.json_response({"result": (await start_fetching(request.app[MUSIC], await body_of(request)))["message"]})


async def rescan(request):
    return web.json_response({"ok": True, "tracks": await request.app[MUSIC].rescan()})


async def status(request):
    music = request.app[MUSIC]
    return web.json_response({
        "ok": True, "tracks": len(music.library.tracks), "scanned_at": music.library.scanned_at,
        "spotify": music.spotify.configured, "home_assistant": music.ha.configured})


async def files(request):
    music, key = request.app[MUSIC], request.match_info["key"]
    path, until = music.links.get(key, (None, 0))
    if path is None or until < time.time() or not path.is_file():
        raise web.HTTPNotFound
    music.links[key] = (path, time.time() + music.link_hours * 3600)   # a queue on repeat plays it for longer
    return web.FileResponse(path)


async def lifetime(app):
    music = app[MUSIC]
    async with aiohttp.ClientSession() as http:
        music.spotify.http = music.ha.http = music.fetcher.slskd.http = http
        upkeep = asyncio.create_task(music.upkeep())
        yield
        background = [upkeep, *music.fetcher.tasks]
        for task in background:
            task.cancel()
        await asyncio.gather(*background, return_exceptions=True)


def make_app(music):
    app = web.Application(middlewares=[login])
    app[MUSIC] = music
    app.cleanup_ctx.append(lifetime)
    app.router.add_post("/play", play)
    app.router.add_post("/radio", radio)
    app.router.add_post("/stop", stop)
    app.router.add_post("/stopped", stopped)
    app.router.add_post("/skip", skip)
    app.router.add_post("/clear", clear)
    app.router.add_post("/volume", volume)
    app.router.add_post("/playing", playing)
    app.router.add_post("/rescan", rescan)
    app.router.add_post("/fetch", fetch)
    app.router.add_post("/fetched", fetched)
    app.router.add_get("/status", status)
    app.router.add_get("/files/{key}", files)
    app.router.add_get("/openapi.json", lambda _: web.json_response(openapi()))
    app.router.add_post("/play_music", tool_play)
    app.router.add_post("/stop_music", tool_stop)
    app.router.add_post("/set_volume", tool_volume)
    app.router.add_post("/now_playing", tool_playing)
    app.router.add_post("/skip_song", tool_skip)
    app.router.add_post("/clear_queue", tool_clear)
    app.router.add_post("/fetch_music", tool_fetch)
    return app


async def main_app():
    music = Music()
    if not music.token:
        log.warning("MUSIC_TOKEN is not set, so anyone on the network can choose the music.")
    return make_app(music)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    web.run_app(main_app(), port=int(os.environ.get("PORT") or 8780), access_log=None)
