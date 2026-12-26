"""The weekly question of which day suits everyone. One per server, kept in state.json."""

import datetime
import logging

import discord

import days

log = logging.getLogger("glados-bot")

VOTES_NEEDED = 4
WEEKLY_DAY, WEEKLY_HOUR = 0, 10   # Mondays at ten
DEFAULT_TITLE, DEFAULT_EVENT = "Game night", "Game night"
DEFAULT_HOUR = "19:00"


class PollView(discord.ui.View):
    """A button per weekday. The ids are the ones already on posted polls, so those keep working."""

    def __init__(self, polls, done=()):
        super().__init__(timeout=None)
        for i, label in enumerate(days.LABELS):
            button = discord.ui.Button(label=label, custom_id=f"weekly_poll_{i}", disabled=i in done, row=i // 4)
            button.callback = self._voter(polls, i)
            self.add_item(button)

    @staticmethod
    def _voter(polls, day):
        async def vote(interaction):
            await polls.vote(interaction, day)
        return vote


def read_deadline(value):
    """An ISO time or a Unix time, or None."""
    if not value:
        return None
    if isinstance(value, (int, float)):
        return datetime.datetime.fromtimestamp(value, datetime.timezone.utc)
    found = datetime.datetime.fromisoformat(value)
    return found if found.tzinfo else found.replace(tzinfo=datetime.timezone.utc)


def next_date(day, hour, now):
    """When this weekday comes next, today included unless the hour has passed."""
    date = now.date() + datetime.timedelta(days=(day - now.weekday()) % 7)
    start = datetime.datetime.combine(date, hour, now.tzinfo)
    return start if start > now else start + datetime.timedelta(days=7)


class Polls:
    def __init__(self, bot):
        self.bot = bot

    def state(self, guild):
        return self.bot.state.guild(guild.id)

    def is_open(self, guild):
        state = self.state(guild)
        return bool(state.get("message_id")) and not state.get("closed", True)

    def hour(self, state):
        return days.parse_hour(state.get("hour") or DEFAULT_HOUR, bare_is_evening=False) or datetime.time(19)

    def votes(self, state):
        """{weekday: [user ids]} for the days someone picked."""
        found = {}
        for name, users in (state.get("votes") or {}).items():
            day = days.weekday(name)
            if day is not None and users:
                found[day] = users
        return found

    def done(self, state):
        """Weekdays that already have their event."""
        return {d for d in map(days.weekday, map(str, state.get("events_created") or [])) if d is not None}

    def content(self, guild):
        state = self.state(guild)
        votes, done = self.votes(state), self.done(state)
        lines = [f"**{state.get('title') or state.get('poll_title_default') or DEFAULT_TITLE}**",
                 f"Qual dia fica melhor? Início às {self.hour(state):%H:%M}. Clique de novo para tirar o voto."]
        deadline = read_deadline(state.get("deadline"))
        if state.get("closed"):
            lines.append("Enquete encerrada.")
        elif deadline:
            lines.append(f"Encerra <t:{int(deadline.timestamp())}:R>.")
        for i, label in enumerate(days.LABELS):
            users = votes.get(i, [])
            if users or i in done:
                who = ", ".join(f"<@{u}>" for u in users)
                lines.append(f"{label}: {len(users)}/{VOTES_NEEDED} votes{' ✅ evento criado' if i in done else ''} {who}".rstrip())
        return "\n".join(lines)

    async def usual_events(self, guild):
        """Weekdays in the next seven days that already have an event with the usual name."""
        name = (self.state(guild).get("event_name") or DEFAULT_EVENT).lower()
        now = self.bot.now()
        return sorted({
            event.start_time.astimezone(now.tzinfo).weekday() for event in guild.scheduled_events
            if event.name.lower() == name and now <= event.start_time <= now + datetime.timedelta(days=7)
            and event.status in (discord.EventStatus.scheduled, discord.EventStatus.active)})

    async def post(self, guild, channel, deadline_hours=24, hour=None, title=None):
        """Open a poll in place of the previous one."""
        state = self.state(guild)
        if self.is_open(guild):
            await self.close(guild, announce=False)
        deadline = self.bot.now() + datetime.timedelta(hours=deadline_hours) if deadline_hours else None
        state.update(channel_id=channel.id, votes={}, closed=False, title=title,
                     events_created=[days.LABELS[d] for d in await self.usual_events(guild)],
                     hour=f"{hour:%H:%M}" if hour else DEFAULT_HOUR, deadline=deadline and deadline.isoformat())
        message = await channel.send(self.content(guild), view=PollView(self, self.done(state)))
        state["message_id"] = message.id
        self.bot.state.save()
        return message

    async def refresh(self, guild):
        state = self.state(guild)
        channel = guild.get_channel_or_thread(int(state.get("channel_id") or 0))
        if channel and state.get("message_id"):
            view = None if state.get("closed") else PollView(self, self.done(state))
            try:
                await channel.get_partial_message(int(state["message_id"])).edit(content=self.content(guild), view=view)
            except discord.HTTPException as e:
                log.warning("Could not update the poll: %s", e)

    async def vote(self, interaction, day):
        guild, user = interaction.guild, interaction.user
        state = self.state(guild)
        if not self.is_open(guild) or int(state["message_id"]) != interaction.message.id:
            await interaction.response.send_message("Esta enquete já foi encerrada.", ephemeral=True)
            return
        votes = self.votes(state)
        users = votes.setdefault(day, [])
        if user.id in users:
            users.remove(user.id)
            said = f"Voto retirado: {days.LABELS[day]}."
        else:
            users.append(user.id)
            said = f"Voto registrado: {days.LABELS[day]}."
        state["votes"] = {days.LABELS[d]: u for d, u in sorted(votes.items()) if u}
        reached = len(users) >= VOTES_NEEDED and day not in self.done(state)
        if reached:   # before waiting on Discord, so that a fifth vote can't make a second event
            state["events_created"] = [*(state.get("events_created") or []), days.LABELS[day]]
        self.bot.state.save()
        await interaction.response.send_message(said, ephemeral=True)
        if reached:
            await self.make_event(guild, day)
        await self.refresh(guild)

    async def make_event(self, guild, day):
        """The one-hour event for a chosen weekday, announced in the poll's channel."""
        state = self.state(guild)
        start = next_date(day, self.hour(state), self.bot.now())
        channel = guild.get_channel_or_thread(int(state.get("channel_id") or 0))
        try:
            event = await self.bot.create_event(guild, state.get("event_name") or DEFAULT_EVENT, start)
        except discord.HTTPException as e:
            state["events_created"] = [n for n in state["events_created"] if days.weekday(n) != day]
            self.bot.state.save()
            log.error("Could not create the event: %s", e)
            if channel:
                await channel.send(f"{days.LABELS[day]} venceu, mas não consegui criar o evento: {e.text or e}")
            return
        self.bot.state.save()
        if channel:
            fallback = f"{days.LABELS[day]} às {start:%H:%M}. O evento foi criado. A presença é obrigatória."
            line = await self.bot.in_her_words(
                "Announce this game night to the server in Brazilian Portuguese, in one or two sentences. Name the day and the time.",
                f"{days.LABELS[day]}, {start:%d/%m}, {start:%H:%M}. {len(self.votes(state).get(day, []))} votes.", fallback)
            await channel.send(f"{line}\n{event.url}")

    async def close(self, guild, announce=True):
        state = self.state(guild)
        state["closed"] = True
        self.bot.state.save()
        votes = {d: u for d, u in self.votes(state).items() if d not in self.done(state)}
        if announce and votes:
            now, hour = self.bot.now(), self.hour(state)
            best = max(votes, key=lambda d: (len(votes[d]), -next_date(d, hour, now).timestamp()))
            state["events_created"] = [*(state.get("events_created") or []), days.LABELS[best]]
            await self.make_event(guild, best)
        elif announce and not self.done(state):
            channel = guild.get_channel_or_thread(int(state.get("channel_id") or 0))
            if channel:
                await channel.send(await self.bot.in_her_words(
                    "Say this to the server in Brazilian Portuguese, in one sentence.",
                    "The poll for a game night day closed without a single vote.",
                    "A enquete terminou sem nenhum voto. Previsível."))
        await self.refresh(guild)

    async def tick(self, guild):
        """Every half minute: close what is due and post the weekly poll."""
        state, now = self.state(guild), self.bot.now()
        deadline = read_deadline(state.get("deadline"))
        if self.is_open(guild) and deadline and deadline <= now:
            await self.close(guild)
        today = now.date().isoformat()
        if (state.get("weekly") and now.weekday() == WEEKLY_DAY and now.hour == WEEKLY_HOUR
                and state.get("last_weekly") != today):
            channel = guild.get_channel(int(state.get("poll_channel_id") or 0))
            if channel:
                state["last_weekly"] = today
                await self.post(guild, channel, deadline_hours=None)   # open until next week
