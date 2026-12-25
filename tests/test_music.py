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
        self.playing = {}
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
            if path == "/v1/search":
                item = {"uri": "spotify:x", "name": "Found", "artists": [{"name": "Someone"}]}
                return web.json_response({request.query["type"] + "s": {"items": [item]}})
            if path == "/v1/me/tracks":
                return web.json_response({"items": [{"track": {"uri": "spotify:liked"}}]})
            if path.startswith("/v1/"):
                return web.Response(status=204)
            if path == "/api/services/media_player/turn_on":
                self.devices = [{"id": "avr", "name": "Home Theater", "type": "AVR"}]
            if path.startswith("/api/states/"):
                return web.json_response({"state": "playing", "attributes": {"source_list": ["SiriusXM Chill", "Octane"]}})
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
        self.assertEqual(answer["message"], "Playing Found by Someone on Home Theater.")
        self.assertEqual(self.sent("PUT", "/v1/me/player/play"), [{"uris": ["spotify:x"]}])
        await self.post("/play", query="music by Someone", source="minecraft")
        self.assertEqual(self.sent("PUT", "/v1/me/player/play")[1], {"context_uri": "spotify:x"})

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
        self.assertEqual((await self.post("/stop_music"))["result"], "Stopped Spotify and the receiver.")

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
