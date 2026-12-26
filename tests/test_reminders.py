"""Run with: python3 -m unittest discover tests"""

import datetime
import json
import logging
import importlib.util
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "todo"))
import reminders
import when

spec = importlib.util.spec_from_file_location("todo_server_too", Path(when.__file__).with_name("server.py"))
server = importlib.util.module_from_spec(spec)
spec.loader.exec_module(server)

UTC = datetime.timezone.utc


class Reminders(unittest.TestCase):
    def setUp(self):
        logging.disable(logging.CRITICAL)
        self.addCleanup(logging.disable, logging.NOTSET)
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "reminders.json"
        self.time = datetime.datetime(2026, 12, 26, 19, 0, tzinfo=UTC)   # 2 PM, a Saturday
        self.said, self.sent, self.phone, self.discord, self.home = [], [], True, True, True
        self.open()

    def open(self):
        self.reminders = reminders.Reminders(self.path, self.zone, self.say, self.send, lambda: self.time)
        self.list = server.TodoList(None)
        self.list.read = lambda *_: []   # no tasks
        self.list.reminders = self.reminders

    def zone(self):
        if not self.home:
            raise OSError("off")
        return "America/New_York"

    def say(self, text):
        if self.phone:
            self.said.append(text)
        return self.phone

    def send(self, text, note):
        if not self.discord:
            raise OSError("off")
        self.sent.append((text, note))
        return "How sad.", True

    def later(self, **delta):
        self.time += datetime.timedelta(**delta)
        return self.reminders.tick()

    def test_once(self):
        self.assertEqual(self.list.set_reminder("to call mom.", "at 5"), 'Reminder set: "call mom.", today at 5 PM. Say the day and time in your answer.')
        self.assertIn("already set", self.list.set_reminder("Call mom.", "5 pm"))
        self.assertEqual(self.later(hours=2, minutes=59, seconds=50), 10)
        self.assertEqual(self.said, [])
        self.later(seconds=10)
        self.assertEqual(self.said, ["Reminder: call mom. How sad."])
        self.assertEqual(self.sent, [("call mom.", "")])
        self.later(minutes=5)
        self.assertEqual((len(self.said), self.list.list_reminders()), (1, "There are no reminders."))

    def test_repeating(self):
        self.assertIn("every Monday at 8 PM, next Monday, December 28 at 8 PM", self.list.set_reminder("take out the trash", "every Monday at 8 pm"))
        self.later(days=2, hours=6)
        self.assertEqual(len(self.said), 1)
        self.assertIn("next Monday, January 4 at 8 PM", self.list.list_reminders())
        self.later(days=21, minutes=1)   # missed three: told once
        self.assertEqual(len(self.sent), 2)
        self.assertIn("next Monday, January 25", self.list.list_reminders())

    def test_survives_a_restart_and_comes_late(self):
        self.list.set_reminder("the oven", "in 20 minutes")
        self.time += datetime.timedelta(hours=1)
        self.home = False   # Home Assistant isn't there either
        self.open()
        self.reminders.tick()
        self.assertEqual(self.said, [])   # too late to say it out loud
        self.assertEqual(self.sent, [("the oven", "This was due today at 2:20 PM.")])

    def test_each_way_is_tried_again_alone(self):
        self.list.set_reminder("the oven", "in 1 minute")
        self.discord = self.phone = False
        self.assertEqual(self.later(minutes=1), reminders.AGAIN_SECONDS)
        self.phone = True
        self.later(minutes=1)
        self.later(minutes=1)
        self.assertEqual((len(self.said), len(self.sent)), (1, 0))
        self.discord = True
        self.later(minutes=1)
        self.later(minutes=1)
        self.assertEqual((len(self.said), len(self.sent)), (1, 1))
        self.assertEqual(json.loads(self.path.read_text())["due"], [])

    def test_gives_up_after_a_day(self):
        self.list.set_reminder("the oven", "in 1 minute")
        self.discord = self.phone = False
        self.later(minutes=1)
        self.later(days=1)
        self.assertEqual(self.reminders.data["due"], [])

    def test_again(self):
        with self.assertRaisesRegex(when.Unclear, "What should I remind you of"):
            self.list.set_reminder("again", "in 10 minutes")
        self.list.set_reminder("the oven", "in 1 minute")
        self.later(minutes=1)
        self.assertIn('"the oven", today at 2:11 PM', self.list.set_reminder("me again", "in 10 minutes"))

    def test_asks(self):
        for about, said, question in (("the oven", "", "When should I"), ("the oven", "today", "At what time today"), ("the oven", "yesterday", "already over"),
                                      ("the oven", "someday", "can't be read")):
            with self.subTest(said), self.assertRaisesRegex(when.Unclear, question):
                self.list.set_reminder(about, said)
        self.assertEqual(self.list.set_reminder("pay rent", "tomorrow"), 'Reminder set: "pay rent", tomorrow at 9 AM. Say the day and time in your answer.')

    def test_in_one_piece(self):
        now = self.reminders.now()
        for wish, wanted in {"remind me in two minutes to check the oven": ("to check the oven", "in two minutes"),
                             "Remind me to call mom tomorrow at 9 am.": ("to call mom", "tomorrow at 9 am"),
                             "remind me every Monday at 8 PM to water the plants": ("to water the plants", "every Monday at 8 PM"),
                             "remind me tomorrow about the 3 o'clock meeting": ("about the 3 o'clock meeting", "tomorrow"),
                             "me lembra de pagar a conta amanhã às 9": ("de pagar a conta", "amanhã às 9"),
                             "set a reminder for 5 pm to stretch": ("to stretch", "for 5 pm"),
                             "remind me to pay the rent": ("to pay the rent", "")}.items():
            with self.subTest(wish):
                self.assertEqual(reminders.split(wish, now), wanted)
        self.assertIn('"check the oven", today at 2:02 PM', self.list.set_reminder("remind me in two minutes to check the oven"))

    def test_cancel(self):
        with self.assertRaisesRegex(server.Problem, "no reminders"):
            self.list.cancel_reminder("x")
        self.list.set_reminder("check the oven", "in 1 hour")
        self.list.set_reminder("call the bank", "tomorrow at 9")
        self.list.set_reminder("call mom", "tomorrow at 5")
        with self.assertRaisesRegex(server.Problem, "more than one"):
            self.list.cancel_reminder("call")
        with self.assertRaisesRegex(server.Problem, "among the reminders"):
            self.list.cancel_reminder("dentist")
        self.assertIn("check the oven", self.list.cancel_reminder("the oven"))
        self.assertIn("call the bank", self.list.cancel_reminder("all"))
        self.assertEqual(self.list.list_reminders(), "There are no reminders.")


if __name__ == "__main__":
    unittest.main()
