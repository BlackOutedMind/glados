"""Reads what someone asked to hear: "put on Creep by Radiohead on the home theater at 30"."""

import re
from dataclasses import dataclass
from difflib import SequenceMatcher

from library import meaning, words

# Ways to say the usual place. They aren't part of a song, and not a device that Spotify knows by that name.
_PLACE = (r"(?:a\.? ?v\.? ?r\.?|receiver|home (?:theat(?:er|re)|cinema)|theat(?:er|re)|living room|stereo|sound ?system|(?:loud)?speakers?"
          r"|heos|denon|tv|here|home)")
_SERVICE = r"(?P<service>spotify|(?:music |local |my |our )*(?:library|collection))"
HERE = re.compile(rf"(?:the |my |our )?(?:{_PLACE}\s*)+", re.IGNORECASE)
_TAIL = re.compile(rf"(?:^|\s+)(?:(?:on|in|at|to|from|through|via|using|over|with)\s+)(?:the |my |our )?(?:{_SERVICE}|{_PLACE}(?:\s+{_PLACE})*)$",
                   re.IGNORECASE)
# "Artemas on Spotify" was once heard as "Artemasus Potify".
_MISHEARD = re.compile(r"(?:^|\s+)(?:(?:on|from|in|us)\s+)?s?pot+if(?:y|ie|ies|ied)$", re.IGNORECASE)
_VOLUME = re.compile(r"(?:^|\s+)(?:(?:and|,)?\s*(?:set|turn|put)?\s*(?:the\s+)?(?:at|to|with)?\s*(?:the\s+)?volume\s*(?:to|at|of)?|at)"
                     r"\s+(\d{1,3})\s*(?:%|percent)?$", re.IGNORECASE)
_START = re.compile(r"^(?:please\s+)?(?:play|put on|toca|toque|bota|coloca)\s+", re.IGNORECASE)
_NOTHING = {"", "music", "some music", "something", "anything", "a song", "some songs", "spotify", "my music", "musica", "música"}
# Versions nobody means unless they say so.
_OTHERS = {"karaoke", "cover", "remix", "live", "instrumental", "tribute", "acoustic", "sped", "slowed", "nightcore", "demo", "remastered"}
# Kinds of music, for which a playlist is what they mean and not a song of that name.
_GENRES = set("jazz rock pop metal punk blues classical techno house trance funk soul disco reggae rap country folk ambient lofi electronic "
              "indie samba pagode sertanejo mpb forro synthwave".split()) | {
    "hip hop", "lo fi", "bossa nova", "heavy metal", "r b", "drum and bass", "classic rock", "k pop", "relaxing", "chill", "christmas",
    "workout", "party", "focus", "sleep", "study", "dinner"}


@dataclass
class Wish:
    query: str = ""        # what to play, without the place and the volume
    source: str = ""       # "spotify" or "library" if they named one
    volume: int | None = None


def read(text):
    text = _START.sub("", " ".join(text.split()).strip(" .!?,"))
    wish = Wish()
    while True:   # "on spotify on the avr at 30", in any order
        before = text
        if match := _VOLUME.search(text):
            wish.volume, text = int(match[1]), text[:match.start()].strip(" ,")
        if match := _TAIL.search(text):
            if match["service"]:
                wish.source = "spotify" if match["service"].lower() == "spotify" else "library"
            text = text[:match.start()].strip(" ,")
        elif match := _MISHEARD.search(text):
            wish.source, text = "spotify", text[:match.start()].strip(" ,")
        if text == before:
            break
    if text.lower() == "spotify":
        wish.source = "spotify"
    wish.query = "" if text.lower() in _NOTHING or HERE.fullmatch(text) else text
    return wish


def split(query):
    """(kind, name, artist). The kind is what they said it is, or "" if they didn't."""
    if match := re.match(r"(?:(?:some|a few|the)\s+)?(?:music|songs?|something|anything|m[uú]sicas?)\s+(?:by|from|d[aeo])\s+(.+)", query, re.IGNORECASE):
        return "artist", match[1], ""
    kind = ""
    if match := re.match(r"(?:the |an? |my )?(song|track|album|artist|band|playlist)\s+(?:called |named )?(.+)", query, re.IGNORECASE):
        kind = {"song": "track", "band": "artist"}.get(match[1].lower(), match[1].lower())
        query = match[2]
    elif match := re.match(r"(.+?)\s+(album|playlist)$", query, re.IGNORECASE):
        query, kind = match[1], match[2].lower()
        query = re.sub(r"^(?:the|my|an?)\s+", "", query, flags=re.IGNORECASE)
    elif match := re.match(r"(?:some|a (?:bit|little) (?:of )?)\s*(.+)", query, re.IGNORECASE):
        kind, query = "mood", match[1]   # "some jazz"
    if not kind and " ".join(words(re.sub(r"\s+(?:music|songs|tunes)$", "", query, flags=re.IGNORECASE))) in _GENRES:
        kind = "mood"
    name, by, artist = query.rpartition(" by ")
    return (kind, name, artist) if by and kind != "mood" else (kind, query, "")


def alike(a, b):
    """0 to 1 for two names, forgiving about spelling, since she may have misheard."""
    a, b = " ".join(meaning(a)), " ".join(meaning(b))
    return 1.0 if a == b else SequenceMatcher(None, a, b).ratio() if a and b else 0.0


def _track_score(item, name, artist):
    title = re.sub(r"\s*[(\[].*?[)\]]|\s+-\s+.*", "", item["name"]) or item["name"]
    artists = [a["name"] for a in item["artists"]]
    if artist:
        score = alike(name, title) + max(alike(artist, a) for a in artists)
    else:   # "still alive glados" can hold the artist too
        score = 2 * max(alike(name, title), *(max(alike(name, f"{title} {a}"), alike(name, f"{a} {title}")) for a in artists))
    unasked = _OTHERS & set(words(" ".join([item["name"], *artists]))) - set(words(f"{name} {artist}"))
    return score - 0.3 * len(unasked)


def choose(found, kind, name, artist):
    """(kind, item) that fits best, or None. `found` has Spotify's lists by kind, best known first."""
    found = {k: [i for i in found.get(k) or [] if i] for k in ("track", "artist", "album", "playlist")}
    if kind in ("artist", "playlist", "album") and found[kind]:
        def score(item):
            by = max((alike(artist, a["name"]) for a in item.get("artists") or []), default=0) if artist else 0
            return alike(name, item["name"]) + by
        return kind, max(found[kind], key=score)
    # Just a band's name means its music, unless a song is called the same and they said "song".
    band = next((a for a in found["artist"][:3] if alike(name, a["name"]) >= 0.93), None)
    if band and not artist and kind != "track":
        return "artist", band
    # A name she misheard: closer to a band than to any song.
    if not kind and not artist and found["artist"]:
        band = max(found["artist"], key=lambda a: alike(name, a["name"]))
        song = max((alike(name, t["name"]) for t in found["track"]), default=0)
        if alike(name, band["name"]) >= max(0.8, song + 0.05):
            return "artist", band
    if kind == "mood" and found["playlist"]:
        return "playlist", found["playlist"][0]
    if found["track"]:
        # max() keeps the first of equals: the best known one.
        return "track", max(found["track"], key=lambda t: round(_track_score(t, name, artist), 1))
    return next(((k, items[0]) for k, items in found.items() if items), None)
