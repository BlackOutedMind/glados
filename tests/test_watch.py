"""Run with: python3 -m unittest discover tests"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "todo"))
import watch  # noqa: E402


def title(name, kind="Series", year=None):
    return {"Id": f"{name} {kind} {year}", "Name": name, "Type": kind, "ProductionYear": year}


LIBRARY = [title("The Office", year=2005), title("The Office", year=2001), title("Breaking Bad"), title("Fargo"), title("Fargo", "Movie"),
           title("Alien", "Movie"), title("Aliens", "Movie"), title("Pokémon"), title("Star Trek: Picard"), title("It", "Movie")]


class Home:
    """Home Assistant with a Fire TV that is off."""

    def __init__(self, state="off", works=True):
        self.state, self.works, self.app, self.did, self.fire_tvs = state, works, None, [], ["media_player.fire"]
        self.receiver = "The receiver is now on FireTV."

    def call(self, path, body=None, timeout=15):
        if path == "/api/template":
            return self.fire_tvs
        if path == "/api/states/media_player.fire":
            return {"state": self.state, "attributes": {"app_id": self.app}}
        action = path.removeprefix("/api/services/")
        if action != "homeassistant/update_entity":
            self.did.append(action)
        if action == "media_player/turn_on":
            self.state = "idle"
        if action == "media_player/select_source" and self.works:
            self.app = body["source"]
        return []

    def script(self, name, timeout=15, **fields):
        self.did.append((name, fields["input"]))
        if isinstance(self.receiver, Exception):
            raise self.receiver
        return self.receiver


class Server(watch.Jellyfin):
    def __init__(self, signed_in=True):
        super().__init__("http://unused", "x")
        self.signed_in, self.played, self.asked, self.next_up = signed_in, None, [], []
        self.devices = [{"Id": "mine", "Name": "Fire", "AppName": "Jellyfin for Android TV"}, {"Id": "web", "Name": "Firefox", "AppName": "Jellyfin Web"}]

    def call(self, path, post=False, **query):
        self.asked.append((path, query))
        if path == "/Items":
            return {"Items": LIBRARY}
        if path == "/Devices":
            return {"Items": self.devices}
        if path == "/Sessions":
            app = {"Id": "tv", "Client": "Jellyfin for Android TV", "DeviceId": "mine", "UserId": "u", "SupportsMediaControl": True,
                   "LastActivityDate": "2026-12-26", "NowPlayingItem": {"Id": self.played}}
            return [{"Id": "nameless", "SupportsMediaControl": True, "UserId": "u"}, {**app, "Id": "browser", "DeviceId": "web"}, {**app, "Id": "friend", "DeviceId": "theirs"}, {**app, "Id": "old", "SupportsMediaControl": False}] + [app] * self.signed_in
        if path == "/Shows/NextUp":
            return {"Items": self.next_up}
        if path.endswith("/Episodes"):
            return {"Items": [{"Id": f"s{s}e{e}", "Name": f"Part {e}", "ParentIndexNumber": s, "IndexNumber": e, "UserData": {"Played": (s, e) == (2, 1)}}
                              for s in (0, 1, 2) for e in (1, 2) if query["season"] in (None, s)]}
        assert post and path == "/Sessions/tv/Playing", path
        self.played = query["itemIds"]


class Titles(unittest.TestCase):
    def test_understands_what_she_passes(self):
        for said, meant in {
            "Breaking Bad": ("Breaking Bad", None, None, None),
            "breaking bad season two episode 3": ("breaking bad", 2, 3, None),
            "Fargo S02E05": ("Fargo", 2, 5, None),
            "season 2 of Fargo": ("Fargo", 2, None, None),
            "the movie Alien": ("Alien", None, None, "Movie"),
            "the show Fargo on the Fire TV": ("Fargo", None, None, "Series"),
            "a show": ("", None, None, "Series"),
            "something": ("", None, None, None),
            "the movie It": ("It", None, None, "Movie"),
            "The Show": ("The Show", None, None, "Series"),
            None: ("", None, None, None),
        }.items():
            with self.subTest(said):
                self.assertEqual(watch.understand(said), meant)
        self.assertEqual(watch.understand("Fargo", "2", 3.0)[:3], ("Fargo", 2, 3))
        self.assertEqual(watch.understand("Fargo", kind="movie"), ("Fargo", None, None, "Movie"))

    def test_finds_the_title(self):
        for said, kind, found in (("breaking bad", None, "Breaking Bad"), ("braking bed", None, "Breaking Bad"), ("pokemon", None, "Pokémon"),
                                  ("picard", None, "Star Trek: Picard"), ("alien", None, "Alien"), ("the office from 2001", None, "The Office")):
            with self.subTest(said):
                self.assertEqual(watch.choose(LIBRARY, said, kind)["Name"], found)
        self.assertEqual(watch.choose(LIBRARY, "Fargo")["Type"], "Series")
        self.assertEqual(watch.choose(LIBRARY, "Fargo", "Movie")["Type"], "Movie")
        with self.assertRaisesRegex(watch.Unclear, r"Do you mean The Office from 2005 or The Office from 2001\?$"):
            watch.choose(LIBRARY, "the office")
        with self.assertRaisesRegex(watch.Unclear, "nothing called"):
            watch.choose(LIBRARY, "Game of Thrones")


class Watch(unittest.TestCase):
    def setUp(self):
        self.home, self.server = Home(), Server()
        self.cinema = watch.Cinema(self.home, self.server, wait=0)

    def test_without_a_title_it_opens_jellyfin(self):
        self.assertEqual(self.cinema.watch(), "Jellyfin is open on the Fire TV.")
        self.assertIn(("glados_switch_receiver", "Fire TV"), self.home.did)
        self.assertEqual((self.home.app, self.server.played), (watch.APP, None))

    def test_starts_the_right_episode(self):
        self.assertEqual(self.cinema.watch("breaking bad"), "Now playing on the Fire TV: Breaking Bad, season 1 episode 1, Part 1.")
        self.server.next_up = [{"Id": "s2e2", "Name": "Part 2", "ParentIndexNumber": 2, "IndexNumber": 2}]
        self.cinema.watch("breaking bad")
        self.assertEqual(self.server.played, "s2e2")
        self.cinema.watch("breaking bad", episode=1)
        self.assertEqual(self.server.played, "s1e1")
        self.cinema.watch("breaking bad", season=2)   # its first episode was watched
        self.assertEqual(self.server.played, "s2e2")
        self.assertIn("but not season 1 episode 9", self.cinema.watch("breaking bad", 1, 9))
        self.assertEqual(self.cinema.watch("alien"), "Now playing on the Fire TV: Alien.")

    def test_nothing_changes_when_the_title_is_unclear(self):
        for show in ("the office", "Game of Thrones"):
            with self.assertRaises(watch.Unclear):
                self.cinema.watch(show)
        self.cinema.jellyfin = None
        with self.assertRaisesRegex(watch.Unclear, "JELLYFIN_KEY"):
            self.cinema.watch("alien")
        self.home.fire_tvs = []
        with self.assertRaisesRegex(watch.Unclear, "doesn't know the Fire TV"):
            self.cinema.watch()
        self.assertEqual(self.home.did, [])

    def test_never_plays_on_another_tv(self):
        self.server.devices.append({"Id": "theirs", "Name": "Fire", "AppName": "Jellyfin for Android TV"})
        for device, problem in (("", "several TVs"), ("fire", "several TVs"), ("Bedroom", "doesn't know the TV")):
            self.cinema.device = device
            with self.assertRaisesRegex(watch.Unclear, problem):
                self.cinema.watch("alien")
        self.assertEqual((self.home.did, self.server.played), ([], None))
        self.cinema.device = "mine"
        self.assertIn("Now playing", self.cinema.watch("alien"))   # Sessions/tv/Playing, which is mine
        self.server.signed_in, self.server.played = False, None    # theirs is still connected
        self.assertIn("no one is signed in", self.cinema.watch("alien"))
        self.assertIsNone(self.server.played)

    def test_says_what_went_wrong(self):
        self.server.signed_in = False
        self.assertIn("no one is signed in", self.cinema.watch("alien"))
        self.home.receiver = OSError("off")
        self.assertIn("open on the Fire TV. The receiver did not answer", self.cinema.watch())
        self.home.app, self.home.works = None, False
        self.assertIn("Jellyfin did not open", self.cinema.watch())
        self.home.state = "unavailable"
        self.assertIn("The Fire TV does not answer", self.cinema.watch("alien"))
        self.assertIsNone(self.server.played)


if __name__ == "__main__":
    unittest.main()
