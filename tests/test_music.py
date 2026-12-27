"""Run with: python3 -m unittest discover tests

Needs music/requirements.txt installed and is skipped without it. Spotify, Home Assistant and YouTube are stand-ins.
"""

import asyncio
import importlib.util
import logging
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "music"))
try:
    from aiohttp import web
    from aiohttp.test_utils import TestClient, TestServer
    import library
    import players
    import wishes
    spec = importlib.util.spec_from_file_location("music_server", ROOT / "music" / "server.py")
    music = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(music)
except ImportError:
    raise unittest.SkipTest("music/requirements.txt is not installed")

logging.disable(logging.CRITICAL)
FILES = ["Portal/01 - GLaDOS - Still Alive.mp3", "Portal/GLaDOS - Still Alive (Remix).flac", "Portal/cover.jpg",
         "Tim Maia/Você.m4a", "Queen/Queen - Radio Ga Ga.mp3", "The Band/The Band - Help Me.mp3"]


class Find(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        for name in FILES:
            path = self.folder / "music" / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"not really a song")
        self.library = library.Library(self.folder / "music", self.folder / "library.json")
        self.library.scan()

    def test_find(self):
        for query, expected in {
            "still alive": FILES[0], "toca Still Alive por favor": FILES[0], "Still Alive by GLaDOS": FILES[0],
            "GLaDOS - Still Alive": FILES[0], "still alive remix": FILES[1], "voce do tim maia": FILES[3],
            "radio ga ga": FILES[4], "still alive by queen": None, "": None, "never gonna give you up": None,
        }.items():
            with self.subTest(query):
                found = self.library.find(query)
                self.assertEqual(found and found["path"], expected)

    def test_pick(self):
        for _ in range(20):
            self.assertIn(self.library.pick("glados")["path"], FILES[:2])
            self.assertEqual(self.library.pick("glados", [FILES[1], FILES[0]])["path"], FILES[1])   # not the latest
        self.assertEqual(self.library.pick("queen", [FILES[4]])["path"], FILES[4])                  # the only one
        self.assertEqual(len({self.library.pick()["path"] for _ in range(200)}), 5)
        self.assertIsNone(self.library.pick("abba"))

    def test_scan_reads_only_what_changed_and_survives_an_unmounted_share(self):
        again = library.Library(self.folder / "music", self.folder / "library.json")
        self.assertEqual(len(again.tracks), 5)
        with mock.patch.object(library, "read_tags", side_effect=AssertionError):
            self.assertEqual(again.scan(), 5)
        gone = library.Library(self.folder / "nowhere", self.folder / "library.json")
        self.assertEqual(gone.scan(), 5)


class Service(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        folder = Path(folder.name)
        (folder / "music").mkdir()
        (folder / "music" / "GLaDOS - Still Alive.mp3").write_bytes(b"la la la")
        self.calls = []
        self.results = {"track": [{"uri": "spotify:other", "name": "First suggestion", "artists": [{"name": "Nobody"}]},
                                  {"uri": "spotify:x", "name": "Another Song", "artists": [{"name": "Someone"}]}],
                        "artist": [{"uri": "spotify:artist", "name": "Someone"}], "playlist": [None, {"uri": "spotify:jazz", "name": "Jazz Classics"}]}
        self.avr = {"state": "playing", "attributes": {"source": "NET", "volume_level": 0.3}}
        self.heos = {"state": "playing", "attributes": {"source_list": ["SiriusXM Chill", "Octane"]}}
        self.playing, self.comes_back = {}, False
        self.queue = []                       # the receiver's own
        self.by_hand, self.context = [], []   # what Spotify plays next
        self.login, self.refreshed_with = {"access_token": "t", "expires_in": 3600}, []
        self.devices = [{"id": "avr", "name": "Home Theater", "type": "AVR"}]
        fake = web.Application()

        async def anything(request):
            body = await request.json() if request.method in ("POST", "PUT") and "token" not in request.path and request.can_read_body else None
            path = request.path
            self.calls.append((request.method, path, body, dict(request.query)))
            if path == "/token":
                self.refreshed_with.append((await request.post())["refresh_token"])
                return web.json_response(self.login, status=400 if "error" in self.login else 200)
            if path == "/v1/me/player/devices":
                return web.json_response({"devices": self.devices})
            if path == "/v1/me/player" and request.method == "GET":
                return web.json_response(self.playing) if self.playing else web.Response(status=204)
            if path == "/v1/me/player/queue":
                return web.json_response({"queue": [{"uri": u} for u in self.by_hand + self.context]})
            if path == "/v1/me/player/next":
                title = (self.by_hand or self.context).pop(0)
                self.playing["item"] = {"uri": title, "name": title, "artists": []}
            if path == "/v1/me/player/play" and self.playing and body and body.get("uris"):
                self.context, self.playing["item"] = [], {"uri": body["uris"][0], "name": body["uris"][0], "artists": []}
            if path == "/v1/search":
                return web.json_response({k + "s": {"items": self.results.get(k, [])} for k in request.query["type"].split(",")})
            if path == "/v1/me/tracks":
                return web.json_response({"items": [{"track": {"uri": "spotify:liked"}}]})
            if path.startswith("/v1/"):
                return web.Response(status=204)
            if path == "/api/services/media_player/turn_on":
                self.devices = [{"id": "avr", "name": "Home Theater", "type": "AVR"}]
            if path == "/v1/me/player/pause":
                self.playing["is_playing"] = self.comes_back
                self.comes_back = False
            if path == "/api/services/heos/get_queue":
                return web.json_response({"service_response": {body["entity_id"]: {"queue": self.queue}}})
            if path.startswith("/api/states/"):
                return web.json_response(self.avr if path.endswith("avr") else self.heos)
            return web.json_response([])

        fake.router.add_route("*", "/{x:.*}", anything)
        server = TestServer(fake)
        await server.start_server()
        self.addAsyncCleanup(server.close)
        base = str(server.make_url("")).rstrip("/")
        self.enterContext(mock.patch.object(players.Spotify, "API", base + "/v1"))
        self.enterContext(mock.patch.object(players.Spotify, "ACCOUNTS", base + "/token"))
        self.music = music.Music({
            "MUSIC_TOKEN": "secret", "MUSIC_DIR": str(folder / "music"), "TEMP_DIR": str(folder / "temp"), "DATA_DIR": str(folder),
            "HA_URL": base, "HA_TOKEN": "h", "HEOS_ENTITY": "media_player.heos", "AVR_ENTITY": "media_player.avr",
            "HEOS_DEFAULT_FAVORITE": "Octane", "SPOTIFY_CLIENT_ID": "a", "SPOTIFY_CLIENT_SECRET": "b", "SPOTIFY_REFRESH_TOKEN": "c"})
        self.music.library.scan()
        self.client = TestClient(TestServer(music.make_app(self.music)))
        await self.client.start_server()
        self.addAsyncCleanup(self.client.close)

    async def post(self, path, **body):
        r = await self.client.post(path, json=body, headers={"Authorization": "Bearer secret"})
        return await r.json()

    def sent(self, method, path):
        return [body for m, p, body, _ in self.calls if (m, p) == (method, path)]

    async def test_token(self):
        self.assertEqual((await self.client.post("/play", json={})).status, 401)
        self.assertEqual((await self.client.get("/openapi.json")).status, 401)
        self.assertEqual((await self.client.get("/status")).status, 200)

    async def test_discord_gets_a_link_to_the_file(self):
        answer = await self.post("/play", query="still alive", source="discord", requester="Ana")
        self.assertEqual((answer["ok"], answer["title"], answer["from"]), (True, "Still Alive by GLaDOS", "library"))
        path = "/files/" + answer["url"].rsplit("/", 1)[1]
        self.assertEqual(await (await self.client.get(path)).read(), b"la la la")
        self.assertEqual((await self.client.get("/files/../library.json")).status, 401)
        self.assertEqual((await self.client.get("/files/guess")).status, 404)
        self.music.links = {k: (p, 0) for k, (p, _) in self.music.links.items()}
        self.assertEqual((await self.client.get(path)).status, 404)

    async def test_radio(self):
        answer = await self.post("/radio", query="", avoid=["GLaDOS - Still Alive.mp3"])
        self.assertEqual((answer["id"], answer["title"]), ("GLaDOS - Still Alive.mp3", "Still Alive by GLaDOS"))
        # A link that is still in use keeps working.
        key = answer["url"].rsplit("/", 1)[1]
        path, until = self.music.links[key]
        self.music.links[key] = (path, until - 3600)
        self.assertEqual((await self.client.get(f"/files/{key}")).status, 200)
        self.assertGreater(self.music.links[key][1], until - 60)
        answer = await self.post("/radio", query="abba")
        self.assertEqual((answer["ok"], answer["message"]), (False, "The library has nothing for abba."))

    async def test_discord_downloads_what_the_library_lacks(self):
        def fake(query, folder, longest, suffix):
            path = Path(folder) / "x.m4a"
            path.write_bytes(b"new")
            return path, "Downloaded"

        with mock.patch.object(music, "download", fake):
            answer = await self.post("/play", query="something else", source="discord")
        self.assertEqual((answer["title"], answer["from"]), ("Downloaded", "download"))

    async def test_home_library_first_then_spotify(self):
        answer = await self.post("/play", query="still alive", source="home_assistant")
        self.assertEqual(answer["from"], "library")
        sent = self.sent("POST", "/api/services/media_player/play_media")[0]
        self.assertEqual((sent["entity_id"], sent["media_content_type"]), ("media_player.heos", "url"))
        self.assertLess(len(sent["media_content_id"]), 255)
        answer = await self.post("/play", query="another song", source="minecraft")
        self.assertEqual(answer["message"], "Playing Another Song by Someone on Home Theater.")
        self.assertEqual(self.sent("PUT", "/v1/me/player/play"), [{"uris": ["spotify:x"]}])
        await self.post("/play", query="music by Someone", source="minecraft")
        self.assertEqual(self.sent("PUT", "/v1/me/player/play")[1], {"context_uri": "spotify:artist"})

    async def test_places_services_and_volume_in_their_words(self):
        for query, device, message in (
                ("still alive on the AVR", "", "Playing Still Alive by GLaDOS from the library on the receiver."),
                ("another song on spotify", "", "Playing Another Song by Someone on Home Theater."),
                ("another song", "Spotify", "Playing Another Song by Someone on Home Theater."),
                ("another song", "AVR", "Playing Another Song by Someone on Home Theater."),
                ("still alive", "the home theater", "Playing Still Alive by GLaDOS from the library on the receiver."),
                ("jazz music", "", "Playing the playlist Jazz Classics on Home Theater."),
                ("some jazz on the home theater", "", "Playing the playlist Jazz Classics on Home Theater."),
                ("still alive on the home theater at 35", "", "Playing Still Alive by GLaDOS from the library on the receiver. The volume is now 35."),
                ("another song from my library", "", "another song isn't in the library. Nothing was started. They can ask for it from Spotify."),
                ("another song", "Laptop", "Spotify can't see a device called Laptop. It has to be on with Spotify open.")):
            with self.subTest(query, device=device):
                self.assertEqual((await self.post("/play_music", query=query, device=device))["result"], message)

    def test_reading_wishes(self):
        for text, query, source, volume in (
                ("Video Killed the Radio Star", "Video Killed the Radio Star", "", None), ("Take me home", "Take me home", "", None),
                ("spotify", "", "spotify", None), ("music on the AVR", "", "", None), ("creep, volume 40", "creep", "", 40),
                ("Play Artemasus Potify.", "Artemasus", "spotify", None), ("I like the way you kiss me from Spotify.", "I like the way you kiss me", "spotify", None),
                ("play Creep by Radiohead on Spotify on the home theater at 30%", "Creep by Radiohead", "spotify", 30)):
            with self.subTest(text):
                self.assertEqual(wishes.read(text), wishes.Wish(query, source, volume))

    def test_choosing(self):
        def song(name, artist):
            return {"name": name, "artists": [{"name": artist}]}

        songs = [song("Creep", "TLC"), song("Creep (Karaoke Version)", "Radiohead Tribute"), song("Creep - Live", "Radiohead"), song("Creep", "Radiohead")]
        for query, kind, best in (("creep by radiohead", "track", songs[3]), ("crepe by radio head", "track", songs[3]), ("creep", "track", songs[0]),
                                  ("creep radiohead live", "track", songs[2]), ("radiohead", "artist", {"name": "Radiohead"})):
            with self.subTest(query):
                self.assertEqual(wishes.choose({"track": songs, "artist": [{"name": "Radiohead"}]}, *wishes.split(query)), (kind, best))
        misheard = {"track": [song("Artemis", "Lindsey Stirling")], "artist": [{"name": "Artemis"}, {"name": "Artemas"}]}
        self.assertEqual(wishes.choose(misheard, "", "Artemasus", ""), ("artist", {"name": "Artemas"}))

    async def test_skip_and_clear(self):
        def on(song, **more):
            return {"is_playing": True, "item": {"uri": song, "name": song, "artists": []}, "progress_ms": 5000,
                    "device": {"id": "avr", "name": "Home Theater", "type": "AVR"}, **more}

        self.enterContext(mock.patch.object(players.asyncio, "sleep", mock.AsyncMock()))
        self.assertIn("can't be skipped", (await self.post("/skip"))["message"])        # a radio station
        self.assertEqual((await self.post("/clear"))["message"], "Nothing else is queued.")
        self.heos["attributes"] |= {"supported_features": 48, "media_title": "Track 2"}
        self.assertEqual((await self.post("/skip_song", direction="previous"))["result"], "Went back. Now playing Track 2.")
        # Library songs in the receiver's own queue, which doesn't offer to skip them.
        self.queue = [{"queue_id": n, "song": "Url Stream"} for n in (1, 2, 3)]
        self.heos["attributes"] |= {"supported_features": 0, "media_queue_id": 2, "media_title": "Url Stream"}
        self.assertEqual((await self.post("/skip"))["message"], "Skipped.")
        self.assertEqual(self.sent("POST", "/api/services/media_player/play_media")[-1]["media_content_id"], "3")
        self.assertIn("without 2 songs", (await self.post("/clear"))["message"])
        self.assertEqual(self.sent("POST", "/api/services/heos/remove_from_queue")[-1]["queue_ids"], [1, 3])
        self.heos["attributes"]["media_queue_id"] = 3
        self.assertEqual((await self.post("/skip"))["message"], "There is no song after this one.")
        self.heos["attributes"]["media_queue_id"] = None        # the radio plays, the queue waits
        self.assertIn("queue is empty", (await self.post("/clear"))["message"])
        self.assertTrue(self.sent("POST", "/api/services/media_player/clear_playlist"))
        self.queue = []
        # Spotify: by hand she queued one and two, and the album goes on with three.
        self.playing, self.by_hand, self.context = on("now"), ["one", "two"], ["three"]
        self.assertEqual((await self.post("/skip"))["message"], "Skipped. Now playing one.")
        self.by_hand = ["two"]
        self.calls.clear()
        self.assertEqual((await self.post("/clear_queue"))["result"], "The queue is empty. Only one is left.")
        self.assertEqual((self.by_hand, self.context, self.playing["item"]["name"]), ([], [], "one"))
        self.assertGreaterEqual(self.sent("PUT", "/v1/me/player/play")[-1]["position_ms"], 5000)
        self.assertEqual([m["is_volume_muted"] for m in self.sent("POST", "/api/services/media_player/volume_mute")], [True, False])
        self.assertEqual((await self.post("/clear"))["message"], "Nothing is queued.")
        self.heos["state"] = "idle"
        self.playing, self.context = on("now", device={"id": "p", "name": "Phone", "type": "Smartphone"}), ["three"]
        self.assertIn("left alone", (await self.post("/clear"))["message"])
        self.assertEqual(self.context, ["three"])

    async def test_what_is_playing(self):
        async def says():
            return (await self.post("/now_playing"))["result"]

        self.assertEqual(await says(), "The receiver is playing something from NET, but it doesn't tell what.")
        await self.post("/play", query="still alive", source="home_assistant")
        self.assertEqual(await says(), "Playing Still Alive by GLaDOS from the library on the receiver.")
        self.heos["attributes"] |= {"media_title": "Song", "media_artist": "Band", "media_channel": "Octane"}
        self.assertEqual(await says(), "Playing Song by Band on Octane on the receiver.")
        self.playing = {"is_playing": True, "item": {"name": "Hit", "artists": [{"name": "Star"}]}, "device": {"name": "Home Theater", "type": "AVR"}}
        self.assertEqual(await says(), "Playing Hit by Star from Spotify on the receiver.")
        self.avr["attributes"] |= {"source": "PS3", "media_title": "PS3"}
        self.assertEqual(await says(), "The receiver is on PS3. It doesn't tell what is playing there.")
        self.avr["state"], self.playing = "off", {}
        self.assertEqual(await says(), "The receiver is off.")

    async def test_volume(self):
        async def ask(**body):
            return (await self.post("/set_volume", **body))["result"]

        def sent():
            return [b["volume_level"] for b in self.sent("POST", "/api/services/media_player/volume_set")]

        self.assertEqual(await ask(), "The volume is 30.")
        self.assertEqual([await ask(level="35%"), await ask(change="up"), await ask(change="quieter")],
                         ["The volume is now 35.", "The volume is now 35.", "The volume is now 25."])
        self.assertEqual(sent(), [0.35, 0.35, 0.25])
        self.assertEqual([await ask(level=40, change="up"), await ask(level=3, change="down")], ["The volume is now 40.", "The volume is now 27."])
        self.calls.clear()
        self.assertIn("limit of 60", await ask(level=235))              # "35", misheard
        self.assertIn("much louder", await ask(level=55))
        self.assertIn("much louder", await ask(level=55))               # at once: that was her, not them
        self.assertEqual(sent(), [])
        self.music.home.doubted = (55, self.music.home.doubted[1] - 10)
        self.assertEqual(await ask(level=55), "The volume is now 55.")
        self.assertEqual(await ask(change="mute"), "The receiver is muted.")
        self.avr["state"] = "off"
        self.assertIn("is off", await ask(level=20))

    async def test_receiver_is_turned_on_when_spotify_cannot_see_it(self):
        self.devices = []
        with mock.patch.object(players.asyncio, "sleep", mock.AsyncMock()):
            answer = await self.post("/play", query="another song", source="home_assistant")
        self.assertTrue(answer["ok"], answer)
        self.assertEqual(len(self.sent("POST", "/api/services/media_player/turn_on")), 1)

    async def test_radio(self):
        for query, station in {"Sirius XM": "Octane", "sirius xm chill": "SiriusXM Chill"}.items():
            self.assertEqual((await self.post("/play_music", query=query, device="home theater"))["result"], f"Playing {station} on the receiver.")

    async def test_nothing_named(self):
        self.assertEqual((await self.post("/play", source="home_assistant"))["action"], "radio")
        self.playing = {"is_playing": True, "item": {"name": "Paused song"}, "device": {"name": "Phone", "type": "Smartphone"}}
        self.assertEqual((await self.post("/play", source="home_assistant"))["message"], "Resuming Paused song on Home Theater.")
        self.assertEqual(self.sent("PUT", "/v1/me/player"), [{"device_ids": ["avr"], "play": True}])

    async def test_stop_leaves_the_phone_alone(self):
        self.playing = {"is_playing": True, "item": {}, "device": {"name": "Phone", "type": "Smartphone"}}
        self.assertEqual((await self.post("/stop"))["message"], "Stopped the receiver.")
        self.playing["device"] = {"name": "Home Theater", "type": "AVR"}
        self.comes_back = True
        self.calls.clear()
        with mock.patch.object(players.asyncio, "sleep", mock.AsyncMock()):
            self.assertEqual((await self.post("/stop_music"))["result"], "Stopped Spotify.")
        self.assertEqual(len(self.sent("PUT", "/v1/me/player/pause")), 2)
        self.assertEqual(self.sent("POST", "/api/services/media_player/media_stop"), [])   # it could start Spotify again
        self.assertIn("only just stopped", (await self.post("/play_music"))["result"])

    async def test_stop_ends_what_is_starting(self):
        waiting, home = asyncio.Event(), self.music.home

        async def slow(*_):
            waiting.set()
            await asyncio.sleep(30)

        self.playing = {}
        with mock.patch.object(home, "resume", slow):
            play = asyncio.create_task(self.post("/play_music"))
            await waiting.wait()
            await self.post("/stop")
            self.assertIn("asked to stop", (await play)["result"])
        waiting.clear()
        home.stopped_at = -1e9
        with mock.patch.object(home, "resume", slow):   # stopped in a Discord call: only what nobody named is dropped
            play = asyncio.create_task(self.post("/play_music"))
            await waiting.wait()
            await self.post("/stopped")
            self.assertIn("asked to stop", (await play)["result"])
        self.assertIn("only just stopped", (await self.post("/play_music"))["result"])
        self.assertIn("Playing Still Alive", (await self.post("/play_music", query="still alive"))["result"])
        # The radio came on after the stop, because the receiver is slow.
        stops, naps = [[], [], [], ["the receiver"], [], ["the receiver"], []], mock.AsyncMock()
        with mock.patch.object(home, "_stop", mock.AsyncMock(side_effect=stops)) as stop, mock.patch.object(players.asyncio, "sleep", naps):
            home.expect_music()
            self.assertEqual(await home.stop(), ["the music that was starting"])
            hushing = home.hushing
            await asyncio.wait([hushing])
            self.assertEqual(stop.await_count, 6)
        # Asking for music again ends the watch.
        home.hushing = asyncio.create_task(asyncio.sleep(30))
        watch = home.hushing
        home.expect_music()
        await asyncio.wait([watch])
        self.assertTrue(watch.cancelled())

    async def test_spotify_replaces_the_login(self):
        spotify = self.music.spotify
        self.login["refresh_token"] = "newer"
        await asyncio.gather(spotify.liked(), spotify.liked())
        self.assertEqual(self.refreshed_with, ["c"])                    # once, though two asked
        self.assertEqual(spotify.file.stat().st_mode & 0o777, 0o600)

        def restarted(token):
            return players.Spotify("a", "b", token, spotify.file).refresh_token

        self.assertEqual(restarted("c"), "newer")
        self.assertEqual(restarted("signed in again"), "signed in again")
        spotify.file.write_text("{broken")
        self.assertEqual(restarted("c"), "c")

    async def test_spotify_login_expired(self):
        self.login = {"error": "invalid_grant", "error_description": "Refresh token expired"}
        with self.assertRaisesRegex(players.PlayerError, "sign in to Spotify again"):
            await self.music.spotify.liked()


if __name__ == "__main__":
    unittest.main()
