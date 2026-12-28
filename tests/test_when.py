"""Run with: python3 -m unittest discover tests"""

import datetime
import sys
import unittest
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "todo"))
import when

NOW = datetime.datetime(2026, 12, 26, 14, 10, tzinfo=ZoneInfo("America/New_York"))   # a Saturday


def show(said, **more):
    found = when.read(said, NOW, **more)
    text = f"{found.start:%m-%d}" + ("" if found.all_day else f" {found.start:%H:%M}")
    text += f" {when.say_repeat(found.repeat, found.start)}" if found.repeat else ""
    return text + (f" -> {found.end:%m-%d %H:%M}" if found.end else "")


class When(unittest.TestCase):
    def check(self, cases):
        for said, wanted in cases.items():
            with self.subTest(said):
                self.assertEqual(show(said), wanted)

    def test_from_now(self):
        self.check({"in 20 minutes": "12-26 14:30", "in half an hour": "12-26 14:40", "in an hour and a half": "12-26 15:40",
                    "in twenty-five minutes": "12-26 14:35", "20 minutes": "12-26 14:30", "10 minutes from now": "12-26 14:20",
                    "in 2 hours and 15 minutes": "12-26 16:25", "in 3 days at 5": "12-29 17:00", "in a week": "01-02",
                    "daqui a 20 minutos": "12-26 14:30", "em meia hora": "12-26 14:40"})

    def test_a_bare_hour_is_the_likely_one(self):
        self.check({"at 5": "12-26 17:00", "at 9": "12-26 21:00", "at 2": "12-27 14:00", "tomorrow at 9": "12-27 09:00", "tomorrow at 5": "12-27 17:00",
                    "at 5 in the morning": "12-27 05:00", "7 tonight": "12-26 19:00", "noon": "12-27 12:00", "at midnight": "12-27 00:00"})
        self.assertEqual(show("Friday at 8", late=True), "01-01 20:00")   # a dinner

    def test_times_as_they_are_written(self):
        self.check({"5:30 p.m.": "12-26 17:30", "530 pm": "12-26 17:30", "8:15pm": "12-26 20:15", "tomorrow at 1700": "12-27 17:00",
                    "half past seven": "12-26 19:30", "a quarter to 6": "12-26 17:45", "tomorrow at eight thirty": "12-27 08:30",
                    "2026-12-28T15:00:00Z": "12-28 15:00", "amanhã às 15h30": "12-27 15:30", "sexta às 20h": "01-01 20:00"})

    def test_days(self):
        self.check({"tomorrow": "12-27", "Monday at 10": "12-28 10:00", "next Friday": "01-01", "on Saturday at 5": "12-26 17:00",
                    "January 3rd": "01-03", "3 de março": "03-03", "the second of March": "03-02", "the 5th at 3": "01-05 15:00",
                    "Wednesday the 30th at 2": "12-30 14:00", "Friday, January 1 at 4 PM": "01-01 16:00", "tomorrow morning": "12-27 09:00",
                    "tonight": "12-26 20:00", "all day tomorrow": "12-27", "dia 5 às 10h": "01-05 10:00"})

    def test_repeating(self):
        self.check({"every day at 8": "12-27 08:00 every day", "every Monday at 9 am": "12-28 09:00 every Monday",
                    "every Tuesday and Thursday at 18:30": "12-29 18:30 every Tuesday and Thursday", "every weekday at 7:30": "12-28 07:30 every weekday",
                    "March 3 every year": "03-03 every year", "every month on the 31st at 10": "12-31 10:00 every month",
                    "every other week on Friday": "01-01 every 2 weeks on Friday", "toda segunda às 9 da manhã": "12-28 09:00 every Monday"})

    def test_ends(self):
        self.check({"tomorrow from 3 to 4 pm": "12-27 15:00 -> 12-27 16:00", "from 9 to 11 pm tomorrow": "12-27 21:00 -> 12-27 23:00",
                    "tomorrow 9 to 5pm": "12-27 09:00 -> 12-27 17:00", "tomorrow at 3 for 2 hours": "12-27 15:00 -> 12-27 17:00",
                    "December 27 to 30": "12-27 -> 12-31 00:00", "Friday 3-4pm": "01-01 15:00 -> 01-01 16:00", "das 9 às 11 amanhã": "12-27 09:00 -> 12-27 11:00"})

    def test_refuses_what_it_cannot_read(self):
        for said in ("", "later", "soon", "blah at 5", "May 40", "25:00", "3/4", "every 2 hours", "today at 1", "Christmas at 5"):
            with self.subTest(said), self.assertRaises(when.Unclear):
                when.read(said, NOW)

    def test_clock_change(self):
        before = datetime.datetime(2027, 3, 14, 1, 30, tzinfo=NOW.tzinfo)   # clocks go from 2 to 3
        self.assertEqual(when.read("in an hour", before).start.hour, 3)
        self.assertEqual(when.following(before.replace(day=13, hour=9), {"freq": "DAILY"}).hour, 9)

    def test_following(self):
        last = datetime.datetime(2027, 1, 31, 10, tzinfo=NOW.tzinfo)
        february = when.following(last, {"freq": "MONTHLY"}, last)
        self.assertEqual((february.month, february.day), (2, 28))
        self.assertEqual(when.following(february, {"freq": "MONTHLY"}, last).day, 31)
        friday = datetime.datetime(2027, 1, 1, 8, tzinfo=NOW.tzinfo)
        self.assertEqual(when.following(friday, {"freq": "WEEKLY", "days": [0, 4]}).day, 4)
        self.assertEqual(when.following(friday, {"freq": "WEEKLY", "interval": 2, "days": [4]}).day, 15)
        self.assertEqual(when.rrule({"freq": "WEEKLY", "interval": 2, "days": [0, 4]}), "RRULE:FREQ=WEEKLY;INTERVAL=2;BYDAY=MO,FR")

    def test_periods(self):
        for said, wanted in {"": "12-26 01-02", "today": "12-26 12-27", "tomorrow afternoon": "12-27 12-28", "this week": "12-26 12-28", "next week": "12-28 01-04",
                             "Friday": "01-01 01-02", "January": "01-01 02-01", "next 3 days": "12-26 12-29", "from Monday to Wednesday": "12-28 12-31",
                             "semana que vem": "12-28 01-04", "tonight": "12-26 12-27"}.items():
            with self.subTest(said):
                self.assertEqual(" ".join(f"{d:%m-%d}" for d in when.span(said, NOW)), wanted)

    def test_shift(self):
        self.assertEqual(when.shift("back an hour"), datetime.timedelta(hours=1))
        self.assertEqual(when.shift("30 minutes earlier"), datetime.timedelta(minutes=-30))
        self.assertIsNone(when.shift("to Thursday"))
        self.assertIsNone(when.shift("in an hour"))

    def test_said_back(self):
        self.assertEqual(when.say(NOW, NOW), "today at 2:10 PM")
        self.assertEqual(when.say(NOW + 3 * when.DAY, NOW, True), "Tuesday, December 29")
        self.assertEqual(when.say(NOW + 100 * when.DAY, NOW, True), "Monday, April 5, 2027")


if __name__ == "__main__":
    unittest.main()
