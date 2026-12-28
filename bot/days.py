"""Languages, and days and times as people write them, in Portuguese and English. Standard library only."""

import datetime
import re
import unicodedata

DAYS = ["segunda", "terca", "quarta", "quinta", "sexta", "sabado", "domingo"]  # Monday first, as date.weekday()
LABELS = ["Segunda-feira", "Terça-feira", "Quarta-feira", "Quinta-feira", "Sexta-feira", "Sábado", "Domingo"]
_ENGLISH = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
_SHORT = {"seg": 0, "ter": 1, "qua": 2, "qui": 3, "sex": 4, "sab": 5, "dom": 6,
          "mon": 0, "tue": 1, "tues": 1, "wed": 2, "thu": 3, "thur": 3, "thurs": 3, "fri": 4, "sat": 5, "sun": 6}
_NAMES = {**{d: i for i, d in enumerate(DAYS)}, **{d: i for i, d in enumerate(_ENGLISH)}, **_SHORT}
_WEEKDAY = re.compile(r"\b(" + "|".join(sorted(_NAMES, key=len, reverse=True)) + r")(?:-feira| feira)?\b")

_TIMES = [
    # 21h30, 21h, 9 horas, 21:30
    re.compile(r"\b(?P<h>\d{1,2})\s*(?:h|hrs?|horas?)(?:\s*e?\s*(?P<m>\d{2}|meia))?\b(?P<half>\s*e\s*meia)?"),
    re.compile(r"\b(?P<h>\d{1,2}):(?P<m>\d{2})\s*(?P<ap>am|pm|a\.m\.|p\.m\.)?"),
    re.compile(r"\b(?P<h>\d{1,2})\s*(?P<ap>am|pm|a\.m\.|p\.m\.)"),
    re.compile(r"\b(?:as|at)\s+(?P<h>\d{1,2})\b(?!\s*(?:/|minut|pesso|people))"),
]
_WORDS = {"meio-dia": 12, "meio dia": 12, "noon": 12, "midday": 12, "meia-noite": 0, "meia noite": 0, "midnight": 0}
_MORNING = re.compile(r"\b(da manha|de manha|da madrugada|in the morning)\b")
_EVENING = re.compile(r"\b(da noite|a noite|da tarde|de tarde|in the (evening|afternoon)|at night|tonight|hoje a noite)\b")


def plain(text):
    """Lower case without accents."""
    return "".join(c for c in unicodedata.normalize("NFKD", text.lower()) if not unicodedata.combining(c))


_PORTUGUESE = set("""a ao as com como conta cria da de do e ela ele em essa esse esta estou eu faz foi hoje horas isso ja mais marca me mas
    meu minha muito na nao no nos o oi ola onde os ou para pode por pra qual quando que quem sao se sem seu sim so sua ta tem to toca
    tudo um uma vai vamos vc voce voces amanha beleza bom boa bem dia noite tarde obrigado obrigada valeu cala boca kkk kkkk""".split())
_ENGLISH_WORDS = set("""a about am an and are as at be can could did do does for from good have he hello hey hi how i in is it me my no not
    of off ok on or play please set she so stop tell that the this to turn was we what when where who why will with you your""".split())


def is_portuguese(text):
    """Whether a message is written in Portuguese, going by its small words. When in doubt it isn't."""
    words = re.findall(r"[a-z]+", plain(text))
    return sum(w in _PORTUGUESE for w in words) > sum(w in _ENGLISH_WORDS for w in words)


def weekday(text):
    """0 to 6 for the first weekday named, or None."""
    match = _WEEKDAY.search(plain(text))
    return _NAMES[match[1]] if match else None


def find_day(text, today):
    """The date someone means, or None."""
    text = plain(text)
    if re.search(r"\b(depois de amanha|day after tomorrow)\b", text):
        return today + datetime.timedelta(days=2)
    if re.search(r"\b(amanha|tomorrow)\b", text):
        return today + datetime.timedelta(days=1)
    if re.search(r"\b(hoje|today|tonight)\b", text):
        return today
    match = re.search(r"\b(\d{4})-(\d{2})-(\d{2})\b", text)
    parts = (int(match[1]), int(match[2]), int(match[3])) if match else None
    if not parts and (match := re.search(r"\b(\d{1,2})/(\d{1,2})(?:/(\d{4}|\d{2}))?\b", text)):  # day first
        year = int(match[3]) if match[3] else today.year
        parts = (year + 2000 if year < 100 else year, int(match[2]), int(match[1]))
    if parts:
        try:
            day = datetime.date(*parts)
            if match.re.groups == 3 and not match[3] and day < today:
                day = day.replace(year=day.year + 1)  # 05/01 said in December
            return day
        except ValueError:
            return None
    # "sex" and "dom" are words too, so short names only count as the whole answer.
    match = _WEEKDAY.search(text)
    while match and match[1] in _SHORT and text.strip() != match[0]:
        match = _WEEKDAY.search(text, match.end())
    if match:
        return today + datetime.timedelta(days=(_NAMES[match[1]] - today.weekday()) % 7)
    return None


def find_time(text, bare_is_evening=True):
    """The time of day someone means, or None. A bare 9 is nine in the evening: these are game nights."""
    text = plain(text)
    for word, hour in _WORDS.items():
        if re.search(rf"\b{word}\b", text):
            return datetime.time(hour)
    for pattern in _TIMES:
        match = pattern.search(text)
        if not match:
            continue
        found = match.groupdict()
        hour = int(found["h"])
        minute = 30 if found.get("m") == "meia" or found.get("half") else int(found.get("m") or 0)
        half_day = (found.get("ap") or "").replace(".", "")
        if half_day == "pm" or not half_day and _EVENING.search(text):
            hour += 12 if hour < 12 else 0
        elif half_day == "am" or _MORNING.search(text):
            hour = 0 if hour == 12 and half_day else hour
        elif 0 < hour < 12 and bare_is_evening and not match[0].startswith("0"):
            hour += 12
        if hour == 24:
            hour = 0
        return datetime.time(hour, minute) if hour < 24 and minute < 60 else None
    return None


def parse_hour(value, bare_is_evening=True):
    """A time given on its own, such as 21, "21h30" or "9pm"."""
    text = str(value).strip()
    return find_time(f"as {text}" if text.isdigit() else text, bare_is_evening)
