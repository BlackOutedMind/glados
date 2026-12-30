"""Sorts what someone writes in the inbox channel: a task, a movie, a show, music, or something worth keeping.

The model only says what each part of a message is. What happens next is fixed: tasks and useful info
go to todo/, movies and shows to Jellyseerr through it, and music to music/. The answer shows the tag and
what the service really said, so nothing depends on her telling the truth about it.
"""

import asyncio
import json
import logging

log = logging.getLogger("glados-bot")

TAGS = {"to-do": "📝", "movie": "🎬", "show": "📺", "music": "🎵", "useful-info": "📌"}
MOST = 10                         # things in one message
FOLLOW_EVERY, FOLLOWS = 20, 540   # seconds, and how often: three hours, for music that is on its way

PROMPT = """You sort the messages that one person drops in a channel for later. Nobody reads your answer; a program does. Answer with JSON: a list with one entry for each separate thing in the message.
The tags:
to-do: something they have to do, buy, fix, call, pay or book.
movie: a film they want to have or watch.
show: a series or anime they want to have or watch, also when they name a season.
music: a song or an album they want to have or listen to.
useful-info: a fact, link, tip, number, address, code or idea to keep, that isn't something to do.
none: small talk, a question, a reaction, or anything that isn't meant to be kept.

The fields:
title: for a to-do, the task in their own words and language, short, without words such as "I have to", "remember to" or "add". For a movie, show, song or album only its name, as it is officially written. For useful-info, what it is in a few words.
artist: only for music, who made it. If they didn't say it and you are sure, fill it in. Otherwise leave it empty.
kind: album if they want a whole album, song for one song, and none for everything that isn't music.
year: only for a movie or show, if they said it.
seasons: only for a show, if they said which, such as 2 or latest.
Several titles, songs or things to buy are several entries. A bare title that you know is a movie, show or music, so tag it. If a title is both a movie and a show and they didn't say which, take the better known one. "Watch Dune" is a movie, not a to-do. "Buy the Dune book" is a to-do.
Messages can be in English or Portuguese."""

EXAMPLES = [
    ("need to fix the kitchen tap and buy milk", [("to-do", "Fix the kitchen tap"), ("to-do", "Buy milk")]),
    ("Severance season 2, and that movie Arrival", [("show", "Severance", {"seasons": "2"}), ("movie", "Arrival")]),
    ("the album In Rainbows", [("music", "In Rainbows", {"kind": "album", "artist": "Radiohead"})]),
    ("Clocks by Coldplay", [("music", "Clocks", {"kind": "song", "artist": "Coldplay"})]),
    ("pagar a conta de luz", [("to-do", "Pagar a conta de luz")]),
    ("the router's admin page is 10.0.0.1, user admin", [("useful-info", "Router admin page")]),
    ("lol nice one", [("none", "")]),
]
SCHEMA = {"type": "object", "required": ["things"], "properties": {"things": {"type": "array", "maxItems": MOST, "items": {
    "type": "object", "required": ["tag", "title", "kind"], "properties": {
        "tag": {"type": "string", "enum": [*TAGS, "none"]}, "title": {"type": "string"},
        "kind": {"type": "string", "enum": ["song", "album", "none"]}, "artist": {"type": "string"}, "year": {"type": "string"}, "seasons": {"type": "string"}}}}}}
QUESTION = "The question for them is:"


def example(things):
    return json.dumps({"things": [{"tag": t[0], "title": t[1], "kind": "none", **(t[2] if len(t) > 2 else {})} for t in things]}, ensure_ascii=False)


def request(text):
    """The messages for the model."""
    messages = [{"role": "system", "content": PROMPT}]
    for said, things in EXAMPLES:
        messages += [{"role": "user", "content": said}, {"role": "assistant", "content": example(things)}]
    return [*messages, {"role": "user", "content": text[:4000]}]


def read(content):
    """[{tag, title, ...}] from the model's answer, without what isn't worth keeping. ValueError if it makes no sense."""
    things = json.loads(content or "")
    things = things.get("things") if isinstance(things, dict) else None
    if not isinstance(things, list):
        raise ValueError("no list of things")
    found = []
    for thing in things[:MOST]:
        if not isinstance(thing, dict) or thing.get("tag") not in TAGS:
            continue
        kept = {"tag": thing["tag"], "title": " ".join(str(thing.get("title") or "").split())[:200]}
        for name in ("artist", "year", "seasons"):
            if value := str(thing.get(name) or "").strip():
                kept[name] = value[:100]
        kept["album"] = kept["tag"] == "music" and thing.get("kind") == "album"
        if kept["title"] and kept not in found:
            found.append(kept)
    return found


def plainly(result):
    """A service's answer for a person to read. Some of it is written for the model."""
    _, asked, question = result.partition(QUESTION)
    return question.strip() if asked else result


class Inbox:
    def __init__(self, bot):
        self.bot, self.following = bot, set()

    async def sort(self, text):
        """What is in the message, or None if somebody in it needs an answer and not a tag."""
        return await self.bot.brain.sort(request(text), SCHEMA, read)

    async def keep(self, thing, original, link):
        """Put one thing where it belongs. Returns (what happened, the id of music that is on its way)."""
        tag, title = thing["tag"], thing["title"]
        if tag == "to-do":
            return await self.bot.todo("add_todo", {"item": title}), ""   # todo/ picks the category
        if tag == "useful-info":
            return await self.bot.todo("save_info", {"about": title, "text": f"{original}\n{link}".strip()}), ""
        if tag == "music":
            answer = await self.bot.fetch_music(title, thing.get("artist"), thing["album"])
            return answer["message"], answer["id"]
        return await self.bot.todo("request_media", {"title": title, "kind": tag, "year": thing.get("year"), "seasons": thing.get("seasons")}), ""

    async def handle(self, things, original, link, failures):
        """[(line for Discord, id of music on its way)], one for each thing, in order."""
        lines = []
        for thing in things:
            try:
                result, key = await self.keep(thing, original, link)
            except failures as e:
                log.warning("Inbox, %s: %r", thing["tag"], e)
                result, key = f"\"{thing['title']}\" wasn't saved. {e or type(e).__name__}", ""
            lines.append((f"{TAGS[thing['tag']]} **{thing['tag']}** · {plainly(result)}", key))
        return lines

    def follow(self, send, key):
        """Tell them when the music is there, or that it won't come."""
        task = asyncio.create_task(self._follow(send, key))
        self.following.add(task)
        task.add_done_callback(self.following.discard)

    async def _follow(self, send, key):
        for _ in range(FOLLOWS):
            await asyncio.sleep(FOLLOW_EVERY)
            state, text = await self.bot.music_fetched(key)
            if state == "unknown":
                text = "The music service was restarted while it was getting your music. Ask for it again if it doesn't show up."
            if state in ("done", "failed", "unknown"):
                await send(f"{TAGS['music']} {text[:1].upper()}{text[1:]}"[:2000])
                return
