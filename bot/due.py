"""Reminders that are due, from todo/: her line and the reminder, in a direct message to the owner."""

import asyncio
import hmac
import logging
import random

import discord
from aiohttp import web

import alerts

log = logging.getLogger("glados-bot")

THINK_SECONDS = 15        # a reminder shouldn't wait for a model to load
FALLBACK = ["You asked me to remember this, because you can't.", "I have kept my part of the arrangement. Now it's your turn.",
            "Your memory has been outsourced to me. You're welcome.", "I counted the seconds. All of them."]
INSTRUCTIONS = ("The owner of this house asked you to remind them of something, and it is time. Say one or two short sentences to them, in English, "
                "that go with the reminder. The reminder itself is shown and read out before your words, so don't repeat it or its time, and don't add "
                "facts. It is theirs to do, not yours.")


class Reminders:
    """Answers {"line": her words, "sent": whether anyone got the message}. todo/ says the same line at home."""

    def __init__(self, bot, token, users):
        self.bot, self.token, self.users = bot, token, users

    async def receive(self, request):
        given = request.headers.get("Authorization", "")
        if not hmac.compare_digest(given.encode(), f"Bearer {self.token}".encode()):
            return web.json_response({"error": "wrong token"}, status=401)
        try:
            body = await request.json()
            text, note = str(body["text"])[:500], str(body.get("note") or "")[:200]
        except (ValueError, KeyError, TypeError, AttributeError):
            return web.json_response({"error": "not a reminder"}, status=400)
        fallback = random.choice(FALLBACK)
        try:
            line = await asyncio.wait_for(self.bot.in_her_words(INSTRUCTIONS, f"The reminder: {text}\n{note}".strip(), fallback), THINK_SECONDS)
        except TimeoutError:
            line = fallback
        line = " ".join(line.split())[:400]
        sent = False
        if self.bot.is_ready():
            shown = f"⏰ **{discord.utils.escape_markdown(text)}**" + (f"\n-# {note}" if note else "")
            sent = await alerts.send(self.bot, self.users, [f"{shown}\n{line}"])
        log.info("A reminder is due, sent on Discord: %s", sent)   # not what it says
        return web.json_response({"line": line, "sent": sent})
