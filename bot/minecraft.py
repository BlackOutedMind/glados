"""The Minecraft reactor service, a separate program that this bot only reads from."""

import asyncio
import json
import logging

import aiohttp

log = logging.getLogger("glados-bot")

MUTABLE = {"alarm", "draconic_throttle"}   # trips and shutdowns are always posted
FACTS = {
    "server_online": "Minecraft server is online.",
    "server_offline": "Minecraft server is offline.",
    "scram": "Reactor SCRAM.",
    "rps_trip": "Reactor protection system tripped.",
    "alarm": "Reactor alarm.",
    "draconic_throttle": "Draconic reactor throttled.",
    "draconic_trip": "Draconic reactor tripped.",
    "draconic_trip_reset": "Draconic reactor trip was reset.",
    "draconic_state": "Draconic reactor changed state.",
}


def kind(event):
    return str(event.get("type") or event.get("event") or "").replace(".", "_")


def describe(event):
    """An event as a plain sentence with whatever details came with it."""
    details = {**event, **(event["data"] if isinstance(event.get("data"), dict) else {})}
    extra = [f"{k.replace('_', ' ')}: {v}" for k, v in details.items()
             if k not in ("id", "type", "event", "data", "time", "timestamp", "ts") and isinstance(v, (str, int, float))
             and v != ""]
    return FACTS.get(kind(event), kind(event)) + (f" ({', '.join(extra)})" if extra else "")


class Minecraft:
    def __init__(self, bot, url, token, batch_seconds=5):
        self.bot, self.url, self.token, self.batch_seconds = bot, url.rstrip("/"), token, batch_seconds
        self.waiting = []

    @property
    def headers(self):
        return {"X-Token": self.token} if self.token else {}

    async def status(self):
        async with self.bot.http_session.get(self.url + "/status", headers=self.headers,
                                             timeout=aiohttp.ClientTimeout(total=15)) as r:
            r.raise_for_status()
            return json.dumps(await r.json(content_type=None), ensure_ascii=False)[:3000]

    async def chat(self, player, text):
        async with self.bot.http_session.post(self.url + "/chat", json={"player": player, "text": text},
                                              headers=self.headers, timeout=aiohttp.ClientTimeout(total=180)) as r:
            r.raise_for_status()
            return (await r.json(content_type=None))["reply"]

    async def follow(self):
        """Stay connected to the event stream. After a gap, the service resends what was missed."""
        wait = 5
        while True:
            try:
                since = self.bot.state.data.get("minecraft_last_event")
                url = f"{self.url}/events" + (f"?since={since}" if since is not None else "")
                async with self.bot.http_session.ws_connect(url, headers=self.headers, heartbeat=30) as ws:
                    log.info("Following Minecraft events")
                    wait = 5
                    async for message in ws:
                        if message.type is aiohttp.WSMsgType.TEXT:
                            self._event(json.loads(message.data))
            except (aiohttp.ClientError, TimeoutError, ValueError) as e:
                log.warning("Minecraft events: %s", e or type(e).__name__)
            await asyncio.sleep(wait)
            wait = min(wait * 2, 300)

    def _event(self, event):
        number = event.get("id", event.get("last_id"))
        if kind(event) == "hello":
            # The first time, start from now instead of replaying everything.
            self.bot.state.data.setdefault("minecraft_last_event", number)
            return
        if number is not None:
            self.bot.state.data["minecraft_last_event"] = number
            self.bot.state.save()
        self.waiting.append(event)
        if len(self.waiting) == 1:
            self.sender = asyncio.create_task(self._send_soon())

    async def _send_soon(self):
        await asyncio.sleep(self.batch_seconds)
        events, self.waiting = self.waiting, []
        for guild in self.bot.minecraft_guilds():
            state = self.bot.state.guild(guild.id)
            channel = guild.get_channel(int(state.get("minecraft_channel_id") or 0))
            alarms = state.get("minecraft_alarms", True)
            facts = [describe(e) for e in events if alarms or kind(e) not in MUTABLE]
            if not channel or not facts:
                continue
            plain_facts = "\n".join(f"-# {fact}" for fact in facts)
            line = await self.bot.in_her_words(
                f"Report this to the players in {self.bot.settings.minecraft_language}, in one or two sentences. "
                "Say only what is listed.", "\n".join(facts), "")
            await channel.send(f"{line}\n{plain_facts}".strip()[:2000])
