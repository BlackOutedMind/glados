"""Run with: python3 -m unittest discover tests

Needs bot/requirements.txt installed and is skipped without it. Nothing here contacts Discord.
"""

import asyncio
import collections
import logging
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "bot"))
try:
    import aiohttp
    import discord
    import alerts
    import due
except ImportError:
    raise unittest.SkipTest("bot/requirements.txt is not installed")

logging.disable(logging.CRITICAL)


class RemindersTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.sent, self.ready, self.blocked, self.words = [], True, False, "How sad."

        async def send(text, **_):
            if self.blocked:
                raise discord.DiscordException("closed")
            self.sent.append(text)

        async def in_her_words(instructions, facts, fallback):
            await asyncio.sleep(0 if self.words else 5)
            return self.words

        user = types.SimpleNamespace(dm_channel=types.SimpleNamespace(id=5, send=send))
        self.bot = types.SimpleNamespace(history=collections.defaultdict(list), notices=collections.defaultdict(list), is_ready=lambda: self.ready, get_user=lambda _: user,
                                         in_her_words=in_her_words)
        door = alerts.Alerts(self.bot, "", set(), {"critical"}, port=0, more={"/reminders": due.Reminders(self.bot, "secret", {7}).receive})
        await door.start()
        self.addAsyncCleanup(door.stop)
        self.url = f"http://127.0.0.1:{door.runner.addresses[0][1]}"
        self.http = aiohttp.ClientSession()
        self.addAsyncCleanup(self.http.close)

    async def post(self, body, token="secret", path="/reminders"):
        async with self.http.post(self.url + path, json=body, headers={"Authorization": f"Bearer {token}"}) as r:
            return r.status, await r.json(content_type=None) if r.content_type == "application/json" else None

    async def test_sends(self):
        self.assertEqual(await self.post({"text": "call *mom*", "note": "This was due today at 5 PM."}), (200, {"line": "How sad.", "sent": True}))
        self.assertEqual(self.sent, ["⏰ **call \\*mom\\***\n-# This was due today at 5 PM.\nHow sad."])
        self.assertEqual(len(self.bot.notices[5]), 1)

    async def test_says_when_it_did_not_send(self):
        self.blocked = True
        self.assertEqual((await self.post({"text": "x"}))[1]["sent"], False)
        self.ready = False
        self.assertEqual((await self.post({"text": "x"}))[1]["sent"], False)

    async def test_slow_model(self):
        self.words = ""
        with mock.patch.object(due, "THINK_SECONDS", 0.05):
            self.assertIn((await self.post({"text": "x"}))[1]["line"], due.FALLBACK)

    async def test_refuses(self):
        self.assertEqual((await self.post({"text": "x"}, "wrong"))[0], 401)
        self.assertEqual((await self.post([1]))[0], 400)
        self.assertEqual((await self.post({"alerts": []}, "", "/alerts"))[0], 404)   # no ALERT_TOKEN, so no alerts


if __name__ == "__main__":
    unittest.main()
