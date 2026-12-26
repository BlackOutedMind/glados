"""Playing at home: Spotify's Web API and the receiver through Home Assistant."""

import asyncio
import hashlib
import json
import logging
import os
import random
import re
import time
from pathlib import Path

import aiohttp

import wishes

log = logging.getLogger("glados-music")

TIMEOUT = aiohttp.ClientTimeout(total=15)


class PlayerError(Exception):
    """It didn't work. The text is for the person who asked."""


class Spotify:
    API = "https://api.spotify.com/v1"
    ACCOUNTS = "https://accounts.spotify.com/api/token"

    def __init__(self, client_id, secret, refresh_token, file):
        """`file` keeps a newer refresh token, for when Spotify replaces the one from the settings."""
        self.login = aiohttp.BasicAuth(client_id, secret) if client_id else None
        self.file, self.signed_in = Path(file), hashlib.sha256(refresh_token.encode()).hexdigest()
        self.refresh_token = self._saved() or refresh_token
        self.token, self.expires = None, 0
        self.refreshing = asyncio.Lock()   # using a token twice could fail once it's replaced
        self.http = None

    @property
    def configured(self):
        return bool(self.login and self.refresh_token)

    def _saved(self):
        """The newer token, unless someone has signed in again since: then the settings are newer."""
        try:
            saved = json.loads(self.file.read_text())
            return saved["token"] if saved["signed_in"] == self.signed_in else None
        except FileNotFoundError:
            return None
        except (OSError, ValueError, KeyError, TypeError) as e:
            log.warning("Can't read %s: %s", self.file, type(e).__name__)
            return None

    def _save(self, token):
        self.refresh_token = token
        temp = self.file.with_name(self.file.name + ".new")
        try:
            temp.unlink(missing_ok=True)
            with open(os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as f:
                json.dump({"signed_in": self.signed_in, "token": token}, f)
            os.replace(temp, self.file)
        except OSError as e:
            log.error("Spotify replaced its login, and it can't be saved. After a restart, sign in again. %s", e)

    async def _access(self):
        async with self.refreshing:
            return await self._refreshed()

    async def _refreshed(self):
        if time.monotonic() > self.expires:
            data = {"grant_type": "refresh_token", "refresh_token": self.refresh_token}
            async with self.http.post(self.ACCOUNTS, data=data, auth=self.login, timeout=TIMEOUT) as r:
                answer = await r.json(content_type=None)
                if r.status != 200:
                    if answer.get("error") == "invalid_grant":
                        raise PlayerError("The Spotify login has expired or was withdrawn. Someone has to sign in to Spotify again.")
                    raise PlayerError(f"Spotify refused the login: {answer.get('error_description') or answer.get('error')}")
            self.token, self.expires = answer["access_token"], time.monotonic() + answer["expires_in"] - 60
            if answer.get("refresh_token") not in (None, "", self.refresh_token):
                self._save(answer["refresh_token"])
        return self.token

    async def call(self, method, path, body=None, **params):
        try:
            headers = {"Authorization": f"Bearer {await self._access()}"}
            async with self.http.request(method, self.API + path, json=body, params=params, headers=headers,
                                         timeout=TIMEOUT) as r:
                answer = await r.json(content_type=None) if (await r.read()).strip()[:1] in (b"{", b"[") else {}
                if r.status >= 400:
                    error = answer.get("error") or {}
                    raise PlayerError(f"Spotify said no: {error.get('message') or r.status}")
                return answer
        except (aiohttp.ClientError, TimeoutError) as e:
            raise PlayerError(f"Spotify can't be reached: {e or type(e).__name__}") from e

    async def device(self, name):
        """The id of a device by name, or None while Spotify doesn't see it."""
        devices = (await self.call("GET", "/me/player/devices"))["devices"]
        exact = [d for d in devices if d["name"].lower() == name.lower()]
        near = [d for d in devices if name.lower() in d["name"].lower()]
        return next((d["id"] for d in exact or near), None)

    async def search(self, query):
        """(what to send to /play, title) for a song, an artist, an album or a playlist."""
        kind, name, artist = wishes.split(query)
        text = f"{name} {artist}".strip()
        types = {"artist": "artist", "album": "album", "playlist": "playlist"}.get(kind, "track,artist,playlist")
        answer = await self.call("GET", "/search", q=text, type=types, limit=10)
        found = {k: (answer.get(k + "s") or {}).get("items") for k in ("track", "artist", "album", "playlist")}
        chosen = wishes.choose(found, kind, name, artist)
        if not chosen:
            raise PlayerError(f"Spotify has nothing for {query}.")
        kind, best = chosen
        by = f" by {best['artists'][0]['name']}" if best.get("artists") else ""
        if kind == "track":
            return {"uris": [best["uri"]]}, best["name"] + by
        return {"context_uri": best["uri"]}, {"artist": "music by ", "album": "the album ", "playlist": "the playlist "}[kind] + best["name"] + by

    async def liked(self):
        tracks = [i["track"]["uri"] for i in (await self.call("GET", "/me/tracks", limit=50))["items"]]
        if not tracks:
            raise PlayerError("There are no liked songs on Spotify.")
        random.shuffle(tracks)
        return {"uris": tracks}

    async def play(self, device, body):
        await self.call("PUT", "/me/player/play", body, device_id=device)


class HomeAssistant:
    def __init__(self, url, token):
        self.url, self.token = url.rstrip("/"), token
        self.http = None

    @property
    def configured(self):
        return bool(self.url and self.token)

    async def _call(self, method, path, body=None):
        try:
            async with self.http.request(method, self.url + path, json=body, timeout=TIMEOUT,
                                         headers={"Authorization": f"Bearer {self.token}"}) as r:
                if r.status >= 400:
                    raise PlayerError(f"Home Assistant said no: {(await r.text())[:200]}")
                return await r.json()
        except (aiohttp.ClientError, TimeoutError) as e:
            raise PlayerError(f"Home Assistant can't be reached: {e or type(e).__name__}") from e

    async def media(self, service, entity, **data):
        await self._call("POST", f"/api/services/media_player/{service}", {"entity_id": entity, **data})

    async def state(self, entity):
        return await self._call("GET", f"/api/states/{entity}")


class Home:
    """The receiver in the living room, by whichever way reaches it."""

    def __init__(self, spotify, ha, device, avr, heos, favorite, phones=(), phone_types=("Smartphone",),
                 phone_resume=True, wake_seconds=25):
        self.spotify, self.ha = spotify, ha
        self.device_name, self.avr, self.heos, self.favorite = device, avr, heos, favorite
        self.phones = {p.lower() for p in phones}
        self.phone_types = {t.lower() for t in phone_types}
        self.phone_resume, self.wake_seconds = phone_resume, wake_seconds

    def is_phone(self, device):
        return device.get("name", "").lower() in self.phones or device.get("type", "").lower() in self.phone_types

    async def receiver(self):
        """The receiver's Spotify id. Turned on through Home Assistant if Spotify doesn't see it."""
        found = await self.spotify.device(self.device_name)
        if not found and self.ha.configured and self.avr:
            await self.ha.media("turn_on", self.avr)
            until = time.monotonic() + self.wake_seconds
            while not found and time.monotonic() < until:
                await asyncio.sleep(2)
                found = await self.spotify.device(self.device_name)
        if not found:
            raise PlayerError(f"Spotify can't see {self.device_name}.")
        return found

    async def play_url(self, url):
        await self.ha.media("play_media", self.heos, media_content_type="url", media_content_id=url)

    async def radio(self, query=""):
        """A HEOS favorite: the one named, or the default."""
        if not (self.ha.configured and self.heos):
            raise PlayerError("The receiver isn't set up, so there is no radio.")
        name = self.favorite
        asked = set(re.findall(r"[a-z0-9]+", query.lower())) - {"play", "sirius", "xm", "siriusxm", "radio", "the", "on"}
        if asked:
            sources = (await self.ha.state(self.heos)).get("attributes", {}).get("source_list") or []
            name = next((s for s in sources if asked <= set(re.findall(r"[a-z0-9]+", s.lower()))), name)
        if not name:
            raise PlayerError("No radio favorite is set.")
        await self.ha.media("play_media", self.heos, media_content_type="favorite", media_content_id=name)
        return name

    async def resume(self):
        """Carry on with what Spotify was playing, moved from the phone to the receiver. None if there is nothing."""
        now = await self.spotify.call("GET", "/me/player")
        item, device = now.get("item"), now.get("device") or {}
        if not item or self.is_phone(device) and not self.phone_resume:
            return None
        await self.spotify.call("PUT", "/me/player", {"device_ids": [await self.receiver()], "play": True})
        return item["name"]

    async def stop(self):
        """Quiet at home. A phone someone is listening to is left alone."""
        stopped, problems = [], []
        if self.spotify.configured:
            try:
                now = await self.spotify.call("GET", "/me/player")
                if now.get("is_playing") and not self.is_phone(now.get("device") or {}):
                    await self.spotify.call("PUT", "/me/player/pause")
                    stopped.append("Spotify")
            except PlayerError as e:
                problems.append(str(e))
        if self.ha.configured and self.heos:
            try:
                if (await self.ha.state(self.heos)).get("state") == "playing":
                    await self.ha.media("media_stop", self.heos)
                    stopped.append("the receiver")
            except PlayerError as e:
                problems.append(str(e))
        if problems and not stopped:
            raise PlayerError(" ".join(problems))
        return stopped
