"""Learns at which hours she is used, so that the chat model can be loaded just before.

Keeps only dates and hours, never who asked or what. An hour counts as usual when she
was used then on at least half of the last weeks' same weekdays (and at least twice),
or on at least half of the last 14 days. Before a week has passed, nothing is usual.
"""

import datetime
import json
import logging
import os
from pathlib import Path

log = logging.getLogger("glados-orchestrator")

WEEKS = 4
RECENT_DAYS = 14
FIRST_DAYS = 7
DAY = datetime.timedelta(days=1)


class Habits:
    def __init__(self, path, minutes_before=10):
        self.path, self.before = Path(path), datetime.timedelta(minutes=minutes_before)
        self.days = {}        # "2026-12-25": [8, 21]
        self.since = None     # the first day, from when a day without use says something too
        try:
            saved = json.loads(self.path.read_text())
            self.days = {str(datetime.date.fromisoformat(d)): sorted({int(h) for h in hours}) for d, hours in saved["days"].items()}
            self.since = datetime.date.fromisoformat(saved["since"])
        except FileNotFoundError:
            pass
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
            log.warning("Starting over with her usual hours, %s can't be read: %s", self.path, e)
            self.days, self.since = {}, None

    def record(self, now):
        """She was used now."""
        hours = self.days.setdefault(str(now.date()), [])
        if now.hour in hours:
            return
        hours.append(now.hour)
        self.since = min(self.since or now.date(), now.date())
        oldest = str(now.date() - WEEKS * 7 * DAY)
        self.days = {d: h for d, h in self.days.items() if d >= oldest}
        temp = self.path.with_name(self.path.name + ".new")
        try:
            temp.write_text(json.dumps({"since": str(self.since), "days": self.days}))
            os.replace(temp, self.path)
        except OSError as e:
            log.warning("Her usual hours can't be saved, a restart forgets them: %s", e)

    def usual(self, day, hour):
        """Whether she is usually used on this date at this hour, going by the days before it."""
        def used(dates):
            dates = [d for d in dates if d >= self.since]
            return sum(hour in self.days.get(str(d), []) for d in dates), len(dates)

        if not self.since or (day - self.since).days < FIRST_DAYS:
            return False
        times, weeks = used(day - 7 * n * DAY for n in range(1, WEEKS + 1))
        if times >= 2 and times * 2 >= weeks:
            return True
        times, days = used(day - n * DAY for n in range(1, RECENT_DAYS + 1))
        return times * 2 >= days

    def due(self, now):
        """Whether a usual hour is going on or about to start."""
        soon = now + self.before
        return self.usual(now.date(), now.hour) or self.usual(soon.date(), soon.hour)

    def summary(self, now):
        coming = {}
        for n in range(7):
            day = now.date() + n * DAY
            coming[f"{day:%A}"] = [f"{hour:02}:00" for hour in range(24) if self.usual(day, hour)]
        return {"learning_since": self.since and str(self.since), "usual_hours": coming}
