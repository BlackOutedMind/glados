"""Reminders: said out loud at home through Home Assistant, and sent as a Discord message by the bot.

They are kept in a file here and not in Home Assistant, so that they survive a restart of either. A reminder that was due while this
service was off comes late rather than never. Standard library only.
"""

import datetime
import json
import logging
import os
import random
import re
import threading
import time
import urllib.request
from pathlib import Path
from zoneinfo import ZoneInfo

import when

log = logging.getLogger("glados-reminders")

MOST = 200
AGAIN_SECONDS = 60        # between two tries to deliver one
SAY_FOR = datetime.timedelta(minutes=15)    # nobody wants to hear at night what was due in the evening
SEND_FOR = datetime.timedelta(days=1)
SNOOZE = datetime.timedelta(hours=2)        # for how long "remind me again in ten minutes" is about the last one
LINES = ["You asked me to remember this, because you can't.", "I have kept my part of the arrangement. Now it's your turn.",
         "Your memory has been outsourced to me. You're welcome.", "I counted the seconds. All of them."]


def split(wish, now):
    """("check the oven", "in two minutes") for a wish in one piece, with the time before or after. Without a time, the second is empty."""
    wish = re.sub(r"^(?:remind me|set (?:me )?a reminder|me lembr[ae]|lembr[ae][ -]me)\b[ ,:]*", "", " ".join(str(wish or "").split()), flags=re.I)
    words = wish.rstrip(".!? ").split(" ")

    def is_time(some):
        try:
            when.read(" ".join(some), now)
            return True
        except when.Unclear as e:
            return "over today" in str(e)

    for end in range(len(words) - 1, 0, -1):   # the longest one first: "tomorrow at 9", not "tomorrow"
        if is_time(words[:end]) and re.match(r"(?:to|about|that|of|de|para|pra|que|sobre)$", words[end], re.I):
            return " ".join(words[end:]), " ".join(words[:end])
    for start in range(1, len(words)):
        if is_time(words[start:]):
            return " ".join(words[:start]), " ".join(words[start:])
    return wish, ""


class Reminders:
    def __init__(self, path, zone, say, send=None, now=None):
        """zone() names the user's time zone, say(text) speaks at home, send(text, note) gives her line and whether the message was sent."""
        self.path, self.zone, self.say, self.send = Path(path), zone, say, send
        self.clock = now or (lambda: datetime.datetime.now(datetime.timezone.utc))
        self.lock, self.changed = threading.RLock(), threading.Event()
        try:
            self.data = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            self.data = {}
        self.data = {"zone": None, "waiting": [], "due": [], "last": None, "count": 0, **self.data}

    def save(self):
        """Replace the file in one step, so that a crash can't leave half of it."""
        temporary = self.path.with_suffix(".tmp")
        temporary.write_text(json.dumps(self.data, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(temporary, self.path)

    def now(self):
        """The time where the user is. The zone is remembered for when Home Assistant is off."""
        try:
            zone = self.zone()
        except OSError:
            zone = self.data["zone"]
            if not zone:
                raise
        if zone != self.data["zone"]:
            with self.lock:
                self.data["zone"] = zone
                self.save()
        return self.clock().astimezone(ZoneInfo(zone))

    @staticmethod
    def moment(reminder, now):
        return datetime.datetime.fromisoformat(reminder["at"]).astimezone(now.tzinfo)

    def describe(self, reminder, now):
        at = self.moment(reminder, now)
        if repeat := reminder.get("repeat"):
            return f"{when.say_repeat(repeat, at)} at {when.clock(at)}, next {when.say(at, now)}"
        return when.say(at, now)

    def add(self, about, said):
        now = self.now()
        if not str(said or "").strip():
            about, said = split(about, now)
        about = re.sub(r"^(?:to|that|about|of|me to|for|de|para|pra|que|sobre)\s+", "", " ".join(str(about or "").split()), flags=re.I)[:300]
        with self.lock:
            last = self.data["last"]
            if re.fullmatch(r"(?:me |it |this |that )?(?:again|snooze|later|it|this|that)?", about, re.I):
                if not last or now - datetime.datetime.fromisoformat(last["at"]) > SNOOZE:
                    raise when.Unclear("Nothing was set. The last words of your answer must be this question, with nothing after it: "
                                       "What should I remind you of?")
                about = last["text"]
            if not str(said or "").strip():
                raise when.Unclear("Nothing was set, because no time was given. The last words of your answer must be this question, "
                                   "with nothing after it: When should I remind you?")
            try:
                found = when.read(said, now)
            except when.Unclear as e:
                raise when.Unclear(f"Nothing was set. {e} The last words of your answer must be this question, with nothing after it: "
                                   "When should I remind you?") from None
            start = found.start
            if found.all_day:
                start = start.replace(hour=9)
                if start <= now and found.repeat:
                    start = when.following(start, found.repeat)
                elif start <= now and start.date() == now.date():
                    raise when.Unclear("Nothing was set. The last words of your answer must be this question, with nothing after it: At what time today?")
            if start <= now:
                raise when.Unclear("Nothing was set. That time is already over. Ask when it should be.")
            new = {"text": about, "at": start.isoformat(), **({"repeat": found.repeat, "first": start.isoformat()} if found.repeat else {})}
            # The microphone at home and the one in a Discord call can both hear a wish.
            same = next((r for r in self.data["waiting"] if r["text"].casefold() == about.casefold() and r.get("repeat") == new.get("repeat")
                         and abs(self.moment(r, now) - start) < datetime.timedelta(seconds=90)), None)
            if same:
                return f'That reminder is already set: "{same["text"]}", {self.describe(same, now)}.'
            if len(self.data["waiting"]) >= MOST:
                raise when.Unclear(f"Nothing was set. There are already {MOST} reminders. Some have to be cancelled first.")
            self.data["count"] += 1
            self.data["waiting"].append({"id": self.data["count"], **new})
            self.save()
        self.changed.set()
        return f'Reminder set: "{about}", {self.describe(new, now)}. Say the day and time in your answer.'

    def waiting(self):
        """[{id, text, category}], the next one first. The category says when."""
        now = self.now()
        with self.lock:
            found = sorted(self.data["waiting"], key=lambda r: self.moment(r, now))
            return [{"id": r["id"], "text": r["text"], "category": self.describe(r, now)} for r in found]

    def drop(self, ids):
        with self.lock:
            self.data["waiting"] = [r for r in self.data["waiting"] if r["id"] not in ids]
            self.save()

    # Delivery

    def collect(self, now):
        """Move what is due from the waiting ones to those being delivered. A repeating one waits for its next time."""
        with self.lock:
            due = [r for r in self.data["waiting"] if self.moment(r, now) <= now]
            for reminder in due:
                at = self.moment(reminder, now)
                self.data["due"].append({"text": reminder["text"], "at": reminder["at"], "say": True, "send": self.send is not None})
                if repeat := reminder.get("repeat"):
                    first = datetime.datetime.fromisoformat(reminder["first"]).astimezone(now.tzinfo)
                    while at <= now:   # those missed while this was off are told once
                        at = when.following(at, repeat, first)
                    reminder["at"] = at.isoformat()
                else:
                    self.data["waiting"].remove(reminder)
            if due:
                self.save()

    def deliver(self, reminder, now):
        """Try what is still missing. True once there is nothing left to try."""
        at = self.moment(reminder, now)
        late = now - at
        note = f"This was due {when.say(at, now)}." if late > datetime.timedelta(minutes=5) else ""
        reminder["say"] = reminder["say"] and late < SAY_FOR
        if reminder["send"]:
            line = None
            try:
                line, reached = self.send(reminder["text"], note)
                reminder["send"] = not reached
            except (OSError, ValueError, KeyError, TypeError) as e:
                log.warning("The bot didn't send a reminder: %s", e)
            reminder.setdefault("line", line or random.choice(LINES))
        if reminder["say"]:
            text = f"Reminder: {reminder['text'].rstrip('.')}. {note} {reminder.get('line') or random.choice(LINES)}"
            try:
                reminder["say"] = not self.say(" ".join(text.split()))
            except OSError as e:
                log.warning("Home Assistant didn't say a reminder: %s", e)
        reminder["send"] = reminder["send"] and late < SEND_FOR
        return not reminder["say"] and not reminder["send"]

    def tick(self):
        """Deliver what is due. Returns the seconds until there may be more to do."""
        now = self.now()
        self.collect(now)
        with self.lock:
            due = list(self.data["due"])
        for reminder in due:
            finished = self.deliver(reminder, now)
            with self.lock:
                if finished:
                    self.data["due"].remove(reminder)
                self.data["last"] = {"text": reminder["text"], "at": self.now().isoformat()}
                self.save()
        with self.lock:
            if self.data["due"]:
                return AGAIN_SECONDS
            now = self.now()
            following = min((self.moment(r, now) for r in self.data["waiting"]), default=None)
        # Never long, because the clock can be set and the computer can sleep.
        return min(max((following - now).total_seconds(), 0), 30) if following else 30

    def run(self):
        while True:
            self.changed.clear()
            try:
                pause = self.tick()
            except Exception:   # one bad reminder must not end all the others
                log.exception("Reminders")
                pause = AGAIN_SECONDS
            self.changed.wait(pause)

    def start(self):
        self.save()   # better to notice at the start that the folder can't be written
        threading.Thread(target=self.run, name="reminders", daemon=True).start()


class Bot:
    """The Discord bot, which writes her line and sends it to the people in TODO_USERS."""

    def __init__(self, url, token):
        self.url, self.token = url.rstrip("/"), token

    def __call__(self, text, note):
        request = urllib.request.Request(f"{self.url}/reminders", json.dumps({"text": text, "note": note}).encode(),
                                         {"Authorization": f"Bearer {self.token}", "Content-Type": "application/json"})
        with urllib.request.urlopen(request, timeout=40) as response:
            answer = json.load(response)
        return answer["line"], bool(answer["sent"])


class Zone:
    """Home Assistant's time zone, asked for once an hour."""

    def __init__(self, home):
        self.home, self.name, self.asked = home, None, 0.0

    def __call__(self):
        if not self.name or time.monotonic() - self.asked > 3600:
            try:
                self.name = self.home.call("/api/config")["time_zone"]
            except (OSError, KeyError, TypeError) as e:
                if not self.name:
                    raise OSError(f"The time zone is unknown: {e}") from e
            self.asked = time.monotonic()
        return self.name
