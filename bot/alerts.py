"""Grafana's critical alerts, told to the owner in a direct message and, through Home Assistant, out loud."""

import asyncio
import datetime
import hmac
import logging

import aiohttp
import discord
from aiohttp import web

log = logging.getLogger("glados-bot")

PORT = 8772
THINK_SECONDS = 15        # Grafana gives up on a slow answer, and an alert shouldn't wait for a model to load
FORGET_DAYS = 30
SHOWN = 8                 # alerts written out in one message
NO_DATA = {"DatasourceNoData": "Grafana gets no data for this rule.", "DatasourceError": "Grafana can't check this rule."}
HIDDEN_LABELS = {"job", "fstype", "alertname", "rulename", "severity", "grafana_folder", "datasource_uid", "ref_id"}
FALLBACK = {"firing": "Something you built is failing. I would act surprised, but I keep records.",
            "resolved": "The problem is over. I assume it got bored."}
INSTRUCTIONS = {
    "firing": "Tell the owner of these machines, in English, that this monitoring alert just started. One or two short sentences. The "
              "exact facts are shown below your words, so don't repeat numbers, and don't guess causes or fixes.",
    "resolved": "Tell the owner of these machines, in English, that this monitoring alert is over. One short sentence. Don't guess why it ended.",
}


def is_critical(alert, severities):
    """An alert without a severity counts: someone chose to send it here."""
    severity = str((alert.get("labels") or {}).get("severity") or "").lower()
    return not severity or "*" in severities or severity in severities


def name(alert):
    labels = alert.get("labels") or {}
    return str(labels.get("rulename") or labels.get("alertname") or "Unnamed alert")


def describe(alert):
    """An alert as one plain line: what, where and how bad, as Grafana wrote it."""
    labels, notes = alert.get("labels") or {}, alert.get("annotations") or {}
    said = [str(notes[k]).strip() for k in ("summary", "description") if notes.get(k)]
    where = ", ".join(f"{k}: {v}" for k, v in sorted(labels.items())
                      if k not in HIDDEN_LABELS and not k.startswith("__") and str(v) not in " ".join(said))
    if labels.get("alertname") in NO_DATA:
        said.insert(0, NO_DATA[labels["alertname"]])
    elif not said and alert.get("values"):
        said = [", ".join(f"{k} = {v}" for k, v in alert["values"].items())]
    line = name(alert) + (f" ({where})" if where else "") + (f": {' '.join(said)}" if said else "")
    return " ".join(line.split())[:400]


async def send(bot, users, pieces):
    """A direct message to each of them. True if it reached anyone."""
    reached = False
    for user_id in users:
        try:
            user = bot.get_user(user_id) or await bot.fetch_user(user_id)
            channel = user.dm_channel or await user.create_dm()
            for piece in pieces:
                await channel.send(piece, suppress_embeds=True)
        except (discord.DiscordException, aiohttp.ClientError, TimeoutError) as e:
            log.warning("Message not delivered to one person: %s", e or type(e).__name__)
            continue
        reached = True
        # So "what does that mean?" makes sense to her. Not as something she said in the conversation: after a few of those she only repeats them.
        bot.notices[channel.id].append((datetime.datetime.now(datetime.timezone.utc), "\n".join(pieces)))
    return reached


class Alerts:
    """Also the door for what else comes in over HTTP: `more` is {path: handler}. Without a token there are no alerts."""

    def __init__(self, bot, token, users, severities, speak_url="", repeat_hours=12, port=PORT, more=None):
        self.more = more or {}
        self.bot, self.token, self.users, self.severities = bot, token, users, severities
        self.speak_url, self.repeat, self.port = speak_url, datetime.timedelta(hours=repeat_hours), port
        self.lock = asyncio.Lock()
        self.speaking = set()
        self.runner = None

    async def start(self):
        app = web.Application(client_max_size=4 * 1024 * 1024)
        for path, handler in ({"/alerts": self.receive} if self.token else {}).items() | self.more.items():
            app.router.add_post(path, handler)
        self.runner = web.AppRunner(app, access_log=None)
        await self.runner.setup()
        await web.TCPSite(self.runner, "0.0.0.0", self.port).start()
        log.info("Waiting for %s on port %d", " and ".join((["Grafana's alerts"] if self.token else []) + [p.strip("/") for p in self.more]), self.port)

    async def stop(self):
        if self.runner:
            await self.runner.cleanup()

    async def receive(self, request):
        given = request.headers.get("Authorization", "")
        if not hmac.compare_digest(given.encode(), f"Bearer {self.token}".encode()):
            return web.json_response({"error": "wrong token"}, status=401)
        try:
            body = await request.json()
            alerts = [a for a in body["alerts"] if isinstance(a, dict)]
        except (ValueError, KeyError, TypeError):
            return web.json_response({"error": "not a Grafana notification"}, status=400)
        if not self.bot.is_ready():
            return web.json_response({"error": "not signed in to Discord yet"}, status=503)   # Grafana tries again
        told = 0
        async with self.lock:   # the same alert can arrive twice at once
            for status in ("firing", "resolved"):
                new = self.unknown(alerts, status)
                if not new:
                    continue
                if not await self.tell(status, new, body.get("truncatedAlerts") or 0):
                    return web.json_response({"error": "nobody could be reached on Discord"}, status=503)
                self.remember(status, new)
                told += len(new)
        log.info("Grafana sent %d alerts, %d of them news for the owner", len(alerts), told)   # not what they say
        return web.json_response({"told": told})

    # Grafana repeats an alert every few hours and with every change in its group. The owner hears of it once.

    @property
    def known(self):
        return self.bot.state.data.setdefault("alerts", {})

    @staticmethod
    def key(alert):
        return str(alert.get("fingerprint") or describe(alert))

    def unknown(self, alerts, status):
        now, found = datetime.datetime.now(datetime.timezone.utc), []
        for alert in alerts:
            if alert.get("status") != status or not is_critical(alert, self.severities):
                continue
            before = self.known.get(self.key(alert))
            if status == "resolved":
                new = before is not None   # no news about a problem they never heard of
            else:
                new = (before is None or before["started"] != alert.get("startsAt")
                       or now - datetime.datetime.fromisoformat(before["told"]) >= self.repeat)
            if new:
                found.append(alert)
        return found

    def remember(self, status, alerts):
        now = datetime.datetime.now(datetime.timezone.utc)
        for alert in alerts:
            if status == "resolved":
                self.known.pop(self.key(alert), None)
            else:
                self.known[self.key(alert)] = {"started": alert.get("startsAt"), "told": now.isoformat()}
        for key, seen in list(self.known.items()):
            if now - datetime.datetime.fromisoformat(seen["told"]) > datetime.timedelta(days=FORGET_DAYS):
                del self.known[key]
        self.bot.state.save()

    async def tell(self, status, alerts, truncated=0):
        """Her line with Grafana's facts under it, to everyone in users. True if it reached anyone."""
        facts = [describe(a) for a in alerts]
        try:
            line = await asyncio.wait_for(
                self.bot.in_her_words(INSTRUCTIONS[status], "\n".join(facts[:SHOWN]), FALLBACK[status]), THINK_SECONDS)
        except TimeoutError:
            line = FALLBACK[status]
        icon, more = "🔴" if status == "firing" else "🟢", max(len(facts) - SHOWN, 0) + truncated
        shown = [f"{icon} {discord.utils.escape_markdown(f)}" for f in facts[:SHOWN]] + ([f"And {more} more."] if more else [])
        # Her line is kept short so the facts always fit.
        pieces, text = [], line[:500]
        for fact in shown:
            if len(text) + len(fact) + 1 > 2000:
                pieces.append(text)
                text = fact
            else:
                text += "\n" + fact
        pieces.append(text)

        reached = await send(self.bot, self.users, pieces)
        if reached and status == "firing" and self.speak_url:
            task = asyncio.create_task(self.speak(line, alerts))
            self.speaking.add(task)
            task.add_done_callback(self.speaking.discard)
        return reached

    async def speak(self, line, alerts):
        """Home Assistant decides whether it is a good time and which phone says it."""
        names = list(dict.fromkeys(name(a) for a in alerts))
        others = f", and {len(names) - 3} more" if len(names) > 3 else ""
        text = f"{line} The alert is: {', '.join(names[:3])}{others}."
        try:
            async with self.bot.http_session.post(self.speak_url, json={"message": text},
                                                  timeout=aiohttp.ClientTimeout(total=15)) as r:
                r.raise_for_status()
            log.info("Alert handed to Home Assistant to be said out loud")
        except (aiohttp.ClientError, TimeoutError) as e:
            # Not the error itself: it can contain the address, which is a secret.
            log.warning("Alert not spoken: %s", type(e).__name__)
