"""Run with: python3 -m unittest discover tests

Needs bot/requirements.txt installed and is skipped without it. Nothing here contacts Discord.
"""

import collections
import logging
import sys
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "bot"))
try:
    import aiohttp
    import alerts
    import morning
except ImportError:
    raise unittest.SkipTest("bot/requirements.txt is not installed")

logging.disable(logging.CRITICAL)
BODY = {"date": "2026-12-29", "facts": "Events today: 1.", "sections": [{"icon": "📅", "title": "Today", "lines": ["8 PM: *Dune*"]}]}


class DigestTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.sent, self.ready, self.facts = [], True, []

        async def send(text, **_):
            self.sent.append(text)

        async def in_her_words(instructions, facts, fallback):
            self.facts.append(facts)
            return "Up already?"

        user = types.SimpleNamespace(dm_channel=types.SimpleNamespace(id=5, send=send))
        state = types.SimpleNamespace(data={}, save=lambda: None)
        self.bot = types.SimpleNamespace(history=collections.defaultdict(list), notices=collections.defaultdict(list), is_ready=lambda: self.ready, get_user=lambda _: user,
                                         in_her_words=in_her_words, state=state)
        door = alerts.Alerts(self.bot, "", set(), {"critical"}, port=0, more={"/digest": morning.Digest(self.bot, "secret", {7}).receive})
        await door.start()
        self.addAsyncCleanup(door.stop)
        self.url = f"http://127.0.0.1:{door.runner.addresses[0][1]}/digest"
        self.http = aiohttp.ClientSession()
        self.addAsyncCleanup(self.http.close)

    async def post(self, body, token="secret"):
        async with self.http.post(self.url, json=body, headers={"Authorization": f"Bearer {token}"}) as r:
            return r.status, await r.json()

    async def test_sends_once_a_day(self):
        await self.post({**BODY, "again": True})     # doesn't count as the day's
        self.sent.clear(), self.facts.clear()
        self.ready = False
        self.assertEqual(await self.post(BODY), (200, {"sent": False}))
        self.ready = True
        for _ in range(2):
            self.assertEqual(await self.post(BODY), (200, {"sent": True}))
        self.assertEqual(self.sent, ["Up already?\n\n**📅 Today**\n- 8 PM: \\*Dune\\*"])
        self.assertEqual(self.facts, ["Events today: 1."])
        await self.post({**BODY, "again": True})
        self.assertEqual(len(self.sent), 2)

    async def test_refuses(self):
        self.assertEqual((await self.post(BODY, "wrong"))[0], 401)
        self.assertEqual((await self.post({"date": "x"}))[0], 400)

    def test_pieces_fit(self):
        sections = [{"icon": "📦", "title": f"Part {n}", "lines": ["x" * 180] * 9 + ["y" * 5000]} for n in range(4)]
        found = morning.pieces("Hello.", sections)
        self.assertTrue(all(0 < len(p) <= 2000 for p in found))
        self.assertEqual("".join(found).count("- x"), 36)
        self.assertFalse(any(p.rstrip().endswith("**") for p in found))


if __name__ == "__main__":
    unittest.main()
