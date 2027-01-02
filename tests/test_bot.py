"""Run with: python3 -m unittest discover tests

Needs bot/requirements.txt installed and is skipped without it. Nothing here contacts Discord.
"""

import asyncio
import datetime
import io
import json
import logging
import sys
import tempfile
import time
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "bot"))
try:
    import discord
    import yt_dlp  # noqa: F401  (bot.py needs it)
    from PIL import Image
    import bot
    import brain
    import brat
    import call
    import jukebox
    import memes
    import minecraft
    import polls
except ImportError:
    raise unittest.SkipTest("bot/requirements.txt is not installed")

logging.disable(logging.CRITICAL)
NOW = datetime.datetime(2026, 12, 25, 14, 0, tzinfo=datetime.timezone(datetime.timedelta(hours=-3)))   # a Friday
FONT = next(iter([*Path("/usr/share/fonts").rglob("LiberationSans*.ttf"), *Path("/usr/share/fonts").rglob("*.ttf")]), None)


class Brain(unittest.IsolatedAsyncioTestCase):
    def brain(self, *answers):
        """A Brain whose model gives these answers in turn: text, or (tool, arguments)."""
        b, self.asked, left = brain.Brain(None, "http://x", "You are GLaDOS."), [], list(answers)

        async def chat(messages, **more):
            self.asked.append((list(messages), more))
            answer = left.pop(0)
            if isinstance(answer, tuple):
                return {"content": "", "tool_calls": [{"function": {"name": answer[0], "arguments": answer[1]}}]}
            return {"content": answer}

        b._chat = chat
        return b

    async def reply(self, b, said):
        self.ran = []

        async def run(name, arguments):
            self.ran.append((name, arguments))
            return "Done."

        return await b.reply("Right now: nothing.", [], f"Ana: {said}", brain.TOOLS, run)

    async def test_tool_call_then_answer(self):
        b = self.brain(("play_music", {"query": "Still Alive"}), "GLaDOS: *suspira* Está tocando.")
        self.assertEqual(await self.reply(b, "toca Still Alive"), "Está tocando.")
        self.assertEqual(self.ran, [("play_music", {"query": "Still Alive"})])
        self.assertEqual(self.asked[1][0][-1], {"role": "tool", "tool_name": "play_music", "content": "Done."})

    async def test_claiming_without_doing(self):
        b = self.brain("Marcado.", '{"requested": true, "day": "sexta", "hour": ""}', "Agora sim.")
        self.assertEqual(await self.reply(b, "marca o jogo pra sexta"), "Agora sim.")
        self.assertEqual(self.ran, [("create_event", {"day": "sexta"})])
        self.assertEqual(await self.reply(self.brain("Marcado.", "nonsense"), "marca o jogo pra sexta"),
                         "Nothing was done. Try !event.")
        self.assertEqual(self.ran, [])
        self.assertEqual(await self.reply(self.brain("Talvez.", '{"requested": false}'), "marca o jogo pra sexta"), "Talvez.")

    async def test_another_music_tool_is_enough(self):
        b = self.brain(("play_radio", {}), "The radio is on.")
        self.assertEqual(await self.reply(b, "play the radio"), "The radio is on.")
        self.assertEqual(self.ran, [("play_radio", {})])

    async def test_rounds_are_limited_and_silence_is_filled(self):
        b = self.brain(*[("read_channel", {"channel": str(i)}) for i in range(5)], "Chega.")
        self.assertEqual(await self.reply(b, "leia tudo"), "Chega.")
        self.assertEqual(len(self.ran), 5)
        self.assertEqual(await self.reply(self.brain(("leave_voice", {}), "", ""), "sai da call"), "Done.")

    def test_intent(self):
        for text, wanted in {"GLaDOS, marca o jogo pra sexta": "create_event", "toca Tim Maia": "play_music",
                             "faz a enquete": "post_poll", "faz um brat escrito oi": "make_brat",
                             "play the radio": "play_music",
                             "ontem a gente marcou um evento": None, "quem toca nessa banda?": None,
                             "a bit brighter": "control_home", "turn off the couch light": "control_home", "apaga a luz": "control_home",
                             "do you like lamps?": None}.items():
            with self.subTest(text):
                self.assertEqual(brain.intent(text), wanted)


class Fake(types.SimpleNamespace):
    """A Discord object with only what the test needs."""


class PollTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = Path(folder.name) / "state.json"
        # As the previous bot left it, with fields missing and a weekly poll that never closes.
        path.write_text(json.dumps({"guilds": {"1": {
            "channel_id": 5, "message_id": 9, "closed": False, "deadline": None, "hour": "21:00", "weekly": True,
            "poll_channel_id": 5, "votes": {"Sexta-feira": [11, 12, 13], "Sábado": [11]}, "old_field": 1}}, "listen": False}))
        self.state = bot.State(path)
        self.sent, self.events = [], []
        message = Fake(id=77, edit=self.nothing)
        self.channel = Fake(id=5, send=self.send, get_partial_message=lambda _: message)
        self.guild = Fake(id=1, get_channel=lambda i: self.channel if i == 5 else None, scheduled_events=[],
                          get_channel_or_thread=lambda i: self.channel if i == 5 else None)
        self.now = NOW
        self.polls = polls.Polls(Fake(state=self.state, now=lambda: self.now, create_event=self.create_event,
                                      in_her_words=self.in_her_words))

    async def nothing(self, *_, **__):
        pass

    async def send(self, text=None, **_):
        self.sent.append(text)
        return Fake(id=78)

    async def create_event(self, guild, name, start):
        self.events.append((name, start.isoformat()))
        return Fake(url="https://discord.com/events/1/2")

    async def in_her_words(self, instructions, facts, fallback):
        return fallback

    async def vote(self, user, day):
        said = []

        async def respond(text, ephemeral):
            said.append(text)

        await self.polls.vote(Fake(guild=self.guild, user=Fake(id=user), message=Fake(id=9),
                                   response=Fake(send_message=respond)), day)
        return said[0]

    async def test_fourth_vote_makes_one_event(self):
        self.assertEqual(await self.vote(14, 4), "Voto registrado: Sexta-feira.")
        await self.vote(15, 4)
        self.assertEqual(self.events, [("Game night", "2026-12-25T21:00:00-03:00")])
        saved = json.loads(self.state.path.read_text())["guilds"]["1"]
        self.assertEqual(saved["votes"], {"Sexta-feira": [11, 12, 13, 14, 15], "Sábado": [11]})
        self.assertEqual((saved["events_created"], saved["old_field"]), (["Sexta-feira"], 1))

    async def test_second_click_takes_the_vote_back(self):
        self.assertEqual(await self.vote(11, 5), "Voto retirado: Sábado.")
        self.assertEqual(self.polls.votes(self.state.guild(1)), {4: [11, 12, 13]})

    async def test_deadline_picks_the_top_day_and_the_earliest_on_a_tie(self):
        state = self.state.guild(1)
        state.update(deadline="2026-12-26T00:00:00+00:00", votes={"Segunda-feira": [1, 2], "Domingo": [3, 4], "Terça-feira": [5]})
        await self.polls.tick(self.guild)
        self.assertEqual(self.events, [])
        self.now = datetime.datetime(2026, 12, 25, 22, 0, tzinfo=NOW.tzinfo)
        await self.polls.tick(self.guild)
        self.assertEqual(self.events, [("Game night", "2026-12-27T21:00:00-03:00")])
        self.assertTrue(state["closed"])
        self.assertEqual(await self.vote(1, 1), "Esta enquete já foi encerrada.")

    async def test_weekly_poll_is_posted_once_and_knows_existing_events(self):
        self.now = datetime.datetime(2026, 12, 28, 10, 0, tzinfo=NOW.tzinfo)
        self.guild.scheduled_events = [Fake(name="game night", start_time=self.now + datetime.timedelta(days=2),
                                            status=discord.EventStatus.scheduled)]
        for _ in range(3):
            await self.polls.tick(self.guild)
        self.assertEqual(len(self.sent), 1)
        self.assertIn("Quarta-feira: 0/4 votes ✅", self.sent[0])
        self.assertIsNone(self.state.guild(1)["deadline"])

    async def test_buttons_keep_the_ids_of_posted_polls(self):
        view = polls.PollView(self.polls, {2})
        self.assertEqual([c.custom_id for c in view.children], [f"weekly_poll_{i}" for i in range(7)])
        self.assertEqual([c.disabled for c in view.children].index(True), 2)


class Permissions(unittest.IsolatedAsyncioTestCase):
    """She acts with the rights of whoever is talking to her."""

    async def asyncSetUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.bot = bot.Glados(bot.Settings({"DATA_DIR": folder.name}))
        self.bot.now = lambda: NOW
        self.made, self.sent = [], []

        async def create(guild, name, start, *_):
            self.made.append((name, start.strftime("%a %H:%M")))
            return Fake(name=name, start_time=start, url="https://discord.com/events/1/2")

        self.bot.create_event = create

        async def send(text=None, **_):
            self.sent.append(text)

        self.secret = mock.Mock(spec=discord.TextChannel)
        self.secret.name = "secret"
        self.secret.permissions_for = lambda m: discord.Permissions.none()
        self.open = mock.Mock(spec=discord.TextChannel)
        self.open.name = "geral"
        self.open.permissions_for = lambda m: discord.Permissions(view_channel=True)
        self.channel = Fake(send=send)

    def member(self, **permissions):
        return Fake(guild=Fake(id=1, channels=[self.secret, self.open]), guild_permissions=discord.Permissions(**permissions),
                    voice=None, display_name="Ana")

    async def run_tool(self, member, said, name, **arguments):
        return await self.bot.run_tool(member, self.channel, said, name, arguments)

    async def test_notices_are_background_and_not_her_words(self):
        channel = Fake(id=5)
        self.bot.notices[5].append((NOW - datetime.timedelta(hours=13), "yesterday's"))
        self.bot.notices[5].append((NOW - datetime.timedelta(hours=1), "The disk is full."))
        self.assertIn("] The disk is full.", self.bot.context(Fake(guild=None, id=7), channel, False))
        self.assertNotIn("yesterday's", self.bot.context(Fake(guild=None, id=7), channel, False))
        self.assertNotIn("notices", self.bot.context(Fake(guild=None, id=7), Fake(id=6), False))
        self.assertFalse(self.bot.history)

    async def test_todo_list_is_only_for_its_owner(self):
        s, asked = self.bot.settings, []
        s.todo_url, s.todo_token, s.todo_users = "http://todo", "x", {7}

        async def todo(action, arguments):
            asked.append((action, arguments) if action == "get_weather" else action)
            return "Added."

        self.bot.todo = todo
        owner, other = self.member(), self.member()
        owner.id, other.id = 7, 8
        for guild in (None, owner.guild):
            for member, has_it in ((owner, True), (other, False)):
                names = [t["function"]["name"] for t in self.bot.tools_for(guild, member)]
                self.assertEqual("add_todo" in names, has_it)
                self.assertEqual("switch_receiver" in names, has_it)
                self.assertEqual("device_power" in names, has_it)
                self.assertEqual(names.count("get_weather"), 1)
        self.assertIn("isn't theirs", await self.run_tool(other, "x", "add_todo", item="x"))
        self.assertIn("isn't theirs", await self.run_tool(other, "x", "switch_receiver", input="TV"))
        self.assertIn("isn't theirs", await self.run_tool(other, "x", "device_power", device="desktop", power="off"))
        self.assertEqual(asked, [])
        await self.run_tool(other, "x", "get_weather", place="Lisbon", away=False)
        await self.run_tool(other, "x", "get_weather")   # nobody else gets the weather at the owner's home
        await self.run_tool(owner, "x", "get_weather")
        self.assertEqual(asked, [("get_weather", {"place": "Lisbon", "away": True}), ("get_weather", {"place": "", "away": True}),
                                 ("get_weather", {})])
        self.assertEqual(await self.run_tool(owner, "x", "add_todo", item="x"), "Added.")

    async def test_voice_instructions_stay_out_of_chats(self):
        class Answer:
            status = 200

            async def json(self, **_):
                return {"result": "Nothing yet. The last words of your answer must be this question, with nothing after it: Which one?"}

            async def __aenter__(self):
                return self

            async def __aexit__(self, *_):
                pass

        self.bot.http_session = Fake(post=lambda *_, **__: Answer())
        self.assertEqual(await self.bot.todo("request_media", {}), "Nothing yet. The question for them is: Which one?")

    async def test_home_is_only_for_its_owner_and_only_in_private(self):
        s, asked = self.bot.settings, []
        s.todo_url, s.todo_token, s.todo_users, s.music_url = "http://todo", "x", {7}, "http://music"

        async def service(action, arguments):
            asked.append((action, arguments))
            return "Done."

        self.bot.todo = self.bot.music_at_home = service
        owner, other = Fake(id=7, display_name="Ana"), Fake(id=8, display_name="Bruno")   # no server, so a direct message
        home = {t["function"]["name"] for t in brain.HOME_TOOLS}
        offered = lambda guild, member: {t["function"]["name"] for t in self.bot.tools_for(guild, member)}   # noqa: E731
        self.assertLessEqual(home, offered(None, owner))
        self.assertEqual(home & offered(None, other), set())
        self.assertNotIn("control_home", offered(self.member().guild, owner))
        for name in home:
            self.assertIn("isn't theirs", await self.run_tool(other, "x", name))
        self.assertEqual(asked, [])
        await self.run_tool(owner, "x", "play_music", query="some music", volume=30)
        await self.run_tool(owner, "x", "now_playing")
        await self.run_tool(owner, "lights off", "control_home")
        await self.run_tool(owner, "x", "request_media", title="Dune")
        self.assertEqual(asked, [("play", {"query": "", "volume": 30}), ("playing", {}),
                                 ("control_home", {"request": "lights off", "conversation": "discord-7"}), ("request_media", {"title": "Dune"})])
        # On a server the same words still mean the call.
        in_a_server = self.member()
        in_a_server.id = 7
        self.assertIn("Failed", await self.run_tool(in_a_server, "x", "play_music"))
        self.assertIn("no such tool", await self.run_tool(in_a_server, "x", "control_home"))
        self.assertEqual(len(asked), 4)
        s.music_url = ""
        self.assertEqual(home & offered(None, owner), {"control_home", "request_media"})

    async def test_event(self):
        said = "marca o jogo pra sábado às 9"
        self.assertIn("Manage Events", await self.run_tool(self.member(), said, "create_event", day="sexta"))
        self.assertEqual(self.made, [])
        # The model got both the day and the hour wrong; their words win.
        done = await self.run_tool(self.member(manage_events=True), said, "create_event", day="sexta", hour="09:00")
        self.assertEqual(self.made, [("Game night", "Sat 21:00")])
        self.assertIn("Sábado 26/12 21:00", done)
        self.assertIn("already passed", await self.run_tool(self.member(manage_events=True), "hoje 13:00", "create_event"))

    async def test_channels(self):
        self.assertIn("no channel", await self.run_tool(self.member(), "x", "read_channel", channel="secret"))
        self.assertIn("aren't allowed to read", await self.run_tool(self.member(), "x", "read_channel", channel="#geral"))
        self.assertIn("aren't allowed to write", await self.run_tool(self.member(), "x", "send_message", channel="geral", text="hi"))

    async def test_poll_needs_manage_server(self):
        self.assertIn("Manage Server", await self.run_tool(self.member(), "x", "post_poll"))

    async def test_nobody_gets_pinged(self):
        self.assertEqual(self.bot.allowed_mentions.to_dict(), discord.AllowedMentions.none().to_dict())

    async def test_minecraft_is_only_offered_to_linked_servers(self):
        self.assertFalse(self.bot.has_minecraft(Fake(id=1)))


class CallTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.answered, self.says = [], "GLaDOS, que horas são?"
        ana = Fake(id=7, bot=False, display_name="Ana")
        self.guild = Fake(id=1, get_member={7: ana}.get)

        async def hear(data):
            return self.says

        async def answer_call(c, member, text):
            self.answered.append((member.display_name, text))

        self.bot = Fake(settings=bot.Settings({"VOICE_IDLE_LEAVE_SECONDS": "0.2"}), calls={}, listening=True,
                        speech=Fake(hear=hear), memes=lambda _: Fake(triggered=lambda text: None), answer_call=answer_call)
        self.call = self.bot.calls[1] = call.Call(self.bot, self.guild, None)
        self.people = [ana]
        self.client = Fake(channel=Fake(members=self.people), is_connected=lambda: True, is_deaf=False, is_playing=lambda: False,
                           listen=lambda f: None, stop_listening=lambda: None, disconnect=mock.AsyncMock())

        async def connect(**_):
            return self.client

        self.client.channel.connect = connect
        await self.call.join(self.client.channel)

    async def speak(self):
        self.call.utterances.talking[7] = [bytearray(32000), 0, 0]   # a second of sound, long finished
        await asyncio.sleep(0.25)

    async def test_answers_only_to_her_name(self):
        await self.speak()
        self.says = "Gelados, toca uma música"   # what speech-to-text makes of her name
        await self.speak()
        self.says = "Que horas são?"
        await self.speak()
        self.assertEqual([text for _, text in self.answered], ["GLaDOS, que horas são?", "GLaDOS, toca uma música"])
        await self.call.leave()

    async def test_waits_for_what_comes_after_her_name(self):
        with mock.patch.object(call, "WAIT_FOR_REQUEST", 0.5):
            self.says = "Thank you, Gladys."   # what "Hey GLaDOS" became once
            await self.speak()
            self.assertEqual(self.answered, [])
            self.says = "Turn on the couch light."
            await self.speak()
            self.assertEqual(self.answered, [("Ana", "Thank you, GLaDOS. Turn on the couch light.")])
            # Nothing follows, so she answers to her name.
            self.says = "Hey GLaDOS."
            await self.speak()
            await asyncio.sleep(0.6)
            self.assertEqual(self.answered[1:], [("Ana", "Hey GLaDOS.")])
            # They pause in the middle, and go on before she has worked out the first half.
            self.says = "GLaDOS, turn on the couch light."
            ana, now = self.guild.get_member(7), time.monotonic()
            self.call.utterances.talking[7] = [bytearray(32000), now, now]
            self.call.request = call.Request(ana, now)
            self.call.request.pieces.append(self.says)
            await asyncio.sleep(0.25)
            self.assertEqual(len(self.answered), 2)
            self.says = "And make it warm."
            await self.speak()
            self.assertEqual(self.answered[2:], [("Ana", "GLaDOS, turn on the couch light. And make it warm.")])
        await self.call.leave()

    async def test_leaves_when_alone(self):
        self.people.clear()
        await asyncio.sleep(0.6)
        self.assertEqual(self.bot.calls, {})
        self.client.disconnect.assert_awaited_once()
        self.assertTrue(self.call.task.done())


class JukeboxTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.started, self.told, self.picked = [], [], 0

        def start(song):
            self.started.append(song.title)
            return object()

        async def tell(text):
            self.told.append(text)

        self.box = jukebox.Jukebox(start, lambda: self.started.append(None), tell)

    def add(self, *titles):
        return [self.box.add(jukebox.Song(t, "http://x/" + t)) for t in titles]

    async def end(self, heard=True):
        self.box.ended(self.box.playing, heard)
        await asyncio.sleep(0.01)

    def waiting(self):
        return [s.title for s in self.box.waiting]

    async def radio(self):
        async def pick(query, avoid):
            self.picked += 1
            return self.picked, f"radio {self.picked}", "http://x"

        radio = jukebox.Radio(pick)
        return self.box.start_radio(radio, await radio.next())

    async def test_songs_play_in_the_order_they_were_asked_for(self):
        self.assertEqual(self.add("a", "b", "c"), [0, 1, 2])
        await self.end()
        self.assertEqual(self.box.skip().title, "b")
        await self.end()
        self.assertEqual(self.started, ["a", "b", "c", None])
        self.assertFalse(self.box.active)
        self.assertEqual(self.add("d"), [0])

    async def test_a_song_that_ends_while_someone_skips_counts_once(self):
        self.add("a", "b", "c")
        old = self.box.playing
        self.box.skip()
        self.box.ended(old, True)
        self.assertEqual(self.box.current.title, "b")

    async def test_repeat_and_loop(self):
        self.add("a", "b")
        self.box.set_repeat("song")
        await self.end()
        self.assertEqual(self.started, ["a", "a"])
        self.box.skip()
        self.assertEqual((self.box.current.title, self.box.repeat), ("b", "off"))
        self.add("c")
        self.box.set_repeat("queue")
        for _ in range(3):
            await self.end()
        self.assertEqual(self.started, ["a", "a", "b", "c", "b", "c"])
        self.box.set_repeat("off")
        await self.end()
        await self.end()
        self.assertFalse(self.box.active)

    async def test_a_song_that_cannot_be_played_does_not_go_round(self):
        self.add("a")
        self.box.set_repeat("queue")
        await self.end(heard=False)
        self.assertFalse(self.box.active)
        self.add("a")
        self.box.set_repeat("song")
        await self.end(heard=False)
        self.assertFalse(self.box.active)
        self.assertEqual(self.told, ["I couldn't play a."] * 2)

    async def test_shuffle(self):
        self.add("now", *"abcdefgh")
        self.assertEqual(self.box.shuffle(), 8)
        self.assertEqual((self.box.current.title, sorted(self.waiting())), ("now", list("abcdefgh")))

    async def test_radio_goes_on_and_lets_requests_first(self):
        self.assertTrue(await self.radio())
        await self.end()
        self.add("wish")
        await self.end()
        await self.end()
        self.assertEqual(self.started, ["radio 1", None, "radio 2", "wish", None, "radio 3"])
        self.box.stop()
        self.assertFalse(self.box.active)
        self.add("a", "b")
        self.assertFalse(await self.radio())
        await self.end()
        await self.end()
        self.assertEqual(self.started[-4:], ["a", "b", None, "radio 5"])

    async def test_stop_while_the_radio_looks_for_a_song(self):
        await self.radio()
        self.box.ended(self.box.playing, True)
        self.box.stop()
        await asyncio.sleep(0.01)
        self.assertFalse(self.box.active)

    async def test_radio_without_sound_gives_up(self):
        await self.radio()
        for _ in range(5):
            await self.end(heard=False)
        self.assertFalse(self.box.active)
        self.assertEqual(self.told, ["The radio is off: its songs make no sound"])


class MusicInACall(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.bot = bot.Glados(bot.Settings({"DATA_DIR": folder.name, "MUSIC_URL": "http://music"}))
        self.asked = []

        async def ask_music(action, body):
            self.asked.append((action, body["query"]))
            title = body["query"] or f"song {len(self.asked)}"
            return {"id": title, "title": title, "url": "http://x"}

        async def tell(text):
            pass

        self.bot.ask_music = ask_music
        guild, channel = Fake(id=1), Fake()
        self.ana = Fake(guild=guild, voice=Fake(channel=channel), display_name="Ana")
        self.bea = Fake(guild=guild, voice=None, display_name="Bea")
        self.box = jukebox.Jukebox(lambda song: object(), lambda: None, tell)
        self.bot.calls[1] = Fake(connected=True, channel=channel, jukebox=self.box, mixer=Fake(active=False), stop=self.box.stop)

    async def tool(self, name, member=None, **arguments):
        return await self.bot.run_tool(member or self.ana, None, "x", name, arguments)

    async def test_tools(self):
        self.assertEqual(await self.tool("skip_song"), "Failed: Nothing is playing.")
        self.assertEqual(await self.tool("play_music", query="a"), "Playing a.")
        self.assertEqual(await self.tool("play_music", query="b"), "Queued b. It plays next.")
        self.assertEqual(await self.tool("play_music", query="c"), "Queued c. 2 songs come before it.")
        self.assertEqual(await self.tool("shuffle_queue"), "Shuffled the 2 songs in the queue.")
        self.assertRegex(await self.tool("read_queue", self.bea), r"^Playing: a\n1\. [bc]\n2\. [bc]$")
        self.assertIn("round and round", await self.tool("repeat_music", what="queue"))
        self.assertRegex(await self.tool("skip_song"), r"^Skipped a\. Playing [bc]\.$")
        self.assertIn("The radio is on, with queen", await self.tool("play_radio", query="queen"))
        self.assertIn("another call", await self.tool("play_radio", self.bea))
        self.assertIn("not in a call", await self.tool("skip_song", self.bea))
        self.assertIn("not in a call", await self.tool("clear_queue", self.bea))
        self.box.waiting.append(jukebox.Song("z", "u"))
        self.assertIn("The queue is empty now", await self.tool("clear_queue"))
        self.assertTrue(self.box.current)
        self.assertEqual((len(self.box.waiting), self.box.repeat), (0, "off"))
        self.assertIn("already empty", await self.tool("clear_queue"))
        self.bot.settings.music_url = "http://music"
        with mock.patch.object(self.bot, "music_was_stopped", mock.AsyncMock()) as told, mock.patch.object(self.bot, "may_use_todos", lambda m: m is self.ana):
            self.assertIn("not in a call", await self.tool("stop_music", self.bea))
            told.assert_not_awaited()
            self.assertIn("Stopped", await self.tool("stop_music"))
            told.assert_awaited_once()
        self.assertFalse(self.box.active)

    async def test_loop_and_her_own_words(self):
        await self.tool("play_music", query="a")
        for said, repeat in {"GLaDOS, could you repeat what you just said?": "off", "GLaDOS, loop.": "queue",
                             "GLaDOS, loop this song": "song", "repeat it": "song"}.items():
            self.box.set_repeat("off")
            await self.bot.run_tool(self.ana, None, said, "repeat_music", {"what": "song"})
            self.assertEqual(self.box.repeat, repeat, said)

    async def test_the_library_as_a_whole_is_the_radio(self):
        for query, action in {"songs from my library": "radio", "the radio": "radio", "minha biblioteca": "radio",
                              "Radio Ga Ga": "play", "a song from my library": "play", "something": "play"}.items():
            self.asked.clear()
            await self.tool("play_music", query=query)
            self.assertEqual(self.asked[0][0], action, query)
        self.asked.clear()
        await self.tool("play_radio", query="my library")
        self.assertEqual(self.asked, [("radio", "")])


class MemeTest(unittest.TestCase):
    def test_parse(self):
        self.assertEqual(memes.parse("https://youtu.be/abc 0:10-1:05 é isso aí | that's it => Exatamente."),
                         ("https://youtu.be/abc", (10, 65), ["é isso aí", "that's it"], "Exatamente."))
        self.assertEqual(memes.parse("oi"), (None, None, ["oi"], ""))
        with self.assertRaises(memes.MemeError):
            memes.parse("0:20-0:10 oi")

    def test_only_youtube(self):
        for link, ok in {"https://www.youtube.com/watch?v=1": True, "https://youtu.be/1": True,
                         "http://192.168.1.110:8123/": False, "https://youtube.com.evil.example/": False,
                         "file:///etc/passwd": False}.items():
            self.assertEqual(memes.is_youtube(link), ok, link)

    def test_trigger_and_cooldown(self):
        with tempfile.TemporaryDirectory() as folder:
            book = memes.Memes(folder)
            meme = book.add(["é isso aí"], "Exatamente.")
            self.assertIsNone(book.triggered("isso"))
            self.assertEqual(book.triggered("Então, É ISSO AÍ!"), meme)
            book.mark(meme)
            self.assertIsNone(book.triggered("é isso aí"))
            book.played[meme["id"]] = time.monotonic() - 61
            self.assertEqual(memes.Memes(folder).find("e isso ai"), meme)
            book.remove(meme)
            self.assertEqual(memes.Memes(folder).items, [])


class Pieces(unittest.TestCase):
    def test_brat(self):
        self.assertEqual(brat.parse("white #ff0000 #00f oi gente"), ("white", ["#ff0000", "#00f"], "oi gente"))
        self.assertEqual(brat.parse("green"), ("green", [], "green"))
        if FONT:
            image = Image.open(io.BytesIO(brat.render("oi", "banner", "#ff0000", font_path=str(FONT))))
            self.assertEqual((image.size, image.getpixel((2, 2))), ((1500, 500), (255, 0, 0)))

    def test_chunks(self):
        parts = list(bot.chunks("palavra " * 600))
        self.assertTrue(all(len(p) <= 2000 for p in parts))
        self.assertEqual(" ".join(parts).split(), ["palavra"] * 600)

    def test_minecraft_facts(self):
        self.assertEqual(minecraft.describe({"id": 3, "type": "server_offline", "data": {"reason": "crash"}}),
                         "Minecraft server is offline. (reason: crash)")


class OnlineOrAway(unittest.IsolatedAsyncioTestCase):
    async def test_follows_the_model(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        her, sent, answers = bot.Glados(bot.Settings({"DATA_DIR": folder.name})), [], []

        async def status():
            answer = answers.pop(0)
            if isinstance(answer, Exception):
                raise answer
            return answer

        async def change(status):
            if broken:
                raise OSError("no connection")
            sent.append(str(status))

        her.orchestrator_status, her.change_presence, her.is_ready = status, change, lambda: True
        her.profile_checked, her._connection.user, broken = True, "GLaDOS", False

        async def check(*new):
            answers.extend(new)
            for _ in new:
                await her.show_status.coro(her)
            found = sent[:]
            sent.clear()
            return found

        on, off = {"llm_loaded": True}, {"llm_loaded": False}
        self.assertEqual(await check(on, on, off, off, on), ["online", "idle", "online"])   # only changes are sent
        self.assertEqual(await check(bot.aiohttp.ClientError(), TimeoutError()), ["idle"])
        self.assertEqual(await check({}), ["online"])   # an older orchestrator
        await her.on_ready()                            # signed in again: Discord forgot it
        self.assertEqual(await check(on), ["online"])
        broken = True
        self.assertEqual(await check(off), [])
        broken = False
        self.assertEqual(await check(off), ["idle"])    # tried again


if __name__ == "__main__":
    unittest.main()
