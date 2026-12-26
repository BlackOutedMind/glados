"""Shows and films from Jellyfin on the Fire TV: finds the title, gets everything ready and starts it.

Home Assistant turns on the Fire TV, opens Jellyfin there and switches the receiver.
Jellyfin itself finds the title and the next episode, and tells its app on the Fire TV
to play. Used by server.py. Standard library only.
"""

import difflib
import json
import re
import threading
import time
import unicodedata
import urllib.parse
import urllib.request

APP = "org.jellyfin.androidtv"
# The media player of Home Assistant's Android Debug Bridge integration, for each Fire TV.
FIND_FIRE_TV = """{% set found = namespace(all=[]) %}{% for entity in integration_entities('androidtv') if entity.startswith('media_player.')
 and 'Fire TV' in (device_attr(entity, 'model') or '') %}{% set found.all = found.all + [entity] %}{% endfor %}{{ found.all | to_json }}"""
NUMBERS = {w: str(n) for n, w in enumerate("zero one two three four five six seven eight nine ten eleven twelve".split())}
ANYTHING = {"", "something", "anything", "tv", "jellyfin", "it", "some", "one"}   # no title at all


class Unclear(Exception):
    """Something the user has to clear up or repair. Its text goes back to the model."""


class NotFound(Unclear):
    """The title isn't in the library."""


def plain(title):
    """A title as it may be spoken: 'The Office (US)' is 'office us'."""
    title = unicodedata.normalize("NFKD", title.casefold().replace("&", " and ").replace("'", "").replace("’", ""))
    found = re.findall(r"\w+", "".join(c for c in title if not unicodedata.combining(c)))
    return " ".join(NUMBERS.get(w, w) for w in found if w not in ("the", "a", "an"))


def understand(show, season=None, episode=None, kind=None):
    """(title, season, episode, kind) from what the model passed, which may hold all of it in one text."""
    text = " ".join(str(show or "").split())
    kind = {"movie": "Movie", "show": "Series"}.get(kind)

    def number(value):
        value = str(value if value is not None else "").strip().casefold()
        value = re.search(r"\d+", NUMBERS.get(value, value))   # she may send 3.0 for 3
        return int(value[0]) if value else None

    said = rf"(\d+|{'|'.join(NUMBERS)})\b"
    if match := re.search(r"[\s,]*\bs(\d+) ?e(\d+)\b", text, re.I):
        season, episode = season or match[1], episode or match[2]
        text = text[:match.start()] + text[match.end():]
    # Only with a title before it or "of" after it, so that a film called "Episode 1" keeps its name.
    for word in ("season", "episode"):
        if match := re.search(rf"[\s,]+(?:from |of )?{word} {said}|^{word} {said},? (?:of |from )", text, re.I):
            value = match[1] or match[2]
            season, episode = (season or value, episode) if word == "season" else (season, episode or value)
            text = (text[:match.start()] + " " + text[match.end():]).strip(" ,")
    text = re.sub(r"\s+(?:on|in|from) (?:the |my )?(?:jellyfin|fire ?tv|tv|home theat(?:er|re)|avr|receiver)$", "", text, flags=re.I)
    if match := re.match(r"(?:(?:the|a|an|some) )?(movie|film|show|series|tv show)s?\b\s*(?:called |named )?", text, re.I):
        kind = kind or ("Movie" if match[1].casefold() in ("movie", "film") else "Series")
        rest = text[match.end():]
        if rest or not match[0].casefold().startswith("the "):
            text = rest
    title = "" if plain(text) in ANYTHING and not (kind and plain(text) == "it") else text.strip(" ,.")
    return title, number(season), number(episode), kind


def choose(items, title, kind=None):
    """The one item of the library that is meant. Raises Unclear when there is none, or more than one."""
    # "The Office from 2005", as an answer to the question below.
    year = re.search(r"[\s(]+(?:from |of )?((?:19|20)\d\d)\)?$", title)
    if year and any(str(i.get("ProductionYear")) == year[1] and plain(i.get("Name") or "") == plain(title[:year.start()]) for i in items):
        items, title = [i for i in items if str(i.get("ProductionYear")) == year[1]], title[:year.start()]
    wanted = plain(title)
    named = [(item, {plain(n) for n in (item.get("Name"), item.get("OriginalTitle")) if n}) for item in items]
    found = [i for i, names in named if wanted in names or wanted.replace(" ", "") in {n.replace(" ", "") for n in names}]
    if not found:
        found = [i for i, names in named if wanted and any(f" {wanted} " in f" {n} " for n in names)]
    if not found and wanted:   # misheard, or said a little differently
        scores = sorted(((max((difflib.SequenceMatcher(None, wanted, n).ratio() for n in names), default=0), n)
                         for n, (_, names) in enumerate(named)), reverse=True)
        best = scores[0][0] if scores else 0
        found = [named[n][0] for score, n in scores if best >= 0.75 and score >= best - 0.05]
    # "I want to watch Fargo" is about the series when there is a film too.
    if len(found) > 1:
        found = [i for i in found if i["Type"] == (kind or "Series")] or found
    if not found:
        raise NotFound(f'Jellyfin has nothing called "{title}". Nothing was changed.')
    if len(found) > 1:
        # Two of the same name differ by their year.
        names = [i["Name"] for i in found]
        shown = [n if names.count(n) == 1 else f"{n} from {i.get('ProductionYear', 'another year')}" for i, n in zip(found, names)]
        more = " There are others too." if len(shown) > 4 else ""
        raise Unclear(f"Nothing was changed yet. More than one title fits.{more} The last words of your answer must be this question, "
                      f"with nothing after it: Do you mean {' or '.join(shown[:4])}?")
    return found[0]


class Jellyfin:
    """Its API. Every failure is an OSError."""

    def __init__(self, url, key):
        self.url, self.key = url.rstrip("/"), key

    def call(self, path, post=False, **query):
        query = urllib.parse.urlencode({k: v for k, v in query.items() if v is not None})
        request = urllib.request.Request(f"{self.url}{path}{'?' + query if query else ''}", b"" if post else None,
                                         {"Authorization": f'MediaBrowser Token="{self.key}"'}, method="POST" if post else "GET")
        with urllib.request.urlopen(request, timeout=15) as response:
            body = response.read()
        try:
            return json.loads(body) if body else None
        except ValueError as e:
            raise OSError(f"{path}: not JSON: {e}") from e

    def titles(self):
        return self.call("/Items", recursive="true", includeItemTypes="Series,Movie", fields="OriginalTitle",
                         enableImages="false", enableUserData="false")["Items"]

    def device_id(self, named=""):
        """The one Fire TV that may be used, by its name or id, or None before the app has ever signed in.

        Other homes may use the same server, so with several devices this never guesses.
        """
        known = {d["Id"]: {str(d.get(k) or "").casefold() for k in ("Id", "Name", "CustomName")}
                 for d in self.call("/Devices")["Items"] if "android tv" in (d.get("AppName") or "").casefold()}
        found = [i for i, names in known.items() if not named or named.casefold() in names]
        if len(found) > 1 or (known and not found):
            raise Unclear("Jellyfin knows several TVs, so it is unclear which one is here. Nothing was started. JELLYFIN_DEVICE in todo/.env has to "
                          "name this Fire TV, see todo/README.md." if found else
                          "Jellyfin doesn't know the TV in JELLYFIN_DEVICE, from todo/.env. Nothing was started.")
        return found[0] if found else None

    def session(self, named=""):
        """The app on that Fire TV, if it is open, connected and signed in."""
        device = self.device_id(named)
        return next((s for s in self.call("/Sessions") if device and s.get("DeviceId") == device
                     and s.get("SupportsMediaControl") and s.get("UserId")), None)

    def episode(self, series, user, season=None, episode=None):
        """The episode they named, or the one they would watch next."""
        if season is None and episode is None:
            if up := self.call("/Shows/NextUp", seriesId=series["Id"], userId=user, limit=1)["Items"]:
                return up[0]
        if episode is not None and season is None:
            season = 1
        items = [i for i in self.call(f"/Shows/{series['Id']}/Episodes", userId=user, season=season, isMissing="false")["Items"]
                 if season is not None or i.get("ParentIndexNumber")]   # season 0 is the specials
        if episode is not None:
            items = [i for i in items if i.get("IndexNumber") == episode]
        if not items:
            missing = " ".join(f"{w} {n}" for w, n in (("season", season), ("episode", episode)) if n is not None) or "any episode"
            raise Unclear(f"{series['Name']} is in Jellyfin, but not {missing}.")
        return next((i for i in items if not (i.get("UserData") or {}).get("Played")), items[0])

    def play(self, session, item):
        # Without a position, the app goes on where the user stopped. The server adds the episodes after it.
        self.call(f"/Sessions/{session['Id']}/Playing", post=True, playCommand="PlayNow", itemIds=item["Id"])


class Cinema:
    def __init__(self, home, jellyfin, fire_tv="", source="Fire TV", device="", wait=1.0):
        self.home, self.jellyfin = home, jellyfin   # jellyfin is None without a key
        self.fire_tv, self.source, self.device, self.wait = fire_tv, source, device, wait
        self.lock = threading.Lock()

    def find_fire_tv(self):
        if self.fire_tv:
            return self.fire_tv
        found = self.home.call("/api/template", {"template": FIND_FIRE_TV})
        if not found:
            raise Unclear("Home Assistant doesn't know the Fire TV yet. It has to be added there first. Nothing was changed.")
        if len(found) > 1:
            raise Unclear(f"There is more than one Fire TV. Set FIRE_TV in todo/.env to one of: {', '.join(found)}. Nothing was changed.")
        return found[0]

    def until(self, seconds, check):
        """The first true answer of check(), or None when the time is over."""
        for n in range(max(1, round(seconds))):
            if n:
                time.sleep(self.wait)
            if answer := check():
                return answer
        return None

    def open_app(self, entity):
        """Whether Jellyfin is on the screen of the Fire TV. Turning it on or opening an app twice does no harm."""
        def act(action, **data):
            self.home.call(f"/api/services/{action}", {"entity_id": entity, **data}, timeout=30)

        def state():
            act("homeassistant/update_entity")
            return self.home.call(f"/api/states/{entity}")

        # It may be waking up together with the receiver.
        if not self.until(20, lambda: state()["state"] not in ("unavailable", "unknown")):
            raise Unclear("The Fire TV does not answer, so Jellyfin was not opened. It may have no power, or no longer allow Home Assistant.")
        # Home Assistant reports no error when the Fire TV misses a command, so look and try again.
        for _ in range(3):
            act("media_player/turn_on")
            act("media_player/select_source", source=APP)
            if self.until(5, lambda: state()["attributes"].get("app_id") == APP):
                return
        raise Unclear("The Fire TV is on, but Jellyfin did not open. It may not be installed there.")

    def switch_receiver(self, answer):
        try:
            answer.append(self.home.script("glados_switch_receiver", timeout=75, input=self.source))
        except OSError as e:
            print(f"Receiver: {e}", flush=True)
            answer.append("The receiver did not answer, so its input may be wrong.")

    def watch(self, show=None, season=None, episode=None, kind=None):
        title, season, episode, kind = understand(show, season, episode, kind)
        if not self.lock.acquire(blocking=False):
            raise Unclear("A show is being started already. Wait a moment.")
        try:
            return self._watch(title, season, episode, kind)
        finally:
            self.lock.release()

    def _watch(self, title, season, episode, kind):
        entity = self.find_fire_tv()
        item = None
        if title:
            if not self.jellyfin:
                raise Unclear("I can open Jellyfin, but not pick a show: JELLYFIN_KEY is missing in todo/.env. Nothing was changed.")
            try:
                self.jellyfin.device_id(self.device)   # before anything is turned on
                item = choose(self.jellyfin.titles(), title, kind)
            except OSError as e:
                print(f"Jellyfin: {e}", flush=True)
                raise Unclear("Jellyfin does not answer, so there is nothing to watch. Nothing was changed.") from e

        receiver = []
        switching = threading.Thread(target=self.switch_receiver, args=(receiver,))
        switching.start()
        try:
            self.open_app(entity)
            problem = ""
        except Unclear as e:
            problem = str(e)
        finally:
            switching.join()   # before anything plays, or its beginning is lost
        # Only what went wrong is worth telling.
        trouble = "" if receiver[0].startswith("The receiver is now on") else " " + receiver[0]
        if problem:
            return problem + (trouble or f" {receiver[0]}")
        if not item:
            return "Jellyfin is open on the Fire TV." + trouble
        try:
            return self.start(item, season, episode) + trouble
        except Unclear as e:
            return f"{e} Jellyfin is open on the Fire TV.{trouble}"
        except OSError as e:
            print(f"Jellyfin: {e}", flush=True)
            return f"Jellyfin is open on the Fire TV, but {item['Name']} did not start: the server gave an error.{trouble}"

    def start(self, item, season, episode):
        session = self.until(25, lambda: self.jellyfin.session(self.device))
        if not session:
            raise Unclear(f"{item['Name']} did not start, because no one is signed in to Jellyfin on the Fire TV. "
                          "Someone has to pick their user on the screen, then ask again.")
        chosen, name = item, item["Name"]
        if item["Type"] == "Series":
            chosen = self.jellyfin.episode(item, session["UserId"], season, episode)
            name += f", season {chosen.get('ParentIndexNumber', '?')} episode {chosen.get('IndexNumber', '?')}, {chosen.get('Name', '')}"
        self.jellyfin.play(session, chosen)

        def playing():
            now = next((s for s in self.jellyfin.call("/Sessions") if s["Id"] == session["Id"]), {})
            return (now.get("NowPlayingItem") or {}).get("Id") == chosen["Id"]

        if self.until(20, playing):
            return f"Now playing on the Fire TV: {name}."
        return f"Jellyfin was told to play {name}, but it has not started yet. It may still be loading."
