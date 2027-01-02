"""Run with: python3 -m unittest discover tests

Needs bot/requirements.txt installed and is skipped without it. Nothing here contacts Discord or Grafana.
"""

import asyncio
import collections
import logging
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "bot"))
try:
    import aiohttp
    import discord
    from aiohttp import web
    import alerts
    from store import State
except ImportError:
    raise unittest.SkipTest("bot/requirements.txt is not installed")

logging.disable(logging.CRITICAL)


def alert(status="firing", fingerprint="a", start="2026-12-26T01:00:00Z", summary="The disk is 96% full.", **labels):
    return {"status": status, "fingerprint": fingerprint, "startsAt": start, "values": {"B": 96.2},
            "labels": {"alertname": "DiskFull", "instance": "nas_1", **labels}, "annotations": {"summary": summary}}


class AlertsTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path, self.sent, self.spoken = Path(folder.name) / "state.json", [], []
        self.ready, self.blocked, self.words = True, False, "How sad."

        async def send(text, **_):
            if self.blocked:
                raise discord.DiscordException("closed")
            self.sent.append(text)

        async def in_her_words(instructions, facts, fallback):
            await asyncio.sleep(0 if self.words else 5)
            return self.words

        async def speak(request):
            self.spoken.append((await request.json())["message"])
            return web.Response()

        user = types.SimpleNamespace(dm_channel=types.SimpleNamespace(id=5, send=send))
        self.http = aiohttp.ClientSession()
        self.addAsyncCleanup(self.http.close)
        self.bot = types.SimpleNamespace(state=State(self.path), history=collections.defaultdict(list), notices=collections.defaultdict(list), http_session=self.http,
                                         is_ready=lambda: self.ready, get_user=lambda _: user, in_her_words=in_her_words)
        app = web.Application()
        app.router.add_post("/speak", speak)
        home = web.AppRunner(app)
        await home.setup()
        self.addAsyncCleanup(home.cleanup)
        site = web.TCPSite(home, "127.0.0.1", 0)
        await site.start()
        self.alerts = alerts.Alerts(self.bot, "secret", {7}, {"critical"}, f"http://127.0.0.1:{home.addresses[0][1]}/speak", port=0)
        await self.alerts.start()
        self.addAsyncCleanup(self.alerts.stop)
        self.url = f"http://127.0.0.1:{self.alerts.runner.addresses[0][1]}/alerts"

    async def post(self, *found, token="secret", **more):
        async with self.http.post(self.url, json={"alerts": found, **more}, headers={"Authorization": f"Bearer {token}"}) as r:
            answer = r.status, await r.json()
        await asyncio.gather(*self.alerts.speaking)
        return answer

    async def test_told_once_then_when_it_is_over(self):
        self.assertEqual(await self.post(alert(severity="Critical")), (200, {"told": 1}))
        self.assertEqual(self.sent, ["How sad.\n🔴 DiskFull (instance: nas\\_1): The disk is 96% full."])
        self.assertEqual(self.spoken, ["How sad. The alert is: DiskFull."])
        self.assertIn("DiskFull", self.bot.notices[5][0][1])
        self.assertFalse(self.bot.history)   # not something she said
        self.bot.state = State(self.path)   # also after a restart
        self.assertEqual(await self.post(alert()), (200, {"told": 0}))
        self.assertEqual(await self.post(alert("resolved")), (200, {"told": 1}))
        self.assertIn("🟢 DiskFull", self.sent[1])
        self.assertEqual(await self.post(alert("resolved")), (200, {"told": 0}))
        self.assertEqual(await self.post(alert(start="2026-12-26T03:00:00Z")), (200, {"told": 1}))
        self.assertEqual(len(self.spoken), 2)   # the end of an alert isn't said out loud

    async def test_repeats_after_a_while(self):
        await self.post(alert())
        self.bot.state.data["alerts"]["a"]["told"] = "2026-12-25T01:00:00+00:00"
        with mock.patch.object(alerts, "FORGET_DAYS", 9999):
            self.assertEqual(await self.post(alert()), (200, {"told": 1}))

    async def test_only_critical_ones(self):
        self.assertEqual(await self.post(alert(severity="warning"), alert("resolved", "b")), (200, {"told": 0}))
        self.assertEqual(self.sent, [])

    async def test_strangers_and_nonsense(self):
        self.assertEqual((await self.post(alert(), token="wrong"))[0], 401)
        async with self.http.post(self.url, data="[]", headers={"Authorization": "Bearer secret"}) as r:
            self.assertEqual(r.status, 400)
        self.assertEqual(self.sent, [])

    async def test_grafana_tries_again_when_it_did_not_arrive(self):
        self.ready = False
        self.assertEqual((await self.post(alert()))[0], 503)
        self.ready, self.blocked = True, True
        self.assertEqual((await self.post(alert()))[0], 503)
        self.assertEqual(self.spoken, [])
        self.blocked = False
        self.assertEqual(await self.post(alert()), (200, {"told": 1}))

    async def test_does_not_wait_for_a_slow_model(self):
        self.words = ""
        with mock.patch.object(alerts, "THINK_SECONDS", 0.05):
            await self.post(alert())
        self.assertTrue(self.sent[0].startswith(alerts.FALLBACK["firing"]))
        self.assertIn("96% full", self.sent[0])

    async def test_many_at_once_fit_in_messages(self):
        self.assertEqual((await self.post(*[alert(fingerprint=str(i), summary="x" * 900) for i in range(12)], truncatedAlerts=3))[0], 200)
        self.assertGreater(len(self.sent), 1)
        self.assertTrue(all(len(t) <= 2000 for t in self.sent))
        self.assertTrue(self.sent[-1].endswith("And 7 more."))

    def test_describe(self):
        no_data = {"labels": {"alertname": "DatasourceNoData", "rulename": "Backup age"}}
        self.assertEqual(alerts.describe(no_data), "Backup age: Grafana gets no data for this rule.")
        self.assertEqual(alerts.describe({"labels": {"alertname": "Heat"}, "values": {"A": 91}}), "Heat: A = 91")


if __name__ == "__main__":
    unittest.main()
