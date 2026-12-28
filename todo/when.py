"""Days and times as people say them, in English and Portuguese: "tomorrow at 9", "in 20 minutes", "every Monday at 8". Standard library only.

She passes on the user's own words and this reads them, because a small model gets dates wrong when it works them out itself.
What can't be read for certain is refused, so that nothing is ever set for a time that nobody said.
"""

import calendar
import datetime
import re
import unicodedata

DAY = datetime.timedelta(days=1)
DAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
MONTHS = ["january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november", "december"]
_WEEKDAYS = {**{d: i for i, d in enumerate(DAYS)},
             "mon": 0, "tue": 1, "tues": 1, "wed": 2, "thu": 3, "thur": 3, "thurs": 3, "fri": 4, "sat": 5, "sun": 6,
             "segunda": 0, "terca": 1, "quarta": 2, "quinta": 3, "sexta": 4, "sabado": 5, "domingo": 6}
_MONTHS = {**{m: i for i, m in enumerate(MONTHS, 1)}, **{m[:3]: i for i, m in enumerate(MONTHS, 1)}, "sept": 9,
           "janeiro": 1, "fevereiro": 2, "marco": 3, "abril": 4, "maio": 5, "junho": 6, "julho": 7, "agosto": 8, "setembro": 9,
           "outubro": 10, "novembro": 11, "dezembro": 12}
_NUMBERS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10, "eleven": 11,
            "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15, "sixteen": 16, "seventeen": 17, "eighteen": 18, "nineteen": 19,
            "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "ninety": 90,
            "um": 1, "uma": 1, "dois": 2, "duas": 2, "tres": 3, "quatro": 4, "cinco": 5, "seis": 6, "sete": 7, "oito": 8, "nove": 9,
            "dez": 10, "onze": 11, "doze": 12, "quinze": 15, "vinte": 20, "trinta": 30, "quarenta": 40, "cinquenta": 50}
_ORDINALS = {"first": 1, "second": 2, "third": 3, "fourth": 4, "fifth": 5, "sixth": 6, "seventh": 7, "eighth": 8, "ninth": 9, "tenth": 10,
             "eleventh": 11, "twelfth": 12, "thirteenth": 13, "fourteenth": 14, "fifteenth": 15, "sixteenth": 16, "seventeenth": 17,
             "eighteenth": 18, "nineteenth": 19, "twentieth": 20, "thirtieth": 30, "primeiro": 1}
_UNITS = {"second": "seconds", "sec": "seconds", "segundo": "seconds", "minute": "minutes", "min": "minutes", "minuto": "minutes",
          "hour": "hours", "hr": "hours", "hora": "hours", "h": "hours", "day": "days", "dia": "days", "week": "weeks", "semana": "weeks",
          "month": "months", "mes": "months", "year": "years", "ano": "years"}


def _any(words):
    return "(?:" + "|".join(sorted(words, key=len, reverse=True)) + ")"


_WD, _MO, _TENS = _any(_WEEKDAYS), _any(_MONTHS), "twenty|thirty|forty|fifty|vinte|trinta|quarenta|cinquenta"
_UNIT = r"(?P<unit>meses|" + "|".join(sorted(_UNITS, key=len, reverse=True)) + r")s?\b"
# Parts of the day: (first hour that fits, last one, the hour meant when none is given)
_PARTS = {"morning": (0, 11, 9), "afternoon": (12, 18, 15), "evening": (17, 23, 19), "night": (18, 24, 20)}
_PART = re.compile(r"\b(?:(?:in the|this|at|de|da|a|hoje a) )?(?:(?P<morning>morning|manha|madrugada)|(?P<afternoon>afternoon|tarde)|"
                   r"(?P<evening>evening)|(?P<night>nights?|noite)|(?P<tonight>tonight))\b")
_CLOCKS = [
    re.compile(r"\b(?P<h>\d{1,2}) ?[:.h] ?(?P<m>\d{2})(?::\d{2})? ?(?P<ap>am|pm)?\b"),
    re.compile(r"\b(?P<h>\d{1,2}) ?(?P<ap>am|pm)\b"),
    re.compile(r"\b(?P<h>\d{1,2})(?P<m>\d{2}) ?(?P<ap>am|pm)\b"),
    re.compile(r"\b(?P<h>\d{1,2}) (?P<m>[0-5]\d) ?(?P<ap>am|pm)?\b"),          # "5 30", as speech recognition writes it
    re.compile(r"\b(?P<h>\d{1,2}) ?(?P<clock>h|horas?|o ?clock)(?: e (?P<half>meia))?\b"),
    re.compile(r"\bat (?P<h>[01]\d|2[0-3])(?P<m>[0-5]\d)\b"),                 # "at 1700"
    re.compile(r"^(?:at |around |about |by |as )?(?P<h>\d{1,2})$"),             # nothing else is left
    re.compile(r"\b(?:at|around|about|by|as|from|das?) (?P<h>\d{1,2})\b(?! ?[/%])"),
    re.compile(r"^(?P<h>\d{1,2})\b"),
]
_NOISE = set("""at on the by around about of in for to from this coming next day date starting start starts from until till and o clock sharp exactly
    please again later me os as a o no na em de do da dos das dia para pra ate e um uma feira que vem proximo proxima s th""".split())


class Unclear(ValueError):
    """Words that can't be read as a time. The text says what to ask."""


def plain(text):
    """Lower case, without accents and most punctuation."""
    text = "".join(c for c in unicodedata.normalize("NFKD", str(text).lower()) if not unicodedata.combining(c))
    text = re.sub(r"(\d{4}-\d{2}-\d{2})[t ](\d{2}:\d{2})(?::\d{2})?(?:\.\d+)?(?:z|[+-]\d{2}:?\d{2})?", r"\1 \2", text)   # as a program writes it
    text = re.sub(r"(?<=\d)([ap])\b\.? ?m\b\.?|\b([ap])\.? ?m\b\.?", lambda m: f"{m[1] or m[2]}m", text)
    text = re.sub(r"\b(?:all|the whole|whole|o)? ?(?:day long|(?<=all )day|(?<=whole )day|dia (?:todo|inteiro))\b", " ", text)
    text = re.sub(r"\ba (?=(?:second|minute|hour|day|week|month|year)\b)|\ban (?=hour\b)", "1 ", text)
    text = re.sub(r"\bevery (first|1st) of the month\b", "every month on the 1", text)
    text = re.sub(r"[’']s?\b|(?<!\d)\.|\.(?!\d)|[,;!?()\"]", " ", text)
    text = re.sub(r"(\d)(st|nd|rd|th)\b", r"\1", text)
    text = re.sub(r"(?<=[a-z])-(?=[a-z])", " ", text)
    text = re.sub(rf"\b({_TENS})(?: e)? ({_any(_NUMBERS)}|{_any(_ORDINALS)})\b",
                  lambda m: str(_NUMBERS[m[1]] + n) if (n := _NUMBERS.get(m[2]) or _ORDINALS[m[2]]) < 10 else m[0], text)
    text = re.sub(rf"\b{_any(_NUMBERS)}\b", lambda m: str(_NUMBERS[m[0]]), text)
    # "Second" is a unit as well, so it only counts beside a month or after "the".
    text = re.sub(rf"\b{_any(_ORDINALS)}\b(?= of\b| {_MO}\b)|(?<=\bthe ){_any(_ORDINALS)}\b|(?<=\bon ){_any(_ORDINALS)}\b",
                  lambda m: str(_ORDINALS[m[0]]), text)
    text = re.sub(rf"\b({_MO}) ({_any(_ORDINALS)})\b", lambda m: f"{m[1]} {_ORDINALS[m[2]]}", text)
    text = re.sub(r"\b1 quarter\b", "quarter", re.sub(r"\b(?:a )(?=quarter\b)", "", text))
    return " ".join(text.split())


class _Words:
    """The text, of which each thing that was understood is taken out."""

    def __init__(self, text):
        self.text = text

    def take(self, pattern):
        match = re.search(pattern, self.text)
        if match:
            self.text = " ".join((self.text[:match.start()] + " " + self.text[match.end():]).split())
        return match


def _month_on(day, months):
    """The same day some months later, or the last one of a shorter month."""
    year, month = divmod(day.year * 12 + day.month - 1 + months, 12)
    return day.replace(year=year, month=month + 1, day=min(day.day, calendar.monthrange(year, month + 1)[1]))


def _date(year, month, day):
    try:
        return datetime.date(year, month, day)
    except ValueError:
        raise Unclear("There is no such date.") from None


def _amount(words, before, after=""):
    """(amount, unit) for "half an hour", "1 hour and a half", "2 hours and 15 minutes" and the like, or None."""
    if words.take(rf"{before}(?:half(?: an| a)?(?: 1)? hour|meia hora)\b{after}"):
        return [(30, "minutes")]
    match = words.take(rf"{before}(?P<n>\d+(?:\.\d+)?) {_UNIT}(?P<half> and (?:a |1 )?half| e meia)?"
                       rf"(?: (?:and |e )?(?P<n2>\d+) (?:minutes?|minutos?|mins?))?\b{after}")
    if not match:
        return None
    unit = "months" if match["unit"] == "meses" else _UNITS[match["unit"]]
    amount = float(match["n"]) + (0.5 if match["half"] else 0)
    if amount != int(amount) and unit not in ("minutes", "hours"):
        raise Unclear("Say it in whole days, weeks or months.")
    return [(amount, unit)] + ([(int(match["n2"]), "minutes")] if match["n2"] else [])


def _repeat(words):
    if words.take(r"\b(?:every|each) (?:\d+ )?(?:minutes?|hours?|seconds?)\b|\bhourly\b|\ba cada (?:\d+ )?(?:minutos?|horas?)\b"):
        raise Unclear("Only days, weeks, months and years can repeat, nothing within a day.")
    if words.take(r"\b(?:every|on) (?:weekday|work ?day)s?\b|\bweekdays\b|\btodo dia util\b"):
        return {"freq": "WEEKLY", "interval": 1, "days": [0, 1, 2, 3, 4]}
    if words.take(r"\b(?:every weekend|on weekends|weekends)\b|\btodo fim de semana\b"):
        return {"freq": "WEEKLY", "interval": 1, "days": [5, 6]}
    if match := words.take(rf"\b(?:every|each|todas? (?:as |os )?)(?P<other> ?other| ?second)? ?(?P<days>{_WD}s?(?: feira)?(?:(?: and| e|) {_WD}s?(?: feira)?)*)\b"):
        found = sorted({_WEEKDAYS[d] for d in re.findall(rf"\b({_WD})s?\b", match["days"])})
        return {"freq": "WEEKLY", "interval": 2 if match["other"] else 1, "days": found}
    if match := words.take(rf"\bon (?P<days>{_WD}s(?: and {_WD}s)*)\b"):   # "on Mondays"
        return {"freq": "WEEKLY", "interval": 1, "days": sorted({_WEEKDAYS[d] for d in re.findall(rf"\b({_WD})s\b", match["days"])})}
    if match := words.take(r"\bevery (?=morning|afternoon|evening|night)|\btoda (?=manha|tarde|noite)"):
        return {"freq": "DAILY", "interval": 1}
    frequency = {"day": "DAILY", "dia": "DAILY", "week": "WEEKLY", "semana": "WEEKLY", "month": "MONTHLY", "mes": "MONTHLY", "meses": "MONTHLY",
                 "year": "YEARLY", "ano": "YEARLY"}
    if match := words.take(r"\b(?:every|each|todos?|todas?|a cada) (?:os |as )?(?:(?P<n>\d+) |(?P<other>other |second ))?(?P<unit>day|dia|week|semana|month|meses|mes|year|ano)s?\b"):
        return {"freq": frequency[match["unit"]], "interval": 2 if match["other"] else max(int(match["n"] or 1), 1)}
    if match := words.take(r"\b(?P<unit>daily|weekly|monthly|yearly|annually|diariamente|semanalmente|mensalmente|anualmente)\b"):
        return {"freq": {"d": "DAILY", "w": "WEEKLY", "s": "WEEKLY", "m": "MONTHLY", "y": "YEARLY", "a": "YEARLY"}[match["unit"][0]], "interval": 1}
    return None


def _day(words, today):
    """The date in the text, or None."""
    if match := words.take(r"\b(\d{4})-(\d{1,2})-(\d{1,2})t?(?!\d\d\d)"):
        return _date(int(match[1]), int(match[2]), int(match[3]))
    if words.take(r"\b(?:the )?day after tomorrow\b|\bdepois de amanha\b"):
        return today + 2 * DAY
    if words.take(r"\b(?:tomorrow|amanha)\b"):
        return today + DAY
    if words.take(r"\b(?:today|hoje)\b"):
        return today
    if words.take(r"\b(?:yesterday|ontem)\b"):
        return today - DAY
    match = (words.take(rf"\b(?P<d>\d{{1,2}})(?: of| de)? (?P<m>{_MO})\b(?:,? (?:de |of )?(?P<y>\d{{4}})\b)?")
             or words.take(rf"\b(?P<m>{_MO}) (?:the )?(?P<d>\d{{1,2}})\b(?![:.]\d| ?[ap]m)(?:,? (?P<y>\d{{4}})\b)?"))
    if match:
        words.take(rf"\b(?:on )?{_WD}(?: feira)?\b")   # "Friday, January 1"
        month, day = _MONTHS[match["m"]], int(match["d"])
        if match["y"]:
            return _date(int(match["y"]), month, day)
        year = today.year
        while month == 2 and day == 29 and not calendar.isleap(year):
            year += 1
        found = _date(year, month, day)
        return found if found >= today else _date(year + 1 if (month, day) != (2, 29) else year + 4, month, day)
    if match := words.take(r"\b(\d{1,2})/(\d{1,2})(?:/(\d{4}|\d{2}))?\b"):
        first, second = int(match[1]), int(match[2])
        if first <= 12 and second <= 12 and first != second:
            raise Unclear(f"{match[0]} can be read in two ways. Ask for the name of the month.")
        day, month = max(first, second), min(first, second)
        year = int(match[3]) if match[3] else today.year
        found = _date(year + 2000 if year < 100 else year, month, day)
        return found if match[3] or found >= today else _date(year + 1, month, day)
    monday = today - today.weekday() * DAY
    if match := words.take(rf"\b(?:next|proxim[ao]) (?P<d>{_WD})(?: feira)?\b|\b(?P<e>{_WD})(?: feira)? que vem\b"):
        return monday + 7 * DAY + _WEEKDAYS[match["d"] or match["e"]] * DAY
    if match := words.take(rf"\b(?P<d>{_WD})(?: feira)? next week\b|\bnext week(?: on)? (?P<e>{_WD})\b"):
        return monday + 7 * DAY + _WEEKDAYS[match["d"] or match["e"]] * DAY
    if words.take(rf"\b(?:this |on )?{_WD}(?= the \d{{1,2}}\b)"):   # "Wednesday the 30th"
        return _day(words, today)
    if match := words.take(rf"\b(?:this |on )?({_WD})(?: feira)?\b"):
        return today + (_WEEKDAYS[match[1]] - today.weekday()) % 7 * DAY
    if words.take(r"\b(?:the |this )?weekend\b|\b(?:n?o )?fim de semana\b"):
        return today if today.weekday() == 5 else today + (5 - today.weekday()) % 7 * DAY
    if words.take(r"\bnext week\b|\bsemana que vem\b"):
        return today + 7 * DAY
    if words.take(r"\bnext month\b|\bmes que vem\b"):
        return _month_on(today, 1)
    if words.take(r"\bnext year\b|\bano que vem\b"):
        return _month_on(today, 12)
    if match := words.take(r"\b(?:on )?the (\d{1,2})\b(?! ?[:/h]| ?[ap]m)|\b(?:n?o )?dia (\d{1,2})\b"):   # "the 5th"
        day = int(match[1] or match[2])
        if not 1 <= day <= 31:
            raise Unclear("There is no such date.")
        month = today.replace(day=1)
        while calendar.monthrange(month.year, month.month)[1] < day or month.replace(day=day) < today:
            month = _month_on(month, 1)
        return month.replace(day=day)
    return None


def _clock(words):
    """(hour, minute, whether it is certain, the part of the day) or Nones."""
    part = None
    if match := words.take(_PART):
        part = match.lastgroup
        if part == "tonight":
            part = "night"
    if words.take(r"\b(?:at )?(?:noon|midday|meio dia)\b"):
        return 12, 0, True, None
    if words.take(r"\b(?:at )?(?:midnight|meia noite)\b"):
        return 0, 0, True, "midnight"
    shift = 0
    if match := words.take(r"\b(?:(?P<half>half)|(?P<q>quarter|\d{1,2}(?: minutes?)?(?= (?:past|after))|\d{1,2} minutes?)) (?P<way>past|after|to|before) (?=\d{1,2}\b)"):
        minutes = 30 if match["half"] else 15 if "quarter" in match["q"] else int(match["q"].split()[0])
        shift = minutes if match["way"] in ("past", "after") else -minutes
    for pattern in _CLOCKS:
        match = words.take(pattern)
        if not match:
            continue
        found = match.groupdict()
        hour, minute = int(found["h"]), 30 if found.get("half") else int(found.get("m") or 0)
        if hour > 24 or minute > 59 or found.get("ap") and not 1 <= hour <= 12:
            raise Unclear("There is no such time.")
        if part is None and (later := words.take(_PART)):
            part = "night" if later.lastgroup == "tonight" else later.lastgroup
        certain = hour == 0 or hour > 12 or match["h"].startswith("0")
        if found.get("ap"):
            hour, certain = hour % 12 + (12 if found["ap"] == "pm" else 0), True
        elif not certain and part:
            first, last, _ = _PARTS[part]
            hour = next((h for h in (hour % 12, hour % 12 + 12, hour % 12 + 24) if first <= h <= last), hour)
            certain = True
        total = hour * 60 + minute + shift
        return total // 60 % 24, total % 60, certain, "midnight" if hour == 24 else None
    return None, 0, False, part


class When:
    """A time that was understood: `start`, with `all_day` if no time of day was said, `repeat`, and `end` if they said one."""

    def __init__(self, start, all_day=False, repeat=None, end=None, dated=True):
        self.start, self.all_day, self.repeat, self.end, self.dated = start, all_day, repeat, end, dated


def _check_nothing_left(words, said):
    left = [w for w in re.findall(r"[a-z0-9]+", words.text) if w not in _NOISE]
    if left:
        raise Unclear(f'The time "{said}" can\'t be read, because of "{" ".join(left)}". Ask for the day and the time.')


def _pick(now, day, hour, minute, certain, part, late):
    """The moment meant by a time of day, where 5 can be in the morning or in the afternoon."""
    zone, today = now.tzinfo, now.date()

    def at(date, h):
        return datetime.datetime.combine(date, datetime.time(h, minute), zone)

    def usual(date):   # nobody plans things for 5 in the morning without saying so
        if certain or hour == 12:
            return at(date, hour)
        return at(date, hour + 12 if hour < (12 if late else 7) else hour)

    if part == "midnight" and hour == 0:
        # "Tonight at midnight" and "midnight" are the end of the day.
        return at((day or today) + DAY, 0)
    if day and day != today:
        return usual(day)
    hours = [hour] if certain else sorted({hour % 12, hour % 12 + 12})
    if late and not certain:
        hours = [hour % 12 + 12]
    coming = next((at(today, h) for h in hours if at(today, h) > now), None)
    if coming:
        return coming
    if day:
        raise Unclear("That time is already over today. Ask which day they mean.")
    return usual(today + DAY)


_RANGES = [
    r" (?:until|till|through) ",
    r"(?<=\d) ate(?: as| o)? (?=\d)",
    r"(?<=\d) (?:ate|to) (?=\d)", r"(?<=\dh) (?:ate|to|as) (?=\d)", r"(?<=[ap]m) to ", r"(?<=\d) ?[-–] ?(?=\d)", r"(?<=[ap]m) ?[-–] ?(?=\d)",
]


def _split(text):
    """What comes before and after "until", or the "to" of "from 3 to 5"."""
    if match := re.match(r"(.*\bfrom .+) (?:to|ate) (.+)$", text) or re.match(r"(.*\bdas \S+) as (\d.*)$", text):
        return match[1], match[2]
    for pattern in _RANGES:
        for match in re.finditer(pattern, text):
            around = text[max(match.start() - 7, 0):match.end() + 5]
            if re.search(r"\d{4}-\d|-\d{1,2}-", around) and "-" in match[0] and " " not in match[0]:   # a date such as 2026-12-27
                continue
            return text[:match.start()].strip(), text[match.end():].strip()
    return text, None


def read(said, now, base=None, late=False):
    """When `said` is, as a When. `now` has the user's time zone. Raises Unclear.

    `base` is a day that is known already, for "at 5" about an event of that day. `late`: a bare 8 is in the evening, as for a dinner.
    """
    words = _Words(plain(said))
    if not words.text:
        raise Unclear("No time was given.")
    zone = now.tzinfo
    words.text, end_text = _split(words.text)
    length = _amount(words, r"\b(?:for|por|during|durante) ")
    repeat = _repeat(words)
    today = now.date()

    if not repeat and (ahead := _amount(words, r"\b(?:in|within|daqui a|em|after|dentro de) ") or _amount(words, r"\b", r"(?: from now| later)")
                       or _amount(words, r"^", r"$")):
        day, delta = None, datetime.timedelta()
        for amount, unit in ahead:
            if unit in ("days", "weeks"):
                day = today + int(amount) * (7 if unit == "weeks" else 1) * DAY
            elif unit in ("months", "years"):
                day = _month_on(today, int(amount) * (12 if unit == "years" else 1))
            else:
                delta += datetime.timedelta(**{unit: amount})
        if not day:
            _check_nothing_left(words, said)
            start = (now.astimezone(datetime.timezone.utc) + delta).astimezone(zone)
            return _with_end(When(start, False), length, end_text, now, late)
    else:
        day = _day(words, today)
    dated = day is not None
    day = day or base
    hour, minute, certain, part = _clock(words)
    if end_text and hour is not None:
        ending = _Words(end_text)
        if not dated and (day_of_end := _day(ending, today)) and ending.text:   # "from 3 to 4 PM tomorrow"
            day, dated, end_text = day_of_end, True, ending.text
        last = _clock(_Words(end_text))
        if last[0] is not None and last[2] and not certain and hour % 12 + 12 < last[0]:   # "9 to 11 PM"
            hour, certain = hour % 12 + 12, True
    if not dated and hour is None and not repeat and not part:
        _check_nothing_left(words, said)
        raise Unclear(f'There is no day or time in "{said}". Ask for it.')
    if day is None and hour is not None and not repeat and (later := _day(words, today)):
        day, dated = later, True
    _check_nothing_left(words, said)

    if hour is None and part in _PARTS:
        first, last, usual = _PARTS[part]
        hour, certain = usual, True
        if (day or today) == today and now.hour >= usual:
            if now.hour >= last or not dated and part == "morning" and day is None:
                if dated:
                    raise Unclear("That is already over today. Ask for the time.")
                day = today + DAY
            else:   # "tonight", said at 21:30
                start = (now + datetime.timedelta(hours=1)).replace(minute=0, second=0, microsecond=0)
                return _with_end(When(start, False, repeat, dated=True), length, end_text, now, late)
        part = None

    if repeat:
        first = day or today
        if hour is None:
            start = datetime.datetime.combine(first, datetime.time(), zone)
            found = When(start, True, repeat, dated=dated)
        else:
            if not certain and hour < 7 and hour or late and not certain and hour < 12:
                hour += 12
            start = datetime.datetime.combine(first, datetime.time(hour, minute), zone)
            found = When(start, False, repeat, dated=dated)
        limit = now - DAY if found.all_day else now
        while not _fits(found.start, repeat) or found.start <= limit:
            found.start += DAY if repeat.get("days") or not dated else datetime.timedelta()
            if not repeat.get("days") and dated:
                found.start = following(found.start, repeat)
        return _with_end(found, length, end_text, now, late)
    if hour is None:
        return _with_end(When(datetime.datetime.combine(day, datetime.time(), zone), True), length, end_text, now, late)
    return _with_end(When(_pick(now, day, hour, minute, certain, part, late), False, dated=dated or part == "midnight"), length, end_text, now, late)


def _with_end(found, length, end_text, now, late):
    if length:
        found.end = found.start
        for amount, unit in length:
            if unit in ("months", "years"):
                raise Unclear("That is too long.")
            found.end += datetime.timedelta(**{unit: amount})
    elif end_text:
        found.end = read_end(end_text, found, now, late)
    return found


def read_end(said, begin, now, late=False):
    """The end of something that begins at begin.start: a time, a day or a length such as "2 hours"."""
    words = _Words(plain(said))
    if length := _amount(words, r"^(?:for |por )?", r"$"):
        return _with_end(When(begin.start, begin.all_day), length, None, now, late).end
    if re.fullmatch(r"(?:the )?\d{1,2}", words.text) and begin.all_day:   # "December 27 to 30"
        day = int(words.text.split()[-1])
        end = _day(_Words(f"the {day}"), begin.start.date())
        return datetime.datetime.combine(end + DAY, datetime.time(), now.tzinfo)
    found = read(said, begin.start, late=late) if not begin.all_day else read(said, begin.start - datetime.timedelta(seconds=1))
    if found.all_day:
        if not begin.all_day:
            raise Unclear("Ask at what time it ends.")
        end = found.start + DAY   # the last day counts
    else:
        if begin.all_day:
            raise Unclear("Ask at what time it starts.")
        end = found.start
    if end <= begin.start:
        raise Unclear("It would end before it starts. Ask for the times.")
    return end


def shift(said):
    """"An hour later" or "30 minutes earlier" as a timedelta, counted from the thing that is moved, or None."""
    words = _Words(plain(said))
    words.take(r"\b(?:push|move)\b"), words.take(r"\bby\b")
    way = words.take(r"\b(later|back|earlier|sooner|before|after|mais tarde|mais cedo|depois|antes)\b")
    if not way:
        return None
    length = _amount(words, r"^", r"$")
    if not length or any(unit in ("months", "years") for _, unit in length):
        return None
    total = sum((datetime.timedelta(**{unit: amount}) for amount, unit in length), datetime.timedelta())
    return -total if way[1] in ("earlier", "sooner", "before", "mais cedo", "antes") else total


def _fits(start, repeat):
    return not repeat.get("days") or start.weekday() in repeat["days"]


def following(start, repeat, first=None):
    """The next time after `start`. `first` is the first one ever, so that the 31st stays the 31st after a February."""
    freq, interval = repeat["freq"], repeat.get("interval", 1)
    if freq == "DAILY":
        return start + interval * DAY
    if freq == "WEEKLY":
        days = repeat.get("days") or [start.weekday()]
        later = [d for d in days if d > start.weekday()]
        if later:
            return start + (min(later) - start.weekday()) * DAY
        return start + (7 * interval - start.weekday() + min(days)) * DAY
    first = first or start
    months = interval * (12 if freq == "YEARLY" else 1)
    passed = (start.year - first.year) * 12 + start.month - first.month
    return _month_on(first, passed + months)


def rrule(repeat):
    """The same in the words of calendars (RFC 5545)."""
    rule = f"RRULE:FREQ={repeat['freq']}"
    if repeat.get("interval", 1) > 1:
        rule += f";INTERVAL={repeat['interval']}"
    if repeat.get("days"):
        rule += ";BYDAY=" + ",".join(["MO", "TU", "WE", "TH", "FR", "SA", "SU"][d] for d in repeat["days"])
    return rule


def span(said, now):
    """(start, end) of a period to read: "today", "this week", "Friday", "January". Without words, the next seven days."""
    midnight = datetime.datetime.combine(now.date(), datetime.time(), now.tzinfo)

    def from_to(first, last):
        return tuple(datetime.datetime.combine(d, datetime.time(), now.tzinfo) for d in (first, last))

    text, today = plain(said or ""), now.date()
    monday = today - today.weekday() * DAY
    text = re.sub(r"^(?:for|on|in|the|during|no|na|em) ", "", text)
    if not text or re.fullmatch(r"(?:soon|upcoming|coming up|next|all|everything|anything|proximos dias)", text):
        return midnight, midnight + 7 * DAY
    if re.fullmatch(r"(?:this |the |rest of the |esta |essa )?(?:week|semana)", text):
        return from_to(today, monday + 7 * DAY)
    if re.fullmatch(r"next week|semana que vem|proxima semana", text):
        return from_to(monday + 7 * DAY, monday + 14 * DAY)
    if re.fullmatch(r"(?:this |the |n?o )?(?:weekend|fim de semana)", text):
        return from_to(max(today, monday + 5 * DAY), monday + 7 * DAY)
    if re.fullmatch(r"next weekend", text):
        return from_to(monday + 12 * DAY, monday + 14 * DAY)
    if re.fullmatch(r"(?:this |the |este )?(?:month|mes)", text):
        return from_to(today, _month_on(today.replace(day=1), 1))
    if re.fullmatch(r"next month|mes que vem|proximo mes", text):
        return from_to(_month_on(today.replace(day=1), 1), _month_on(today.replace(day=1), 2))
    if re.fullmatch(r"(?:this )?(?:year|ano)", text):
        return from_to(today, today.replace(year=today.year + 1, month=1, day=1))
    if match := re.fullmatch(rf"({_MO})(?: (\d{{4}}))?", text):
        month = _MONTHS[match[1]]
        first = datetime.date(int(match[2]) if match[2] else today.year + (month < today.month), month, 1)
        return from_to(max(first, today) if not match[2] else first, _month_on(first, 1))
    if match := re.fullmatch(r"(?:the )?(?:next|coming|proxim[oa]s) (\d+) (day|week|month|dia|semana|mes)(?:e?s)?", text):
        days = int(match[1]) * {"d": 1, "w": 7, "s": 7, "m": 30}[match[2][0]]
        return midnight, midnight + min(days, 370) * DAY
    if re.search(r"\bnow\b|\bnext (?:event|appointment|meeting)\b", text):
        return midnight, midnight + 30 * DAY
    # One day, or from one to another. The time of day doesn't matter: she sees all of the day.
    found = read(re.sub(_PART, lambda m: " today " if m.lastgroup == "tonight" or m[0].startswith("this") else " ", text).strip() or "today", now)
    first = found.start.replace(hour=0, minute=0, second=0, microsecond=0)
    last = found.end or first + DAY
    return first, last if last.time() == datetime.time() and last > first else last.replace(hour=0, minute=0) + DAY


def clock(moment):
    """5 PM, 5:30 PM."""
    return f"{moment:%I:%M %p}".lstrip("0").replace(":00 ", " ")


def day_name(moment, now):
    """today, tomorrow, or Monday, December 28, with the year if it's another one."""
    offset = (moment.date() - now.date()).days
    if offset in (-1, 0, 1):
        return ("yesterday", "today", "tomorrow")[offset + 1]
    far = "" if moment.year == now.year or 0 < offset < 60 else f" {moment.year}"
    return f"{DAYS[moment.weekday()].capitalize()}, {MONTHS[moment.month - 1].capitalize()} {moment.day}" + (f",{far}" if far else "")


def say(moment, now, all_day=False):
    return day_name(moment, now) + ("" if all_day else f" at {clock(moment)}")


def say_repeat(repeat, start):
    """every day, every 2 weeks on Monday, every year"""
    n = repeat.get("interval", 1)
    unit = {"DAILY": "day", "WEEKLY": "week", "MONTHLY": "month", "YEARLY": "year"}[repeat["freq"]]
    if repeat["freq"] == "WEEKLY":
        days = repeat.get("days") or [start.weekday()]
        if n == 1 and days == [0, 1, 2, 3, 4]:
            return "every weekday"
        names = " and ".join(DAYS[d].capitalize() for d in days)
        return f"every {names}" if n == 1 else f"every {n} weeks on {names}"
    return f"every {unit}" if n == 1 else f"every {n} {unit}s"
