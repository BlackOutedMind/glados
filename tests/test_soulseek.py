"""Run with: python3 -m unittest discover tests

Needs music/requirements.txt installed and is skipped without it.
"""

import logging
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "music"))
try:
    from aiohttp import ClientSession, web
    from aiohttp.test_utils import TestServer
    import soulseek
    from players import PlayerError
except ImportError:
    raise unittest.SkipTest("music/requirements.txt is not installed")

logging.disable(logging.CRITICAL)


def file(name, size=9, **more):
    return {"filename": name, "size": size, "code": 1, "isLocked": False, **more}


def person(username, *files, free=True, queue=0, speed=1000):
    return {"username": username, "files": list(files), "hasFreeUploadSlot": free, "queueLength": queue, "uploadSpeed": speed}


ALBUM = [file(rf"@@x\Music\Radiohead\In Rainbows\{n:02} - Song {n}.flac") for n in range(1, 11)]
RESPONSES = [
    person("live", file(r"m\Radiohead\Creep (Live).flac")),
    person("poor", file(r"m\Radiohead - Creep.mp3", bitRate=128)),
    person("busy", file(r"m\Radiohead\Creep.flac"), free=False, queue=50),
    person("good", file(r"m\Radiohead\Pablo Honey\02 Creep.mp3", bitRate=320, length=238), file(r"m\Radiohead\Creep.jpg")),
    person("other", file(r"m\Stone Temple Pilots\Creep.flac")),
    person("mix", file(r"m\Radiohead\Creep.flac", length=7200)),
]


class Choosing(unittest.TestCase):
    def test_song(self):
        found = soulseek.offers(RESPONSES, "Creep", "Radiohead", False)
        self.assertEqual([o.user for o in found], ["good", "busy", "poor", "live"])
        self.assertEqual([o.user for o in soulseek.offers(RESPONSES, "Creep live", "Radiohead", False)], ["live"])

    def test_album(self):
        found = soulseek.offers([person("half", *ALBUM[:5]), person("a", *ALBUM), person("b", *ALBUM, free=False), person("song", ALBUM[0])],
                                "In Rainbows", "Radiohead", True)
        self.assertEqual([(o.user, len(o.files)) for o in found], [("a", 10), ("b", 10), ("half", 5)])


class Fetching(unittest.IsolatedAsyncioTestCase):
    """Against a stand-in with slskd 0.26's paths and answers."""

    async def asyncSetUp(self):
        self.responses, self.outcome, self.asked, self.status = RESPONSES, {}, [], 201
        self.scans = 0
        routes = web.RouteTableDef()

        @routes.post("/api/v0/searches")
        async def search(request):
            if request.headers.get("X-API-Key") != "key":
                raise web.HTTPUnauthorized
            self.searched = await request.json()
            if self.status == 409:
                return web.json_response("The server connection must be connected and logged in", status=409)
            return web.json_response({"id": self.searched["id"]})

        @routes.get("/api/v0/searches/{id}")
        async def state(_):
            return web.json_response({"isComplete": True})

        @routes.get("/api/v0/searches/{id}/responses")
        async def responses(_):
            return web.json_response(self.responses)

        @routes.delete("/api/v0/searches/{id}")
        async def forget(_):
            return web.Response(status=204)

        @routes.post("/api/v0/transfers/downloads/{user}")
        async def enqueue(request):
            user = request.match_info["user"]
            self.asked.append((user, [f["filename"] for f in await request.json()]))
            return web.json_response({}, status=500 if self.outcome.get(user) == "offline" else 201)

        @routes.get("/api/v0/transfers/downloads/{user}")
        async def transfers(request):
            user = request.match_info["user"]
            names = next(files for name, files in self.asked if name == user)
            return web.json_response({"username": user, "directories": [{"directory": "x", "files": [
                {"id": str(i), "filename": n, "state": self.outcome.get(user, "Completed, Succeeded"), "bytesTransferred": 9, "requestedAt": "1"}
                for i, n in enumerate(names)]}]})

        app = web.Application()
        app.add_routes(routes)
        server = TestServer(app)
        await server.start_server()
        self.addAsyncCleanup(server.close)
        http = ClientSession()
        self.addAsyncCleanup(http.close)

        async def rescan():
            self.scans += 1

        self.library = SimpleNamespace(tracks=[{"title": "Karma Police", "artist": "Radiohead", "album": "OK Computer", "path": "a.mp3"},
                                               {"title": "Stand by Me", "artist": "Ben E. King", "album": "", "path": "b.mp3"}])
        self.fetcher = soulseek.Fetcher(soulseek.Slskd(str(server.make_url("")), "key", http), self.library, rescan)
        for name in ("POLL_SECONDS", "STALLED_SECONDS"):
            patch = mock.patch.object(soulseek, name, 0.01)
            patch.start()
            self.addCleanup(patch.stop)

    async def finish(self, key):
        for task in list(self.fetcher.tasks):
            await task
        return self.fetcher.wishes[key]

    async def test_the_next_person_is_asked_until_it_arrives(self):
        self.outcome = {"good": "Completed, Rejected", "busy": "offline"}
        key, message = await self.fetcher.fetch("Creep", "Radiohead")
        self.assertIn("It is downloading", message)
        self.assertEqual(self.searched["searchText"], "radiohead creep")
        wish = await self.finish(key)
        self.assertEqual((wish["state"], wish["message"]), ("done", "Creep by Radiohead is in the library now."))
        self.assertEqual([user for user, _ in self.asked], ["good", "busy", "poor"])
        self.assertEqual(self.scans, 1)

    async def test_nobody_sends_it(self):
        self.outcome = dict.fromkeys(("good", "busy", "poor", "live"), "Completed, Errored")
        key, _ = await self.fetcher.fetch("Creep", "Radiohead")
        self.assertEqual((await self.finish(key))["state"], "failed")
        self.outcome = dict.fromkeys(("good", "busy", "poor", "live"), "Queued, Remotely")   # stalls
        self.asked.clear()
        key, _ = await self.fetcher.fetch("Creep", "Radiohead")
        self.assertEqual((await self.finish(key))["state"], "failed")
        self.assertEqual(self.scans, 0)

    async def test_album(self):
        self.responses = [person("a/b", *ALBUM)]
        key, message = await self.fetcher.fetch("In Rainbows", "Radiohead", True)
        self.assertIn("the album In Rainbows by Radiohead, 10 songs", message)
        self.assertEqual((await self.finish(key))["state"], "done")
        self.assertEqual((self.asked[0][0], len(self.asked[0][1])), ("a/b", 10))

    async def test_nothing_is_started(self):
        self.assertEqual(await self.fetcher.fetch("karma police", "radiohead"),
                         ("", "Karma police by radiohead is already in the library. Nothing had to be downloaded."))
        for title, artist, status, words in (("Unheard", "Nobody", 201, "Nobody on Soulseek"), ("Creep", "Radiohead", 409, "isn't signed in"), ("", "Radiohead", 201, "Which song")):
            self.status = status
            with self.assertRaisesRegex(PlayerError, words):
                await self.fetcher.fetch(title, artist)
        self.fetcher.slskd.key = "wrong"
        with self.assertRaisesRegex(PlayerError, "refused the key"):
            await self.fetcher.fetch("Creep", "Radiohead")
        self.fetcher.slskd.key = ""
        with self.assertRaisesRegex(PlayerError, "isn't set up"):
            await self.fetcher.fetch("Creep", "Radiohead")
        self.assertEqual((self.asked, self.fetcher.wishes), ([], {}))


if __name__ == "__main__":
    unittest.main()
