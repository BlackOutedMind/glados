"""Run with: python3 -m unittest discover tests"""

import sys
import tomllib
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "todo"), str(ROOT / "grafana")]
import apply as grafana   # noqa: E402
import overview           # noqa: E402


class Fake(overview.Servers):
    """Servers with made-up answers: {query name: [(labels, value)]}, or None where it fails."""

    def __init__(self, alerts=(), ignore=(), **answers):
        super().__init__("http://x", "t", ignore)
        self.firing, self.answers = alerts, answers

    def alerts(self):
        if self.firing is None:
            raise OSError("down")
        return list(self.firing)

    def prometheus(self):
        if self.answers.get("prometheus", 1) is None:
            raise OSError("down")
        return "/p"

    def ask(self, _, query):
        found = self.answers.get(next(n for n, q in overview.QUERIES.items() if q == query), [])
        if found is None:
            raise OSError("down")
        return found


HEALTHY = {
    "services": [({"service": "Web"}, 1.0), ({"service": "Wiki"}, 1.0)],
    "names": [({"id": "lxc/1", "name": "files"}, 1.0)],
    "disks": [({"server": "n1", "mountpoint": "/"}, 46.2), ({"server": "n1", "mountpoint": "/mnt/archive"}, 74.4)],
    "guest_disks": [({"id": "lxc/1"}, 60.0), ({"id": "storage/n1/fast"}, 40.0), ({"id": "storage/n1/local"}, 46.0)],
    "storages": [({"id": "storage/n1/local", "plugintype": "dir"}, 1.0)],
    "memory": [({"server": "n1"}, 51.0)],
}


class Overview(unittest.TestCase):
    def setUp(self):
        overview.print = lambda *_, **__: None
        self.addCleanup(delattr, overview, "print")

    def test_all_is_well(self):
        self.assertEqual(Fake(**HEALTHY).overview(),
                         "No alert is firing. All 2 services answer. No disk is almost full. The fullest: archive on n1 74%, "
                         "the disk of files 60% and system disk on n1 46%. Memory in use: n1 51%.")

    def test_trouble(self):
        said = Fake([("Disk full", "critical"), ("Slow", "warning")], **{
            **HEALTHY, "services": [({"service": n}, v) for n, v in (("Web", 0.0), ("Wiki", 0.0), ("Mail", 1.0), ("Gone", 0.0))],
            "old": [({"service": "Wiki"}, 0.0)], "guests": [({"id": "lxc/1"}, 0.0)], "guest_disks": [({"id": "lxc/1"}, 93.0)],
            "pools": [({"zpool": "tank", "state": "degraded"}, 1.0)], "heat": [({"instance": "n2:9100"}, 88.0)]}, ignore=["gone"]).overview()
        for part in ("Critical alerts: Disk full. Other alerts: Slow.", "Down: Web and files.", "Down for more than a day: Wiki.",
                     "tank is degraded", "Almost full: the disk of files 93%.", "Hot: n2 88 °C."):
            self.assertIn(part, said)
        self.assertNotIn("Gone", said)

    def test_a_silent_exporter_is_not_a_dead_machine(self):
        def up(value, *targets):
            return [({"job": job, "instance": instance}, float(value)) for job, instance in targets]

        web = {"job": "services", "service": "Web", "instance": "http://10.0.0.1:80/health"}
        gone = {"job": "services", "service": "Gone", "instance": "10.0.0.2:25"}
        healthy = {**HEALTHY, "services": [(web, 1.0), (gone, 0.0)]}
        probers = up(1, ("services", web["instance"]), ("services", gone["instance"]))
        silent = up(0, ("docker", "10.0.0.1:9273"), ("docker", "10.0.0.2:9273"))
        said = Fake(ignore=["gone"], **{**healthy, "targets": probers + silent}).overview()
        self.assertIn('The "docker" statistics of 10.0.0.1 and 10.0.0.2 are missing. That does not mean they are down.', said)
        self.assertIn("All 1 services answer.", said)
        self.assertNotIn("Down:", said)
        # The same when it works on another machine.
        self.assertEqual(said, Fake(ignore=["gone"], **{**healthy, "targets": probers + silent + up(1, ("docker", "10.0.0.9:9273"))}).overview())
        # Nothing on .3 answers. On .4 only one thing is watched, which works elsewhere.
        said = Fake(ignore=["gone"], **{**healthy, "targets": probers + up(1, ("node", "10.0.0.1:9100")) + up(
            0, ("disk", "10.0.0.3:9100"), ("pve", "10.0.0.3"), ("node", "10.0.0.4:9100"))}).overview()
        self.assertIn("Down: 10.0.0.3.", said)
        self.assertIn("perhaps down: 10.0.0.4.", said)
        self.assertNotIn("statistics", said)

    def test_never_calls_the_unknown_healthy(self):
        said = Fake(None, **{**HEALTHY, "services": None}).overview()
        self.assertIn("Whether an alert is firing is unknown.", said)
        self.assertIn("Unknown right now: the services.", said)
        self.assertNotIn("services answer", said)
        self.assertIn("state is unknown", Fake().overview())   # Prometheus answers, but measures nothing
        with self.assertRaises(OSError):
            Fake(None, prometheus=None).overview()


class Rules(unittest.TestCase):
    def test_rules(self):
        rules = tomllib.loads((ROOT / "grafana" / "alerts.toml").read_text())["rule"]
        built = [grafana.build_rule(r, "p", ["Game 1.0", 'a"b']) for r in rules]
        self.assertEqual(len({r["uid"] for r in built}), len(rules))
        self.assertTrue(all(len(r["uid"]) <= 40 and "{ignore}" not in str(r) for r in built))
        services = next(r for r in built if r["uid"] == "glados-service-down")
        self.assertIn(r'service!~"Game 1\\.0|a\"b"', services["data"][0]["model"]["expr"])
        self.assertEqual([r["uid"] for r in built if r["noDataState"] == "Alerting"], ["glados-monitoring-down"])

    def test_other_policies_stay(self):
        tree = {"receiver": "mail", "routes": [{"receiver": "GLaDOS", "object_matchers": []}, {"receiver": "phone"}]}
        for _ in range(2):
            tree = grafana.with_route(tree)
        self.assertEqual([r["receiver"] for r in tree["routes"]], ["GLaDOS", "phone"])
        self.assertTrue(tree["routes"][0]["continue"])
        self.assertEqual(tree["receiver"], "mail")


if __name__ == "__main__":
    unittest.main()
