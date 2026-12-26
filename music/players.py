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


NETWORK = {"net", "network", "heos", "heos music", "online music", "spotify", "spotify connect"}   # inputs that HEOS and Spotify play on


PREVIOUS_TRACK, NEXT_TRACK = 16, 32   # bits of supported_features in Home Assistant


class PlayerError(Exception):
    """It didn't work. The text is for the person who asked."""


def by(title, artist):
    return f"{title} by {artist}" if artist else title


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

    async def ask(self, domain, service, entity):
        """What a service answers about one entity."""
        answer = await self._call("POST", f"/api/services/{domain}/{service}?return_response", {"entity_id": entity})
        return ((answer.get("service_response") if isinstance(answer, dict) else None) or {}).get(entity) or {}

    async def remove_from_queue(self, entity, ids):
        await self._call("POST", "/api/services/heos/remove_from_queue", {"entity_id": entity, "queue_ids": ids})

    async def state(self, entity):
        return await self._call("GET", f"/api/states/{entity}")


class Home:
    """The receiver in the living room, by whichever way reaches it."""

    def __init__(self, spotify, ha, device, avr, heos, favorite, phones=(), phone_types=("Smartphone",),
                 phone_resume=True, wake_seconds=25, volume_max=60, volume_jump=20, volume_step=5):
        self.spotify, self.ha = spotify, ha
        self.device_name, self.avr, self.heos, self.favorite = device, avr, heos, favorite
        self.phones = {p.lower() for p in phones}
        self.phone_types = {t.lower() for t in phone_types}
        self.phone_resume, self.wake_seconds = phone_resume, wake_seconds
        self.volume_max, self.volume_jump, self.volume_step = volume_max, volume_jump, volume_step
        self.doubted = (None, 0)      # a volume she asked about, and when
        self.stopped_at = self.started_at = -1e9
        self.hushing = None           # stops music that still comes on after a stop
        self.library_title = ""       # HEOS shows no title for our own files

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

    async def play_url(self, url, title=""):
        self.library_title = title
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

    async def spotify_now(self):
        """(what Spotify says it's doing, whether that is on the receiver)."""
        now = await self.spotify.call("GET", "/me/player") if self.spotify.configured else {}
        return now, ((now.get("device") or {}).get("name") or "").lower() == self.device_name.lower()

    def expect_music(self):
        """Someone wants music now, so an earlier stop no longer counts."""
        self.started_at = time.monotonic()
        if self.hushing:
            self.hushing.cancel()
            self.hushing = None

    async def stop(self):
        """Quiet at home. A phone someone is listening to is left alone."""
        self.stopped_at = time.monotonic()
        stopped = await self._stop()
        # The receiver takes up to ten seconds to start a radio station. Until then there is nothing to stop.
        if self.stopped_at - self.started_at < 15:
            if self.hushing:
                self.hushing.cancel()
            self.hushing = asyncio.create_task(self._hush())
            stopped = stopped or ["the music that was starting"]
        return stopped

    async def _hush(self):
        times = 0
        for _ in range(6):
            await asyncio.sleep(2)
            try:
                if late := await self._stop():
                    log.info("Stopped %s, which started after the stop", " and ".join(late))
                    times += 1
                    if times == 2:
                        return
            except PlayerError as e:
                log.warning("After the stop: %s", e)

    async def _stop(self):
        stopped, problems = [], []
        try:
            now, here = await self.spotify_now()
            if now.get("is_playing") and not self.is_phone(now.get("device") or {}):
                await self.spotify.call("PUT", "/me/player/pause")
                stopped.append("Spotify")
                await asyncio.sleep(2)
                now, here = await self.spotify_now()
                if now.get("is_playing") and not self.is_phone(now.get("device") or {}):   # it carried on, or came back
                    await self.spotify.call("PUT", "/me/player/pause")
        except PlayerError as e:
            here = False
            problems.append(str(e))
        # What the receiver plays from Spotify is stopped by Spotify. A second command to the receiver could start it again.
        if self.ha.configured and self.heos and not (stopped and here):
            try:
                if (await self.ha.state(self.heos)).get("state") == "playing":
                    try:
                        await self.ha.media("media_stop", self.heos)
                    except PlayerError:   # some sources can only be paused
                        await self.ha.media("media_pause", self.heos)
                    stopped.append("the receiver")
            except PlayerError as e:
                problems.append(str(e))
        if problems and not stopped:
            raise PlayerError(" ".join(problems))
        return stopped

    @property
    def just_stopped(self):
        return time.monotonic() - self.stopped_at < 8

    async def skip(self, back=False):
        """The next song, or the one before. Returns what happened, as a sentence."""
        now, _ = await self.spotify_now()
        if now.get("is_playing") and not self.is_phone(now.get("device") or {}):
            before = (now.get("item") or {}).get("uri")
            await self.spotify.call("POST", "/me/player/" + ("previous" if back else "next"))
            for _ in range(5):   # Spotify takes a moment to tell the new song
                await asyncio.sleep(1)
                now, _ = await self.spotify_now()
                if (now.get("item") or {}).get("uri") != before:
                    break
            if not now.get("is_playing"):
                return "Skipped, and that was the last song. Nothing is playing now."
            if (now.get("item") or {}).get("uri") == before:
                return "The song starts again." if back else "Spotify stayed on the same song, so there may be nothing after it."
            return f"{'Went back' if back else 'Skipped'}. Now playing {self.song(now)}."
        heos = await self.ha.state(self.heos) if self.ha.configured and self.heos else {}
        if heos.get("state") != "playing":
            raise PlayerError("No music is playing, so there is nothing to skip.")
        # Library songs are in the receiver's own queue, but it doesn't always offer to skip them, so go to the next number.
        queue, at = await self._receiver_queue(heos)
        to = None if at is None else at + (-1 if back else 1)
        if to is not None and 0 <= to < len(queue):
            await self.ha.media("play_media", self.heos, media_content_type="queue", media_content_id=str(queue[to]["queue_id"]))
        elif (heos.get("attributes") or {}).get("supported_features", 0) & (PREVIOUS_TRACK if back else NEXT_TRACK):
            await self.ha.media("media_previous_track" if back else "media_next_track", self.heos)
        elif queue and at is not None:
            raise PlayerError(f"There is no song {'before' if back else 'after'} this one.")
        else:
            raise PlayerError("What is playing can't be skipped. It is a radio station or a single song. Ask for something else instead.")
        self.library_title = ""   # it was the song before
        await asyncio.sleep(2)
        title = ((await self.ha.state(self.heos)).get("attributes") or {}).get("media_title")
        return f"{'Went back' if back else 'Skipped'}." + (f" Now playing {title}." if title and title.lower() != "url stream" else "")

    async def _receiver_queue(self, heos):
        """(the songs in the receiver's own queue, the place of the one that plays or None)."""
        try:
            queue = (await self.ha.ask("heos", "get_queue", self.heos)).get("queue") or []
        except PlayerError as e:
            log.warning("The receiver's queue: %s", e)
            return [], None
        current = (heos.get("attributes") or {}).get("media_queue_id")
        return queue, next((i for i, song in enumerate(queue) if song.get("queue_id") == current), None)

    async def clear(self):
        """Forget what comes next, and keep the song that is on."""
        now, here = await self.spotify_now()
        item, device, on_spotify = now.get("item") or {}, now.get("device") or {}, here and now.get("is_playing")
        heos = await self.ha.state(self.heos) if self.ha.configured and self.heos and not on_spotify else {}
        plays, (queue, at) = heos.get("state") == "playing", await self._receiver_queue(heos) if heos else ([], None)
        if queue and (at is None or not plays):   # nobody hears these now
            await self.ha.media("clear_playlist", self.heos)
            return "The receiver's queue is empty now."
        if len(queue) > 1:
            others = [song["queue_id"] for i, song in enumerate(queue) if i != at]
            await self.ha.remove_from_queue(self.heos, others)
            return f"The queue is empty now, without {len(others)} song{'s' * (len(others) != 1)}. This song plays to its end."
        if plays:
            return "Nothing else is queued."
        if now.get("is_playing") and self.is_phone(device):
            raise PlayerError(f"Spotify is playing on {device.get('name') or 'a phone'}, so its queue was left alone.")
        if not item.get("uri") or not device.get("id") or self.is_phone(device):
            return "Nothing is queued."
        # Spotify has no command for this. Playing only this song, from where it is, drops the album or playlist around it. Songs that someone put in
        # the queue by hand survive that, and can only be skipped one by one, so that happens without sound.
        before = await self._queued(item["uri"])
        if not before:
            return "Nothing is queued."
        quiet = here and self.ha.configured and self.avr
        was_muted = quiet and (await self.ha.state(self.avr)).get("attributes", {}).get("is_volume_muted")
        started = time.monotonic()
        if quiet and not was_muted:
            await self.ha.media("volume_mute", self.avr, is_volume_muted=True)
        try:
            async def only_this():
                spent = (time.monotonic() - started) * 1000 if now.get("is_playing") else 0
                await self.spotify.play(device["id"], {"uris": [item["uri"]], "position_ms": int((now.get("progress_ms") or 0) + spent)})
                await asyncio.sleep(1)

            await only_this()
            left = []
            for uri in await self._queued(item["uri"]):
                if uri not in before:
                    break
                left.append(uri)
            for _ in left:
                await self.spotify.call("POST", "/me/player/next")
                await asyncio.sleep(0.4)
            if left:
                await only_this()
            if not now.get("is_playing"):   # it was paused
                await self.spotify.call("PUT", "/me/player/pause")
        finally:
            if quiet and not was_muted:
                await self.ha.media("volume_mute", self.avr, is_volume_muted=False)
        if set(await self._queued(item["uri"])) & set(before):
            raise PlayerError("Spotify kept some songs in its queue. The Spotify app can clear them.")
        return f"The queue is empty. Only {self.song(now)} is left."

    async def _queued(self, current):
        """What Spotify plays after this song."""
        queue = (await self.spotify.call("GET", "/me/player/queue")).get("queue") or []
        return [i["uri"] for i in queue if i and i.get("uri") not in (None, current)]

    @staticmethod
    def song(now):
        track = now.get("item") or {}
        return by(track.get("name") or "something", ", ".join(a["name"] for a in track.get("artists") or []))

    async def playing(self):
        """What is playing at home, in a sentence or two."""
        said, problems, avr, heos, now, here = [], [], {}, {}, {}, False
        try:
            now, here = await self.spotify_now()
        except PlayerError as e:
            problems.append(str(e))
        if self.ha.configured:
            for entity, into in ((self.avr, avr), (self.heos, heos)):
                try:
                    into.update(await self.ha.state(entity) if entity else {})
                except PlayerError as e:
                    problems.append(str(e))
        shown, network = avr.get("attributes") or {}, heos.get("attributes") or {}
        source, off = shown.get("source") or "", avr.get("state") in ("off", "standby")
        track = now.get("item") or {}
        song = track.get("name") and by(track["name"], ", ".join(a["name"] for a in track.get("artists") or []))
        if off:
            said.append("The receiver is off.")
        elif source and source.lower() not in NETWORK:
            title = shown.get("media_title")
            if title and title != source:
                said.append(f"The receiver is on {source}, playing {by(title, shown.get('media_artist'))}.")
            else:
                said.append(f"The receiver is on {source}. It doesn't tell what is playing there.")
        elif now.get("is_playing") and here and song:
            said.append(f"Playing {song} from Spotify on the receiver.")
        elif heos.get("state") == "playing":
            title, station = network.get("media_title") or "", network.get("media_station") or network.get("media_channel") or ""
            ours = "/files/" in str(network.get("media_content_id")) or title.lower() in ("", "url stream")
            if ours and self.library_title:
                said.append(f"Playing {self.library_title} from the library on the receiver.")
            elif title or station:
                where = f" on {station}" if station and title and station != title else ""
                said.append(f"Playing {by(title or station, network.get('media_artist'))}{where} on the receiver.")
            else:
                said.append(f"The receiver is playing something from {source or 'the network'}, but it doesn't tell what.")
        elif avr or heos:
            said.append("Nothing is playing on the receiver.")
            if here and song:
                said.append(f"Spotify is paused at {song}.")
        if now.get("is_playing") and not here and song and not self.is_phone(now.get("device") or {}):
            said.append(f"Spotify is playing {song} on {now['device'].get('name') or 'another device'}.")
        if not said:
            raise PlayerError(" ".join(problems) or "The receiver isn't set up, so I can't tell what is playing.")
        return " ".join(said)

    async def volume(self, level=None, change=""):
        """Set the receiver's volume to a number, or turn it "up", "down", "mute" or "unmute". Loud surprises have to be said twice."""
        if not (self.ha.configured and self.avr):
            raise PlayerError("The receiver isn't set up, so the volume can't be changed.")
        now = await self.ha.state(self.avr)
        if now.get("state") in ("off", "standby", "unavailable", "unknown"):
            raise PlayerError(f"The receiver is {'off' if now['state'] in ('off', 'standby') else 'not answering'}. The volume was not changed.")
        if change in ("mute", "unmute"):
            await self.ha.media("volume_mute", self.avr, is_volume_muted=change == "mute")
            return "The receiver is muted." if change == "mute" else "The receiver is no longer muted."
        current = (now.get("attributes") or {}).get("volume_level")
        current = None if current is None else round(current * 100)
        if change and level is not None and level > 10:
            change = ""   # "turn it up to 30": a place to go, not a step
        if change:
            if current is None:
                raise PlayerError("The receiver doesn't tell its volume. Ask for a number.")
            step = abs(level or self.volume_step)
            level = max(current + (step if change == "up" else -step), 0)
            if change == "up" and level > self.volume_max:
                level = max(current, self.volume_max)
        elif level is None:
            return "The receiver doesn't tell its volume." if current is None else f"The volume is {current}."
        elif not 0 <= level <= self.volume_max:
            raise PlayerError(f"The volume was not changed, because {level} is over the limit of {self.volume_max}. Which number do you want?")
        elif level > (current or 0) + self.volume_jump:
            doubted, at = self.doubted
            if doubted != level or not 3 < time.monotonic() - at < 180:   # the same call again at once is the model, not the person
                self.doubted = (level, time.monotonic())
                raise PlayerError(f"The volume was not changed yet, because that is much louder than now. Do you really want it at {level}?")
        self.doubted = (None, 0)
        await self.ha.media("volume_set", self.avr, volume_level=level / 100)
        return f"The volume is now {level}."
