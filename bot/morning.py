"""The morning digest from todo/: her line, then the day and the servers, in a direct message to the owner."""

import asyncio
import hmac
import logging

import discord
from aiohttp import web

import alerts

log = logging.getLogger("glados-bot")

THINK_SECONDS = 120       # nobody waits for it, and her model may have to load
FALLBACK = "Good morning. I watched your servers all night. You slept."
INSTRUCTIONS = ("It is morning, and you send the owner of this house their daily overview. Write only its opening, in English: two short sentences "
                "to them, with one dry remark about the weather or how much they have to do today. The full list is shown below your words, "
                "so don't list anything, don't invent events or problems, and don't say that all is well if something needs attention.")


def pieces(line, sections):
    """Messages of up to 2000 characters, cut between lines."""
    found, text = [], line
    for section in sections:
        lines = [f"**{section['icon']} {discord.utils.escape_markdown(section['title'])}**"]
        lines += [f"- {discord.utils.escape_markdown(' '.join(one.split()))}"[:1900] for one in section["lines"]]
        # A heading stays with its first line.
        blocks = ["\n\n" + "\n".join(lines[:2]), *("\n" + one for one in lines[2:])]
        for block in blocks:
            if len(text) + len(block) > 2000:
                found.append(text)
                text = block.lstrip("\n")
            else:
                text += block
    return [*found, text]


class Digest:
    """Answers {"sent": whether anyone got it}. One day's digest is sent once, unless "again" is set."""

    def __init__(self, bot, token, users):
        self.bot, self.token, self.users, self.lock = bot, token, users, asyncio.Lock()

    async def receive(self, request):
        given = request.headers.get("Authorization", "")
        if not hmac.compare_digest(given.encode(), f"Bearer {self.token}".encode()):
            return web.json_response({"error": "wrong token"}, status=401)
        try:
            body = await request.json()
            date, facts = str(body["date"]), str(body["facts"])[:2000]
            sections = [{"icon": str(s["icon"])[:8], "title": str(s["title"])[:100], "lines": [str(one) for one in s["lines"]]} for s in body["sections"]]
        except (ValueError, KeyError, TypeError, AttributeError):
            return web.json_response({"error": "not a digest"}, status=400)
        async with self.lock:     # todo/ may ask again while her model still loads
            if self.bot.state.data.get("digest") == date and not body.get("again"):
                return web.json_response({"sent": True})
            if not self.bot.is_ready():
                return web.json_response({"sent": False})
            try:
                line = await asyncio.wait_for(self.bot.in_her_words(INSTRUCTIONS, facts, FALLBACK), THINK_SECONDS)
            except TimeoutError:
                line = FALLBACK
            sent = await alerts.send(self.bot, self.users, pieces(" ".join(line.split())[:500], sections))
            if sent and not body.get("again"):     # a try at night must not replace the one in the morning
                self.bot.state.data["digest"] = date
                self.bot.state.save()
        log.info("Morning digest sent on Discord: %s", sent)     # not what it says
        return web.json_response({"sent": sent})
