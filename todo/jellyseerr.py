"""Finds a movie or show in Jellyseerr (or Seerr, its new name) and requests it. Standard library only."""

import datetime
import http.client
import json
import re
import unicodedata
import urllib.error
import urllib.parse
import urllib.request

# Jellyseerr's own numbers for how far a title is.
PENDING, PROCESSING, PARTLY, AVAILABLE, BLOCKED = 2, 3, 4, 5, 6
WAITING, APPROVED, FAILED = 1, 2, 4   # and those of a request that still counts
MOST_SEASONS = 5    # more than this only if they said so
MOST_OPTIONS = 4
KINDS = {"movie": "movie", "film": "movie", "show": "tv", "tv": "tv", "tv show": "tv", "series": "tv", "anime": "tv"}
SPOKEN = {"&": "and", "ii": "2", "iii": "3", "iv": "4", "vi": "6", "vii": "7", "viii": "8", "ix": "9",
          "one": "1", "two": "2", "three": "3", "four": "4", "five": "5", "six": "6", "seven": "7", "eight": "8", "nine": "9", "ten": "10",
          "first": "1", "second": "2", "third": "3", "fourth": "4", "fifth": "5", "sixth": "6"}
ASK = "Nothing was requested yet. The last words of your answer must be this question, with nothing after it: "


def plain(text):
    """Its words without accents, punctuation or a leading article: 'The Godfather Part II' is ['godfather', 'part', '2']."""
    text = unicodedata.normalize("NFKD", text.casefold()).replace("’", "").replace("'", "")
    found = re.findall(r"\w+|&", "".join(c for c in text if not unicodedata.combining(c)))
    found = [SPOKEN.get(w, w) for w in found]
    return found[1:] if len(found) > 1 and found[0] in ("the", "a", "an") else found


def either(options):
    return ", ".join(options[:-1]) + " or " + options[-1] if len(options) > 1 else options[0]


TENS = {w: n * 10 for n, w in enumerate("twenty thirty forty fifty sixty seventy eighty ninety".split(), 2)}
SMALL = {w: n for n, w in enumerate("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen "
                                    "seventeen eighteen nineteen".split())}


def spoken_year(text):
    """The year in 1984, "nineteen eighty-four", "twenty twenty-one" or "two thousand and six", or None. By voice she writes them out."""
    if match := re.search(r"\b(?:19|20)\d\d\b", text):
        return match[0]
    words = [w for w in re.findall(r"[a-z]+", text.casefold()) if w != "and"]
    for i, word in enumerate(words):
        if words[i:i + 2] == ["two", "thousand"]:
            century, rest = 2000, words[i + 2:]
        elif word in ("nineteen", "twenty") and i + 1 < len(words):
            century, rest = 1900 if word == "nineteen" else 2000, words[i + 1:]
        else:
            continue
        rest = rest[1:] if rest[:1] in (["oh"], ["o"]) else rest
        year = century + (TENS[rest[0]] + (SMALL.get(rest[1], 0) if len(rest) > 1 and SMALL.get(rest[1], 10) < 10 else 0)
                          if rest and rest[0] in TENS else SMALL.get(rest[0], 0) if rest else 0)
        return str(year)
    return None


def seasons_text(numbers):
    """[1, 2, 3] is 'seasons 1 to 3'."""
    if len(numbers) == 1:
        return f"season {numbers[0]}"
    if len(numbers) > 2 and numbers == list(range(numbers[0], numbers[-1] + 1)):
        return f"seasons {numbers[0]} to {numbers[-1]}"
    return f"seasons {', '.join(map(str, numbers[:-1]))} and {numbers[-1]}"


class Title:
    """One search result."""

    def __init__(self, found):
        self.id, self.kind = found["id"], found["mediaType"]
        shown, original = found.get("title") or found.get("name") or "", found.get("originalTitle") or found.get("originalName") or ""
        self.name = original if original and found.get("originalLanguage") == "en" else shown
        self.names = [plain(n) for n in (shown, original) if n]
        self.date = found.get("releaseDate") or found.get("firstAirDate") or ""
        self.year = self.date[:4]
        self.votes, self.popularity = found.get("voteCount") or 0, found.get("popularity") or 0
        self.status = (found.get("mediaInfo") or {}).get("status")

    def label(self, kind=False):
        return (f"the {'movie' if self.kind == 'movie' else 'show'} " if kind else "") + self.name + (f" ({self.year})" if self.year else "")


def well_known(titles):
    """Without the ones hardly anybody knows. There are dozens of short films called Dune."""
    votes, popularity = max(t.votes for t in titles), max(t.popularity for t in titles)
    return [t for t in titles if t.votes >= votes / 10 or t.popularity >= popularity / 4]


class Jellyseerr:
    """Every failure to reach it is an OSError."""

    def __init__(self, url, key, user=None):
        self.url, self.key, self.user = (url or "").rstrip("/"), key, user

    def call(self, path, body=None):
        """(status, answer). Refusals come back too, since they say why."""
        headers = {"X-Api-Key": self.key, "Content-Type": "application/json", **({"X-API-User": self.user} if self.user else {})}
        request = urllib.request.Request(f"{self.url}/api/v1{path}", None if body is None else json.dumps(body).encode(), headers)
        try:
            with urllib.request.urlopen(request, timeout=25) as response:
                return response.status, json.load(response)
        except urllib.error.HTTPError as e:
            with e:
                if e.code not in (403, 409):
                    raise OSError(f"Jellyseerr, {path.partition('?')[0]}: {e.code} {e.read(300).decode(errors='replace')}") from e
                try:
                    return e.code, json.load(e)
                except ValueError:
                    return e.code, {}
        except (ValueError, http.client.HTTPException) as e:
            raise OSError(f"Jellyseerr, {path.partition('?')[0]}: no proper answer: {e}") from e

    def results(self, title, more=""):
        # It refuses characters such as ' and ! unless they are encoded.
        status, answer = self.call("/search?query=" + urllib.parse.quote(title, safe="") + more)
        if status != 200:
            raise PermissionError("Jellyseerr refused the search. Is JELLYSEERR_KEY right?")
        return [Title(r) for r in answer.get("results") or [] if r.get("mediaType") in ("movie", "tv")]

    def search(self, title):
        # On Discord they also ask in Portuguese, where Dune is "Duna". Without this, an unknown film of that name would win.
        found = {(t.kind, t.id): t for t in self.results(title)}
        for t in self.results(title, "&language=pt-BR") if found else []:
            found.setdefault((t.kind, t.id), t).names += t.names
        return list(found.values())

    def find(self, title, kind, year):
        """(the title they mean, None) or (None, what to tell the model)."""
        found = self.search(title)
        if not found and not year and (match := re.fullmatch(r"(.+?)[\s,]*\(?((?:19|20)\d\d)\)?", title)):
            title, year = match.groups()   # "Dune 2021", but "Blade Runner 2049" was found as it is
            found = self.search(title)
        if not found:
            return None, (f'Nothing called "{title}" was found, so nothing was requested. If it is misspelled, call again with the '
                          "right title. Otherwise tell the user.")
        wanted = plain(title)
        found = [t for t in found if t.kind == kind] or found   # she may have guessed the kind
        fits = [t for t in found if wanted and any(set(wanted) <= set(name) for name in t.names)]
        # The exact name wins, unless it's obscure beside the others: "Lord of the Rings" isn't only the cartoon of 1978.
        fits = [t for t in fits if wanted in t.names and (year or t in well_known(fits))] or fits
        if year:
            fits = fits or found   # the search also knows other names of a title, and the year settles it
            # People are often a year off.
            dated = [t for t in fits if t.year == year] or [t for t in fits if t.year and abs(int(t.year) - int(year)) == 1]
            if not dated:
                return None, f"There is none from {year}. {ASK}Do you mean {self.options(well_known(fits))}?"
            fits = dated
        if not fits:
            return None, f"Nothing has exactly that name. {ASK}Do you mean {self.options(found[:3])}?"
        fits = well_known(fits)
        if len({t.label(True) for t in fits}) > 1:
            return None, f"{ASK}Do you mean {self.options(fits)}?"
        return max(fits, key=lambda t: t.votes), None

    @staticmethod
    def options(titles):
        titles = titles[:MOST_OPTIONS]
        mixed = len({t.kind for t in titles}) > 1
        return either(list(dict.fromkeys(t.label(mixed) for t in titles)))

    def request(self, title, kind=None, year=None, seasons=None):
        """Request a title. Returns a sentence for the model."""
        kind = KINDS.get(str(kind or "").strip().lower())
        found, problem = self.find(title, kind, spoken_year(str(year or "")))
        if problem:
            return problem
        if found.status == BLOCKED:
            return f"{found.label()} is blocked in Jellyseerr. Nothing was requested."
        return self.movie(found) if found.kind == "movie" else self.show(found, seasons)

    def movie(self, found):
        name = found.label()
        if found.status in (PARTLY, AVAILABLE):
            return f"The movie {name} is already in the library. Nothing had to be requested."
        if found.status in (PENDING, PROCESSING):
            return f"The movie {name} was already requested{', and waits for approval' if found.status == PENDING else ''}. It isn't in the library yet."
        return self.send(found, f"the movie {name}", {"mediaType": "movie", "mediaId": found.id})

    def show(self, found, asked):
        name = found.label()
        status, details = self.call(f"/tv/{found.id}")
        if status != 200:
            raise OSError(f"Jellyseerr gave no details: {status}")
        # Season 0 is the specials.
        all_seasons = {s["seasonNumber"]: s.get("airDate") or "" for s in details.get("seasons") or [] if s["seasonNumber"] and s.get("episodeCount")}
        if not all_seasons:
            return f"The show {name} has no episodes yet, so it can't be requested."
        wanted, named = self.pick(all_seasons, asked)
        if not wanted:
            return f"The show {name} only has {seasons_text(sorted(all_seasons))}. Nothing was requested."

        media = details.get("mediaInfo") or {}
        state = {s["seasonNumber"]: s.get("status") for s in media.get("seasons") or []}
        for request in media.get("requests") or []:
            if not request.get("is4k") and request.get("status") in (WAITING, APPROVED, FAILED):
                for season in request.get("seasons") or []:
                    if state.get(season["seasonNumber"]) not in (PARTLY, AVAILABLE):
                        state[season["seasonNumber"]] = PROCESSING
        have = [s for s in wanted if state.get(s) in (PARTLY, AVAILABLE)]
        coming = [s for s in wanted if state.get(s) in (PENDING, PROCESSING)]
        missing = [s for s in wanted if s not in have and s not in coming]
        known = " and ".join(f"{seasons_text(some)} {(one if len(some) == 1 else more)}" for some, one, more in (
            (have, "is already in the library", "are already in the library"),
            (coming, "was already requested", "were already requested")) if some)
        if not missing:
            return f"Of the show {name}, {known}. Nothing new was requested."
        if len(missing) > MOST_SEASONS and not named:
            return (f"The show {name} has {len(missing)} seasons that aren't in the library. "
                    f"{ASK}Do you want all of them, only the latest, or a certain season?")
        return self.send(found, f"{seasons_text(missing)} of the show {name}",
                         {"mediaType": "tv", "mediaId": found.id, "seasons": missing}, f" {known[0].upper()}{known[1:]}." if known else "")

    @staticmethod
    def pick(all_seasons, asked):
        """The seasons they mean, and whether they said which."""
        asked = str(asked or "").casefold()
        every = sorted(all_seasons)
        if re.search(r"\b(all|every|everything|whole|complete)\b", asked):
            return every, True
        if re.search(r"\b(latest|last|newest|new|current)\b", asked):
            today = datetime.date.today().isoformat()
            return [s for s in every if "" < all_seasons[s] <= today][-1:] or every[-1:], True
        numbers = [int(SPOKEN.get(w, w)) for w in re.findall(r"\w+", re.sub(r"(\d)(?:st|nd|rd|th)\b|\bs(?=\d)", r"\1", asked)) if SPOKEN.get(w, w).isdecimal()]
        if not numbers:
            return every, False
        if len(numbers) == 2 and re.search(r"-|–|\b(to|through|until)\b", asked):
            numbers = range(min(numbers), max(numbers) + 1)
        return [s for s in every if s in numbers], True

    def send(self, found, what, body, more=""):
        status, answer = self.call("/request", body)
        why = str(answer.get("message") or answer.get("error") or "no reason given")
        if status == 409:
            return f"{what[0].upper()}{what[1:]} was already requested."
        if status == 403:
            return f"Jellyseerr refused to request {what}: {why}"
        if status != 201:   # 202 is its answer when no season is left to request
            return f"Nothing was requested for {what}. Jellyseerr says: {why}"
        text = f"Requested {what}. " + ("It waits for approval in Jellyseerr." if answer.get("status") == WAITING
                                        else "It comes to the library once it is downloaded.")
        if found.kind == "movie" and found.date > datetime.date.today().isoformat():
            text += f" It is only released on {found.date}."
        return text + more
