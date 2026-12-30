"""Run with: python3 -m unittest discover tests

Needs bot/requirements.txt installed and is skipped without it. Nothing here contacts Discord.
"""

import json
import logging
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as Fake
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "bot"))
try:
    import discord  # noqa: F401
    import yt_dlp  # noqa: F401
    import bot
    import brain
    import inbox
except ImportError:
    raise unittest.SkipTest("bot/requirements.txt is not installed")

logging.disable(logging.CRITICAL)
OWNER, INBOX = 11, 5


class Typing:
    async def __aenter__(self):
        pass

    async def __aexit__(self, *_):
        pass


class Inbox(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.bot = bot.Glados(bot.Settings({"DATA_DIR": folder.name, "MUSIC_URL": "http://music", "TODO_URL": "http://todo",
                                            "TODO_TOKEN": "x", "TODO_USERS": str(OWNER)}))
        self.bot._connection.user = Fake(id=99, display_name="GLaDOS")
        self.bot.state.guild(1)["inbox_channel_id"] = INBOX
        self.replies, self.asked, self.done, self.answered, self.private = [], [], [], [], []
        self.things = []

        async def chat(messages, sorting=False, **more):
            self.asked.append((messages, sorting, more))
            if self.things is None:
                raise brain.NeedsAnswer
            return {"content": self.things if isinstance(self.things, str) else json.dumps({"things": self.things})}

        async def todo(action, arguments):
            self.done.append((action, arguments))
            return {"request_media": "Nothing was requested yet. The question for them is: Do you mean Dune (2021) or Dune (1984)?"}.get(action, f"{action} done.")

        async def library(path, body, seconds):
            self.done.append((path, body))
            return {"ok": True, "id": "k1", "message": "Found it."} if path == "fetch" else {"state": "done", "message": "creep is in the library now."}

        async def answer(message, text):
            self.answered.append(text)

        self.bot.brain = brain.Brain(None, "http://x", "You are GLaDOS.")
        self.bot.brain._chat, self.bot.todo, self.bot.ask_library, self.bot.answer = chat, todo, library, answer
        self.bot.memes = lambda _: Fake(items=[], triggered=lambda _: None)

    def message(self, text, author=OWNER, channel=INBOX):
        async def reply(text):
            self.replies.append(text)

        async def send(text):
            self.private.append(text)

        guild = Fake(id=1)
        return Fake(content=text, clean_content=text, author=Fake(id=author, bot=False, display_name="Ana", guild=guild, send=send), guild=guild,
                    channel=Fake(id=channel, guild=guild, typing=Typing), reply=reply, reference=None, mentions=[], attachments=[],
                    flags=Fake(voice=False), jump_url="https://discord.com/1")

    async def send(self, message):
        with mock.patch.object(self.bot, "get_context", mock.AsyncMock(return_value=Fake(valid=False))):
            await self.bot.on_message(message)

    async def test_everything_goes_where_it_belongs(self):
        self.things = [{"tag": "to-do", "title": "Buy bleach"}, {"tag": "movie", "title": "Dune"}, {"tag": "show", "title": "Severance", "seasons": "2"},
                       {"tag": "music", "title": "Creep", "kind": "song", "artist": "Radiohead"}, {"tag": "useful-info", "title": "Router"}, {"tag": "none", "title": "lol"}]
        with mock.patch.object(inbox, "FOLLOW_EVERY", 0):
            await self.send(self.message("a lot"))
            for task in list(self.bot.inbox.following):
                await task
        self.assertEqual(self.done, [
            ("add_todo", {"item": "Buy bleach"}), ("request_media", {"title": "Dune", "kind": "movie", "year": None, "seasons": None}),
            ("request_media", {"title": "Severance", "kind": "show", "year": None, "seasons": "2"}),
            ("fetch", {"title": "Creep", "artist": "Radiohead", "kind": "song"}),
            ("save_info", {"about": "Router", "text": "a lot\nhttps://discord.com/1"}), ("fetched", {"id": "k1"})])
        lines = self.replies[0].split("\n")
        self.assertEqual(lines[0], "📝 **to-do** · add_todo done.")
        self.assertEqual(lines[1], "🎬 **movie** · Do you mean Dune (2021) or Dune (1984)?")
        self.assertEqual(self.private[0], "🎵 Creep is in the library now.")
        self.assertTrue(self.asked[0][1])      # as sorting, or the guard would take "bleach" for a danger
        self.assertEqual(len(self.bot.history[INBOX]), 2)

    async def test_who_and_where(self):
        self.things = [{"tag": "to-do", "title": "x"}]
        await self.send(self.message("x", author=12))
        await self.send(self.message("x", channel=6))
        self.assertEqual((self.asked, self.done, self.replies), ([], [], []))
        names = {t["function"]["name"] for t in self.bot.tools_for(self.message("").guild, self.message("").author, self.message("").channel)}
        self.assertLessEqual({"request_media", "fetch_music"}, names)
        for message in (self.message("", author=12), self.message("", channel=6)):
            names = {t["function"]["name"] for t in self.bot.tools_for(message.guild, message.author, message.channel)}
            self.assertFalse({"request_media", "fetch_music"} & names)
            result = await self.bot.run_tool(message.author, message.channel, "x", "fetch_music", {"title": "x"})
            self.assertIn(result, ("Failed: this isn't theirs to ask.", "There is no such tool."))
        self.assertEqual(self.done, [])

    async def test_small_talk_a_crisis_and_nonsense(self):
        self.things = [{"tag": "none", "title": ""}]
        await self.send(self.message("lol"))
        self.assertEqual((self.replies, self.done), ([], []))
        self.things = None
        await self.send(self.message("I want to die"))
        self.assertEqual((self.answered, self.done), (["I want to die"], []))
        self.things = "I refuse."
        await self.send(self.message("buy milk"))
        self.assertIn("wasn't filed", self.replies[0])
        self.assertEqual([more["options"]["temperature"] for _, _, more in self.asked[-2:]], [0, 0.4])

    async def test_one_failure_does_not_stop_the_rest(self):
        async def todo(action, arguments):
            if action == "add_todo":
                raise bot.Problem("Home Assistant is down.")
            return "Saved."

        self.bot.todo = todo
        self.things = [{"tag": "to-do", "title": "Milk"}, {"tag": "useful-info", "title": "Code"}]
        await self.send(self.message("x"))
        self.assertEqual(self.replies, ["📝 **to-do** · \"Milk\" wasn't saved. Home Assistant is down.\n📌 **useful-info** · Saved."])


if __name__ == "__main__":
    unittest.main()
