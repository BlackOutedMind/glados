"""Run with: python3 -m unittest discover tests"""

import datetime
import json
import logging
import sys
import tempfile
import threading
import types
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "todo"), str(ROOT / "tests"), str(ROOT / "hosts" / "report")]
import digest     # noqa: E402
import gcal       # noqa: E402
import overview   # noqa: E402
import report     # noqa: E402
import server     # noqa: E402
from fake_google import FakeGoogle   # noqa: E402

ZONE = ZoneInfo("America/New_York")
NOW = datetime.datetime(2026, 12, 29, 8, 0, tzinfo=ZONE)
WEATHER = ("The weather at home. Now: clear, 30 °F, wind 5 mph.\nRest of today, Tuesday 29 December: cloudy, 28 to 41 °F, no rain.\n"
           "Tomorrow, Wednesday 30 December: rain.\nAnswer the way you would, not like a weather report.")


def setUpModule():
    logging.disable(logging.CRITICAL)
    unittest.addModuleCleanup(logging.disable, logging.NOTSET)


class FakeServers(overview.Servers):
    """Answers by a part of the query."""

    def __init__(self, answers, days=()):
        super().__init__("http://x", "t", ["Ignored"])
        self.answers, self.days = answers, dict(days)

    def alerts(self):
        return []

    def prometheus(self):
        return "/p"

    def ask(self, _, query):
        found = next((v for k, v in self.answers.items() if k in query), [])
        if found is None:
            raise OSError("down")
        return found

    def day(self, _, query, end, step=300):
        return next((v for k, v in self.days.items() if k in query), [])


def disk(serial, **values):
    return [({"__name__": f"disk_health_{k}", "serial": serial, "server": "n1"}, float(v)) for k, v in values.items()]


def container(name, state="running", **more):
    return {"name": name, "id": name, "state": state, "health": "", "exit": 0, "oom": False, "restarts": 0, "finished": 0, "created": 0, "wanted": True, **more}


class DigestTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.reports = digest.Reports(self.folder / "reports.json", lambda: NOW.timestamp())
        self.todos = types.SimpleNamespace(calendar=None, servers=None, weather=lambda: WEATHER)

    def make(self, **more):
        return digest.Digest(self.todos, self.reports, lambda: NOW, **more)

    def lines(self, title, made=None, restarts=None):
        return next(s["lines"] for s in (made or self.make()).build(restarts)["sections"] if s["title"].startswith(title))

    def test_names_todays_events(self):
        fake = FakeGoogle(ZONE)
        self.addCleanup(fake.close)
        self.todos.calendar = gcal.Calendar(gcal.Google("i", "s", "R", fake.url, fake.url + "/token"), lambda: NOW, None)

        def at(day, hour):
            return {"dateTime": datetime.datetime(2026, 12, day, hour, tzinfo=ZONE).isoformat()}

        fake.put("me@x", "Run", at(29, 6), at(29, 7))
        fake.put("me@x", "Suicide Squad", at(29, 20), at(29, 22), location="Cinema 1")
        fake.put("family@x", "Trip", {"date": "2026-12-28"}, {"date": "2026-12-31"})
        fake.put("me@x", "Tomorrow", at(30, 9), at(30, 10))
        fake.put("me@x", "Break", at(28, 8), at(31, 9))
        made = self.make()
        self.assertEqual(self.lines("Today", made), ["all day for 3 days: Trip (Family)", "until Thursday, December 31 at 9 AM: Break",
                                                    "8 PM to 10 PM: Suicide Squad, at Cinema 1"])
        facts = made.build()["facts"]
        self.assertIn("Events today: 3.", facts)
        self.assertNotIn("Squad", facts)     # a title must not reach orchestrator/care.py
        fake.expired, self.todos.calendar.google.access = True, None
        self.assertIn("login for Google Calendar has expired", self.lines("Today", made)[0])

    def test_weather(self):
        self.assertEqual(self.lines("Weather"), ["Now: clear, 30 °F, wind 5 mph.", "Today: cloudy, 28 to 41 °F, no rain."])
        self.todos.weather = lambda: "The weather is unknown. Open-Meteo does not answer."
        self.assertEqual(self.lines("Weather"), ["The weather is unknown. Open-Meteo does not answer."])

    def test_nothing_known_is_never_fine(self):
        self.todos.weather = mock.Mock(side_effect=OSError)
        made = self.make().build()
        self.assertEqual(len(made["sections"]), 9)
        for section in made["sections"]:
            self.assertRegex(section["lines"][0], "nknown|isn't connected")

    def test_disks(self):
        sizes = {"n1/share": 9e12, "n2/share": 9e12, "n1/tank": 2e12, "n1/fast": 1e12, "n1/small": 5e11, "n1/local": 3e12, "n1/backup": 4e12}
        ids = [({"id": "storage/" + k}, v) for k, v in sizes.items()]
        kinds = {"n1/local": "dir", "n1/backup": "pbs"}
        self.todos.servers = FakeServers({
            "pve_disk_size_bytes": ids, "offset 1d": [(i, v * 0.4) for i, v in ids], "pve_disk_usage_bytes": [(i, v * 0.5) for i, v in ids],
            "pve_storage_info": [({"id": "storage/" + k, "plugintype": kinds.get(k, "zfspool")}, 1.0) for k in sizes],
            "pve_guest_info": [({"id": "lxc/141", "name": "games"}, 1.0)],
            '{fstype="zfs"}': [({"mountpoint": "/tank/subvol-141-disk-0"}, 88.6)]})
        self.assertEqual(self.lines("Main disks"), [
            "share: 50% full, 4.50 TB of 9.00 TB, 4.50 TB free, 900 GB more than yesterday",
            "tank: 50% full, 1.00 TB of 2.00 TB, 1.00 TB free, 200 GB more than yesterday",
            "fast: 50% full, 500 GB of 1.00 TB, 500 GB free, 100 GB more than yesterday",
            "⚠️ Almost full: subvol-141-disk-0 of games, 89%"])
        named = self.lines("Main disks", self.make(disks=["small", " gone"]))
        self.assertTrue(named[0].startswith("small: 50%"))
        self.assertIn("gone: Prometheus has no such storage", named[1])

    def test_disk_health(self):
        good = disk("A", passed=1, temperature_celsius=25, uncorrected_errors=9)
        bad = disk("B", passed=1, self_test_passed=0, replaced_sectors=4, temperature_celsius=33)
        grown = disk("C", passed=1, replaced_sectors=7)
        servers = self.todos.servers = FakeServers({
            "offset 1d": disk("A", uncorrected_errors=9) + disk("B", replaced_sectors=4) + disk("C", replaced_sectors=5),
            "|temperature_celsius|": good + bad + grown, "disk_health_info": [({"serial": "B", "model": "ST1", "disk": "sdc", "server": "n1"}, 1.0)],
            "homelab:disk_state": [({"serial": "B"}, 2.0)], "mtime": [({}, 3.0 * 86400)]})
        self.assertEqual(self.lines("Disk health"), [
            "⚠️ ST1 (sdc on n1): fails its self-test, 4 replaced sectors in total", "⚠️ C: 7 replaced sectors in total, 2 new replaced sectors since yesterday",
            "The other 1 pass SMART. Temperatures: 25 to 33 °C.", "⚠️ These values are old: the last check was 3 days ago."])
        servers.answers = {"|temperature_celsius|": good}
        self.assertEqual(self.lines("Disk health"), ["All 1 pass SMART. Temperatures: 25 to 25 °C."])
        servers.answers = {}
        self.assertIn("no measurements", self.lines("Disk health")[0])

    def test_spikes(self):
        start = NOW.timestamp() - 86400

        def day(usual, peak, times):
            return [(start + i * 300, peak if 24 <= i < 24 + times else usual) for i in range(288)]

        servers = self.todos.servers = FakeServers({"pve_guest_info": [({"id": "qemu/1", "name": "media"}, 1.0)]}, {
            "node_cpu": [({"server": "n1"}, day(20, 45, 3))], "pve_cpu": [({"id": "qemu/1"}, day(5, 97, 5)), ({"id": "storage/x"}, day(0, 100, 3))],
            "node_memory": [({"server": "n1"}, day(88, 92, 3))]})     # always this full: no spike
        self.assertEqual(self.lines("Spikes"), ["media: CPU at 97%, yesterday at 10 AM. High for 25 minutes in all, usually 5%."])
        servers.days["pve_cpu"] = []
        self.assertEqual(self.lines("Spikes"), ["None. The highest: CPU 45% on n1, yesterday at 10 AM; memory 92% on n1, yesterday at 10 AM."])

    def test_containers(self):
        hour = NOW.timestamp() - 3600
        self.todos.servers = FakeServers({})
        self.reports.take({"host": "files", "updates": None, "containers": [
            container("web", health="healthy"), container("db"), container("sick", health="unhealthy"), container("loop", "restarting", restarts=4000),
            container("vpn-user", "created", created=NOW.timestamp() - 9e6), container("dead", "exited", exit=137, oom=True, finished=hour),
            container("old", "exited", finished=5), container("shaky", restarts=5),
            container("flap", restarts=4120, started=NOW.timestamp() - 20), container("told", "exited", exit=143, finished=NOW.timestamp() - 4 * 86400), container("ignored", "exited", finished=hour)]})
        self.assertEqual(self.lines("Containers", restarts={"files": {"shaky": 2}}), [
            "⚠️ files: flap keeps crashing and restarting", "⚠️ files: loop keeps crashing and restarting",
            "⚠️ files: shaky runs again, after 3 crashes since yesterday", "⚠️ files: sick runs, but its health check fails",
            "⚠️ files: vpn-user was created but never started",
            "⚠️ files, stopped since yesterday: dead (1 hour ago, out of memory)", "files, stopped earlier: told (4 days ago)",
            "files, 2 fine. healthy: web; running, no health check: db. 1 old one stopped for over a week."])
        self.reports.hosts["files"]["at"] -= 3 * 86400
        self.assertEqual(self.lines("Containers"), ["⚠️ files: no report for 3 days, so its state is unknown."])

    def test_updates(self):
        def host(name, reboot=False, **updates):
            self.reports.take({"host": name, "containers": None, "reboot": reboot, "updates": {"checked": NOW.timestamp(), **updates}})

        host("a", count=7, security=1, names=[f"p{i}" for i in range(7)])
        host("b", count=0)
        host("c", count=0, reboot=True)
        host("d", count=None)
        host("f", count=0, failed=["pkg.example.com"])
        host("e", count=0, checked=NOW.timestamp() - 5 * 86400)
        self.assertEqual(self.lines("System updates"), [
            "⚠️ a: 7 updates, 1 for security: p0, p1, p2, p3, p4 and 2 more.", "⚠️ c: needs a restart to finish earlier updates.",
            "d: updates unknown, the package lists can't be fetched.", "e: checked 5 days ago.",
            "f: can't check the packages from pkg.example.com.", "Up to date: b."])

    def test_media(self):
        def item(kind, name, hours, **more):
            when = (NOW - datetime.timedelta(hours=hours)).astimezone(datetime.timezone.utc)
            return {"Type": kind, "Name": name, "DateCreated": when.strftime("%Y-%m-%dT%H:%M:%S.1234567Z"), **more}

        jellyfin = types.SimpleNamespace(call=lambda *_, **__: {"Items": [
            item("Movie", "Dune", 2, ProductionYear=2021), item("Episode", "x", 3, SeriesName="Fargo", ParentIndexNumber=2, IndexNumber=1),
            item("MusicAlbum", "Blue", 4, AlbumArtist="Joni"), item("Movie", "Old", 30)]})
        self.assertEqual(self.lines("New media", self.make(jellyfin=jellyfin)), ["Movie: Dune (2021)", "Album: Blue by Joni", "Show: Fargo, S02E01"])

        def call(path):
            if path.startswith("/media"):
                return 200, {"results": [{"mediaType": "tv", "tmdbId": 5, "mediaAddedAt": "2026-12-29T05:00:00.000Z"},
                                         {"mediaType": "movie", "tmdbId": 6, "mediaAddedAt": "2026-12-20T05:00:00.000Z"}]}
            return 200, {"name": "Severance", "firstAirDate": "2022-02-17"}

        self.assertEqual(self.lines("New media", self.make(jellyseerr=types.SimpleNamespace(call=call))), ["Show: Severance (2022)"])

    def test_once_a_day(self):
        made, sent = self.make(), []
        clock = [NOW - datetime.timedelta(minutes=1)]
        made.now = lambda: clock[0]
        works = [False]

        def send(body):
            sent.append(body)
            return works[0]

        def morning():
            return digest.Morning(self.folder / "digest.json", made, send, "8:00")

        morning().tick()
        self.assertEqual(sent, [])
        clock[0] = NOW
        self.assertEqual(morning().tick(), digest.AGAIN_SECONDS)
        works[0] = True
        morning().tick()
        morning().tick()     # also after a restart
        self.assertEqual(len(sent), 2)
        clock[0] = NOW + datetime.timedelta(days=1, hours=5)     # off all morning
        morning().tick()
        self.assertEqual(len(sent), 2)
        clock[0] = NOW + datetime.timedelta(days=2)
        morning().tick()
        self.assertEqual(sent[-1]["date"], "2026-12-31")

    def test_report_door(self):
        door = server.make_server(None, "home", ("127.0.0.1", 0), self.reports, "reporter")
        threading.Thread(target=door.serve_forever, daemon=True).start()
        self.addCleanup(door.server_close)
        self.addCleanup(door.shutdown)
        config = {"url": f"http://127.0.0.1:{door.server_port}", "token": "reporter"}
        report.send(config, {"host": "h", "containers": [container("a")], "updates": None})
        self.assertEqual(digest.Reports(self.reports.path).hosts["h"]["containers"][0]["name"], "a")

        def refused(path, token, body):
            with self.assertRaises(urllib.error.HTTPError) as caught, mock.patch.object(door.RequestHandlerClass, "log_message"):
                urllib.request.urlopen(urllib.request.Request(config["url"] + path, json.dumps(body).encode(), {"Authorization": f"Bearer {token}"}))
            caught.exception.close()
            return caught.exception.code

        self.assertEqual(refused("/report", "home", {"host": "h"}), 401)
        self.assertEqual(refused("/list_todos", "reporter", {}), 401)     # its token opens nothing else
        for bad in ([], {}, {"host": "h", "containers": [{"name": "x"}]}, {"host": "h", "containers": [1]}):
            self.assertEqual(refused("/report", "reporter", bad), 400)


class ReportTest(unittest.TestCase):
    def test_sources(self):
        self.assertEqual(report.sources("Hit:1 http://deb.debian.org/debian bookworm InRelease\nErr:2 https://dl.example.com/x any InRelease\n  EXPKEYSIG"),
                         (True, ["dl.example.com"]))
        self.assertEqual(report.sources("Err:1 http://deb.debian.org/debian bookworm InRelease")[0], False)

    def test_container(self):
        found = report.container({"Name": "/web", "Id": "0123456789abcdef", "RestartCount": 3, "Created": "2026-12-29T13:43:21.5Z",
                                  "HostConfig": {"RestartPolicy": {"Name": "unless-stopped"}},
                                  "State": {"Status": "running", "Health": {"Status": "healthy"}, "ExitCode": 0,
                                            "StartedAt": "2026-12-29T13:43:22Z", "FinishedAt": "0001-01-01T00:00:00Z"}})
        self.assertEqual((found["name"], found["health"], found["wanted"], found["finished"]), ("web", "healthy", True, None))
        self.assertEqual(found["created"], 1798551801)


if __name__ == "__main__":
    unittest.main()
