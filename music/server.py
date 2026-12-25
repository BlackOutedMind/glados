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
from players import Home, HomeAssistant, PlayerError, Spotify

log = logging.getLogger("glados-music")

RADIO = re.compile(r"\bsirius|^(?:the |a |o )?r[aá]dio$", re.IGNORECASE)   # not every song with "radio" in its name
HERE = re.compile(r"theat(?:er|re)|receiver|home|living room|^(?:tv|here)$", re.IGNORECASE)   # ways to say the usual place
TOOLS = {
    "play_music": ("Play music at home, on the home theater. For \"play Still Alive\", \"put on some jazz\", \"play Sirius XM\""
                   " or just \"play some music\".",
                   {"query": {"type": "string", "description": "The song, artist or station in their words. Leave out if they"
                                                               " named none"},
                    "device": {"type": "string", "description": "Only if they named another Spotify speaker or computer"}}),
    "stop_music": ("Stop the music at home. For \"stop the music\" or \"turn that off\".", {}),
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
            float(get("AVR_WAKE_SECONDS", "25")))
        self.scanning = asyncio.Lock()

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

    async def at_home(self, query, device=""):
        if HERE.search(device) or device.lower() == self.home.device_name.lower():
            device = ""
        if RADIO.search(query) and not device:
            name = await self.home.radio(query)
            return {"action": "radio", "title": name, "message": f"Playing {name} on the receiver."}
        # The library first, whoever asks. The receiver fetches the file from here.
        track = self.library.find(query) if query and not device else None
        if track and self.ha.configured and self.home.heos:
            await self.home.play_url(self.link(self.library.path(track)))
            return {"action": "play", "title": label(track), "from": "library",
                    "message": f"Playing {label(track)} from the library on the receiver."}
        if track and not self.spotify.configured:
            raise PlayerError(f"{label(track)} is in the library, but the receiver isn't set up yet.")
        if query or device:
            return await self.on_spotify(query, device)
        return await self.something()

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

    async def something(self):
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
    return await attempt(music.at_home(query, str(body.get("device") or "").strip()))


async def stop_playing(music):
    async def run():
        stopped = await music.home.stop()
        message = f"Stopped {' and '.join(stopped)}." if stopped else "Nothing was playing."
        return {"action": "stop", "title": "", "message": message}

    return await attempt(run())


async def play(request):
    return web.json_response(await start_playing(request.app[MUSIC], await body_of(request)))


async def stop(request):
    return web.json_response(await stop_playing(request.app[MUSIC]))


async def tool_play(request):
    body = await body_of(request)
    answer = await start_playing(request.app[MUSIC], {**body, "source": "open_webui"})
    return web.json_response({"result": answer["message"]})


async def tool_stop(request):
    return web.json_response({"result": (await stop_playing(request.app[MUSIC]))["message"]})


async def rescan(request):
    return web.json_response({"ok": True, "tracks": await request.app[MUSIC].rescan()})


async def status(request):
    music = request.app[MUSIC]
    return web.json_response({
        "ok": True, "tracks": len(music.library.tracks), "scanned_at": music.library.scanned_at,
        "spotify": music.spotify.configured, "home_assistant": music.ha.configured})


async def files(request):
    path, until = request.app[MUSIC].links.get(request.match_info["key"], (None, 0))
    if path is None or until < time.time() or not path.is_file():
        raise web.HTTPNotFound
    return web.FileResponse(path)


async def lifetime(app):
    music = app[MUSIC]
    async with aiohttp.ClientSession() as http:
        music.spotify.http = music.ha.http = http
        upkeep = asyncio.create_task(music.upkeep())
        yield
        upkeep.cancel()
        await asyncio.gather(upkeep, return_exceptions=True)


def make_app(music):
    app = web.Application(middlewares=[login])
    app[MUSIC] = music
    app.cleanup_ctx.append(lifetime)
    app.router.add_post("/play", play)
    app.router.add_post("/stop", stop)
    app.router.add_post("/rescan", rescan)
    app.router.add_get("/status", status)
    app.router.add_get("/files/{key}", files)
    app.router.add_get("/openapi.json", lambda _: web.json_response(openapi()))
    app.router.add_post("/play_music", tool_play)
    app.router.add_post("/stop_music", tool_stop)
    return app


async def main_app():
    music = Music()
    if not music.token:
        log.warning("MUSIC_TOKEN is not set, so anyone on the network can choose the music.")
    return make_app(music)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    web.run_app(main_app(), port=int(os.environ.get("PORT") or 8780), access_log=None)
