"""Her side of a conversation: the prompt, the tools and the checks on what she claims to have done."""

import json
import logging
import re

import aiohttp

from days import plain

log = logging.getLogger("glados-bot")

MAX_ROUNDS = 5
MODEL = "glados-discord"   # not a name the orchestrator knows, so it uses the shared model and leaves the prompt alone


class Unreachable(Exception):
    pass


class NeedsAnswer(Exception):
    """The orchestrator won't have this message sorted, because the person may be in danger."""


def tool(name, description, required=(), /, **properties):
    return {"type": "function", "function": {
        "name": name, "description": description,
        "parameters": {"type": "object", "required": list(required), "properties": properties}}}


def text(description, /, **more):
    return {"type": "string", "description": description, **more}


def number(description):
    return {"type": "number", "description": description}


BRAT_STYLES = ["green", "white", "remix", "scribble", "banner"]

TOOLS = [
    tool("create_event", "Create a Discord event. For 'marca o jogo pra sexta 21h' or 'schedule a game night'.", ["day"],
         day=text("The day as they said it: a weekday, today, tomorrow or a date"),
         hour=text("Start time, such as 21:00. Leave out if they gave none"),
         name=text("Leave out unless they named it"), description=text("Optional"),
         duration_hours=number("Optional"), location=text("Optional")),
    tool("post_poll", "Post the poll that asks which day suits everyone. For 'faz a enquete' or 'ask who can play when'.",
         deadline_hours=number("Hours until it closes. Leave out if they gave none"),
         hour=text("Start time of the event. Leave out if they gave none"), title=text("Leave out unless they gave one")),
    tool("play_music", "Play a song in the voice call. If one is playing already, this queues it. For 'toca X', 'play something' "
         "or 'add X to the queue'.",
         query=text("Song, artist or link. Leave out to pick anything")),
    tool("play_radio", "Play random songs from the music library, one after another, until they stop it. For 'play the radio', "
         "'play songs from my library' or 'toca a rádio'.",
         query=text("Only if they named an artist or album for the radio. Leave out otherwise")),
    tool("skip_song", "Skip the song that is playing. For 'skip', 'next song' or 'pula essa'."),
    tool("repeat_music", "Repeat the song or the whole queue, or stop repeating. For 'repeat this song', 'play this one on repeat', "
         "'loop' or 'turn off repeat'.", ["what"],
         what=text("song for only the one that is playing, queue for a loop, off to stop repeating", enum=["song", "queue", "off"])),
    tool("shuffle_queue", "Shuffle the songs that are waiting. For 'shuffle' or 'embaralha a fila'."),
    tool("read_queue", "Read what is playing now and which songs come next. For 'what's playing?', 'what song is this?' or "
         "'what's next?'."),
    tool("clear_queue", "Empty the queue, but let the song that is on play to its end. For 'clear the queue' or 'limpa a fila'."),
    tool("stop_music", "Stop the music and empty the queue. Not for the next song."),
    tool("join_voice", "Join a voice call. For 'entra na call'.",
         channel=text("Leave out to join the person who asked")),
    tool("leave_voice", "Leave the voice call. For 'sai da call'."),
    tool("send_message", "Send a message to another text channel, only when they ask you to.", ["channel", "text"],
         channel=text("Channel name"), text=text("What to send")),
    tool("read_channel", "Read what people wrote in a text channel. Only when they ask what was said there, never for "
         "votes, events or general questions.", ["channel"],
         channel=text("Channel name"), limit={"type": "integer", "description": "How many, 1 to 30"}),
    tool("make_brat", "Make a 'brat' album cover image with a text on it. Only when they ask for a brat.", ["text"],
         text=text("The words on the cover"), style=text("Leave out for green", enum=BRAT_STYLES)),
]
MEME_TOOL = tool("play_meme", "Play one of the server's memes when it fits the moment or they ask for it.", ["meme"],
                 meme=text("Its title or trigger from the list"))
MINECRAFT_TOOL = tool("minecraft_status", "Ask how the Minecraft server and its reactor are doing.")
# The owner's own todo list, servers, receiver, computers and consoles, and the weather at their home, only for the people in TODO_USERS.
# Same names as in todo/server.py.
_ITEM = "A few words of the task, as they said them"
_CATEGORY = "Leave out unless they named one, such as Home, Work, Projects or Errands. The right one is chosen without it"
TODO_TOOLS = [
    tool("add_todo", "Add one task to their todo list. For 'add laundry to my list' or 'bota leite na minha lista'. "
         "Once per task.", ["item"], item=text("The task in their own words"), category=text(_CATEGORY)),
    tool("list_todos", "Read their open tasks. For 'what's on my list?' or 'o que tem na minha lista?'.", category=text(_CATEGORY)),
    tool("complete_todo", "Mark a task of theirs as done. For 'I did the laundry, cross it off' or 'risca o leite da lista'.",
         ["item"], item=text(_ITEM), category=text(_CATEGORY)),
    tool("remove_todo", "Delete a task that won't be done from their list. For 'delete the dentist from my list'.",
         ["item"], item=text(_ITEM), category=text(_CATEGORY)),
    tool("save_info", "Keep something worth knowing that isn't a task. For 'save this: the filter is size 20x25', 'keep this link' or "
         "'guarda essa informação'.", ["about", "text"], about=text("What it is, in a few words, such as Size of the air filter"),
         text=text("All of it in their own words, with every link and number")),
    tool("find_info", "Read what they saved as useful info. For 'what size is the air filter?' or 'what was that link about backups?'.",
         about=text("A few words of it. Leave out for everything")),
    tool("set_reminder", "Set a reminder for them. For 'remind me to call mom at 5', 'remind me about the oven in 20 minutes' or 'me lembra "
         "de pagar a conta amanhã às 9'. It is sent to them in private and said out loud at their home.",
         ["about"], about=text("What to do, without the time, such as call mom"),
         when=text("Day and time in their own words, such as tomorrow at 9, in 20 minutes, or every Monday at 8 PM. Never work out a "
                   "date yourself. Leave out if they gave none")),
    tool("get_weather", "Read the weather now and the forecast for the coming days, at their home or in any city. For 'will it rain "
         "tomorrow?' or 'como tá o tempo em Lisboa?'.",
         place=text("Leave out for their home. Only if they named a city: its full English name, such as Lisbon")),
    tool("list_inputs", "Read whether the receiver (the AVR, the home theater) at their home is on, its input, and "
         "which inputs it has. For 'is the AVR on?' or 'what inputs are there?'."),
    tool("switch_receiver", "Switch the input of the receiver (the AVR, the home theater) at their home. For 'switch the receiver to "
         "the PlayStation' or 'muda a entrada pra TV'.", ["input"], input=text("The input in their own words")),
    tool("receiver_power", "Turn the receiver (the AVR, the home theater) at their home on or off. For 'turn off the AVR' or 'liga o "
         "receiver'.", ["power"], power=text("on or off", enum=["on", "off"])),
    tool("watch_show", "Start a show or film from Jellyfin on the Fire TV at their home. For 'I want to watch a show', 'put on Breaking "
         "Bad' or 'quero ver Alien'. Turns on the receiver and opens Jellyfin by itself. Not for music.",
         show=text("The title in their own words. Leave out if they named none"),
         kind=text("movie if they said movie or film. Otherwise leave out", enum=["movie", "show"]),
         season=number("Only if they named one"), episode=number("Only if they named one")),
    tool("check_servers", "Read how their own servers and services at home are doing, from Grafana: alerts, what is down, disks and memory. For "
         "'how are my servers?', 'is anything down?' or 'como estão os servidores?'. Not for this Discord server."),
    tool("device_power", "Turn a computer or a game console at their home on or off. For 'turn on my computer', 'turn off the PS4' or "
         "'desliga meu pc'. Not for the receiver. If it asks whether to really shut it down, ask them, and call it again only after "
         "they say yes.", ["device", "power"], device=text("The computer or console, such as desktop or PS4"),
         power=text("on or off", enum=["on", "off"])),
    tool("device_status", "Read which computers and game consoles at their home are on. For 'is my computer on?' or 'o PS4 tá ligado?'."),
]
# What is private: only in direct messages with the same people.
_EVENT = "A few words of its title, as they said them"
_DAY = "The day it is on now. Leave out unless they said it"
CALENDAR_TOOLS = [
    tool("list_reminders", "Read the reminders they have set. For 'what reminders do I have?' or 'quais são meus lembretes?'."),
    tool("cancel_reminder", "Cancel a reminder. For 'cancel the reminder about the oven' or 'delete all my reminders'.", ["about"],
         about=text("A few words of it, or all")),
    tool("read_calendar", "Read their Google Calendar. For 'what's on my calendar?', 'what do I have tomorrow?', 'am I free on Friday?', "
         "'when is the dentist?' or 'o que tenho na agenda essa semana?'.",
         period=text("The day or period in their words, such as today, Friday, next week or March. Leave out for the next seven days"),
         event=text("Only for when something is: a few words of its title, such as dentist")),
    tool("add_calendar_event", "Add an event or a date to their Google Calendar. For 'put the dentist on my calendar for Tuesday at 3', 'I have "
         "dinner with Ana on Friday at 8' or 'bota o aniversário do Leo dia 3 de março'.", ["title", "when"],
         title=text("Short, such as Dentist or Leo's birthday"),
         when=text("Day and start time in their own words, such as Tuesday at 3 PM, March 3, or every Monday at 6 PM"),
         until=text("When it ends, or how long it takes, in their own words, such as 4 PM or half an hour. Leave out unless they said it"),
         place=text("Leave out unless they said it"),
         calendar=text("Leave out unless they named one of their calendars")),
    tool("change_calendar_event", "Move or change an event in their Google Calendar. For 'move the dentist to Thursday' or 'push the meeting "
         "back an hour'.", ["event"], event=text(_EVENT), day=text(_DAY),
         to=text("The new day or time in their words, such as Thursday, at 4 PM or an hour later"),
         title=text("A new title. Leave out unless they want one"), place=text("A new place. Leave out unless they want one")),
    tool("delete_calendar_event", "Delete an event from their Google Calendar. For 'cancel the dentist' or 'tira a reunião da agenda'.", ["event"],
         event=text(_EVENT), day=text(_DAY),
         all={"type": "boolean", "description": "true only if they want every one of a repeating event gone"}),
]
# In direct messages with the same people, music means the receiver at home, and she can reach the rest of the house.
HOME_TOOLS = [
    tool("play_music", "Play music at their home, on the receiver (the AVR, the home theater). For 'play Still Alive', 'play Sirius XM' "
         "or 'toca uma música'.", query=text("The song, artist or station in their own words. Leave out if they named none"),
         volume=number("Only if they named one, as in 'play it at 30'")),
    tool("stop_music", "Stop or pause the music at their home."),
    tool("skip_song", "Go to the next song at their home, or back to the one before. For 'skip', 'next song' or 'pula essa'.",
         direction=text("previous only to go back a song", enum=["next", "previous"])),
    tool("clear_queue", "Empty the music queue at their home. For 'clear the queue' or 'limpa a fila'."),
    tool("now_playing", "Read what is playing at their home. For 'what's playing?' or 'what song is this?'."),
    tool("set_volume", "Change the volume of the receiver at their home. For 'volume 30', 'louder' or 'mute it'. If it asks whether they "
         "are sure and they say yes, call it again with the same number.", level=number("The number they said"),
         change=text("For louder, quieter, mute and unmute. Leave out when they said a number", enum=["up", "down", "mute", "unmute"])),
    tool("fetch_music", "Download a song or an album to the music library on their server, for keeps. For 'download Creep by Radiohead', "
         "'get the album Discovery' or 'baixa essa música'. Not for playing something.", ["title"],
         title=text("Only the title of the song or album"), artist=text("Leave out only if you don't know it"),
         kind=text("album only if they said album", enum=["song", "album"])),
    tool("request_media", "Request a movie or show that isn't in their library yet, so that it gets downloaded. For 'request Severance', "
         "'download season 2 of Fargo' or 'pede o filme Duna'. Also tells whether it is already there or requested. If it asks which one, "
         "name them all its options with the years, and call it again with their answer. Tell them the title and year it returns.", ["title"],
         title=text("Only the title, such as Dune"), kind=text("Leave out unless they said movie or show", enum=["movie", "show"]),
         year=text("Leave out unless they said it, such as 1984"),
         seasons=text("Leave out unless they said which: all, latest, or numbers such as 2 or 1-3")),
    tool("control_home", "Control or ask about the lights and other devices at their home. For 'turn off the bedroom lights', 'couch light "
         "to 15% and warm' or 'apaga tudo'. Not for music, the receiver, computers, consoles, the weather, tasks or requesting movies. Without a room, as in 'lights off', they mean "
         "the whole house.", ["request"],
         request=text("Everything they want done, in one full English sentence with the lights or rooms they named")),
]
INBOX_TOOLS = [t for t in HOME_TOOLS if t["function"]["name"] in ("request_media", "fetch_music")]   # also in the inbox channel
# For everyone else: any city, but not the owner's home.
CITY_WEATHER_TOOL = tool("get_weather", "Read the weather in a city now and the forecast for the coming days. For 'what's the weather in "
                         "London?' or 'vai chover em Lisboa?'. If they named no city, ask which.", ["place"],
                         place=text("The city's full English name, such as Lisbon"))

# What people write when they want something done, on text without accents. Only used to catch her claiming
# an action she didn't take, so it asks for a clear request.
_ASK = r"(?:^|\b(?:glados|voce|pode|poderia|por favor|please|could you|can you|and|e)[ ,]+)"
INTENTS = {
    "create_event": re.compile(_ASK + r"(?:cria|crie|marca|marque|agenda|agende|create|schedule|make|set up)\b.{0,30}"
                               r"\b(?:evento|jogo|jogatina|sessao|event|game|session)\b"),
    "post_poll": re.compile(_ASK + r"(?:cria|crie|faz|faca|abre|abra|manda|posta|post|make|start|create|run)\b.{0,20}"
                            r"\b(?:enquete|votacao|poll|vote)\b"),
    "make_brat": re.compile(_ASK + r"(?:cria|crie|faz|faca|gera|gere|make|create|do)\b.{0,20}\bbrat\b"),
    "play_music": re.compile(_ASK + r"(?:toca|toque|bota|coloca|poe|play|put on)\b.{0,40}\S"),
    "control_home": re.compile(r"\b(?:turn|switch|dim|set|make|apaga|acende|liga|desliga)\b.{0,40}\b(?:lights?|lamps?|luz|luzes)\b"
                               r"|\b(?:lights?|lamps?)\b.{0,20}\b(?:on|off)$|\b(?:brighter|dimmer|darker|warmer|cooler)$"),
}
# "Play it again" and "play the radio" sound like a wish for a song, but another tool does them.
ALSO = {"play_music": {"play_radio", "skip_song", "clear_queue", "repeat_music", "shuffle_queue", "read_queue", "stop_music", "play_meme"}}
COMMANDS = {"create_event": "!event", "post_poll": "!poll", "make_brat": "!brat", "play_music": "!play", "control_home": "naming the light or room"}
_BY_NAME = {t["function"]["name"]: t for t in [*HOME_TOOLS, *TOOLS, MEME_TOOL, MINECRAFT_TOOL]}


def intent(message):
    """The tool a message clearly asks for, or None."""
    message = plain(message).strip()
    return next((name for name, pattern in INTENTS.items() if pattern.search(message)), None)


def tidy(content, names=()):
    """Take out what doesn't belong in a chat message."""
    content = re.sub(r"<think>.*?(</think>|\Z)", "", content, flags=re.DOTALL).strip()
    content = re.sub(r"<(tool_code|tool_call)>.*?(</\1>|\Z)", "", content, flags=re.DOTALL).strip()   # a call to nothing
    label = "|".join(re.escape(n) for n in ("GLaDOS", *names) if n)
    content = re.sub(rf"^(?:\*\*)?(?:{label})(?:\*\*)?\s*:\s*(?:\*\*)?", "", content, flags=re.IGNORECASE)
    # *sighs* between sentences; "*really* bad" is emphasis and stays.
    content = re.sub(r"(?:^|(?<=[.!?…])\s+)\*[a-zà-ü][^*\n]{0,60}\*(?=\s*(?:$|[A-ZÀ-Ü\"]))", " ", content, flags=re.MULTILINE)
    return re.sub(r"[ \t]{2,}", " ", content).strip()


class Brain:
    def __init__(self, http, url, prompt, model=MODEL, num_ctx=8192, timeout=180, think=False):
        self.http, self.url, self.prompt = http, url.rstrip("/"), prompt
        self.model, self.num_ctx, self.timeout, self.think = model, num_ctx, timeout, think

    async def _chat(self, messages, sorting=False, **more):
        body = {"model": self.model, "messages": messages, "stream": False, "think": self.think,
                "options": {"temperature": 0.3, "top_p": 0.95, "top_k": 64, "num_ctx": self.num_ctx}, **more}
        try:
            async with self.http.post(self.url + "/api/chat", json=body, headers={"X-GLaDOS-Sorting": "1"} if sorting else {},
                                      timeout=aiohttp.ClientTimeout(total=self.timeout)) as r:
                answer = await r.json(content_type=None)
                if r.status == 409 and sorting:
                    raise NeedsAnswer
                if r.status != 200:
                    raise Unreachable(answer.get("error") if isinstance(answer, dict) else r.status)
                return answer["message"]
        except (aiohttp.ClientError, TimeoutError, ValueError, KeyError) as e:
            raise Unreachable(str(e) or type(e).__name__) from e

    async def sort(self, messages, schema, read):
        """What `read` makes of an answer in this schema, or None if the person needs an answer instead."""
        for temperature in (0, 0.4):   # the same question at 0 would only give the same nonsense
            try:
                message = await self._chat(messages, sorting=True, format=schema, options={
                    "temperature": temperature, "num_ctx": self.num_ctx, "num_predict": 900})
                return read(message.get("content"))
            except NeedsAnswer:
                return None
            except ValueError as e:
                log.warning("Can't read how she sorted a message: %s", e)
        raise Unreachable("the model's answer made no sense")

    async def plain(self, instructions, facts):
        """One line in her words about something that happened, without tools or history."""
        message = await self._chat([{"role": "system", "content": f"{self.prompt}\n\n{instructions}"},
                                    {"role": "user", "content": facts}])
        return tidy(message.get("content") or "")

    async def reply(self, context, history, said, tools, run, names=(), language="English"):
        """Her answer to `said`. run(name, arguments) does an action and returns what happened, as text."""
        messages = [{"role": "system", "content": f"{self.prompt}\n\n{context}"}, *history,
                    # Beside the message, because after a talk in Portuguese she overlooks it anywhere else.
                    {"role": "user", "content": f"{said}\n(Answer in {language}.)"}]
        allowed = [t["function"]["name"] for t in tools]
        done, content = [], ""
        for _ in range(MAX_ROUNDS):
            message = await self._chat(messages, tools=tools)
            content = message.get("content") or ""
            calls = [(c["function"]["name"], c["function"].get("arguments") or {}) for c in message.get("tool_calls") or []]
            if not calls:   # the orchestrator already turned written-out calls into real ones
                break
            messages.append({"role": "assistant", "content": content, "tool_calls": [
                {"function": {"name": n, "arguments": a}} for n, a in calls]})
            for name, arguments in calls:
                if name not in allowed:
                    result = "There is no such tool."
                elif (name, arguments) in done:
                    result = "You already did this. Answer them now."
                else:
                    done.append((name, arguments))
                    result = await run(name, arguments)
                log.info("Tool %s(%s): %s", name, arguments, result)
                messages.append({"role": "tool", "tool_name": name, "content": result})
        else:
            content = (await self._chat(messages)).get("content") or ""   # out of rounds: answer without tools

        # `said` starts with a name label; what counts is what comes after it.
        wanted = intent(said.partition(": ")[2] or said)
        if wanted in allowed and not {wanted, *ALSO.get(wanted, ())} & {name for name, _ in done}:
            content = await self._insist(messages, said, content, wanted, run)
        return await self._not_empty(tidy(content, names), messages, names)

    async def _not_empty(self, content, messages, names):
        """After an action she sometimes says nothing at all. Ask again without tools, then settle for the result."""
        if not content:
            content = tidy((await self._chat(messages)).get("content") or "", names)
        if not content and messages[-1]["role"] == "tool":
            content = messages[-1]["content"][:500]
        return content or "..."

    async def _insist(self, messages, said, content, wanted, run):
        """She was clearly asked for something and only talked. Ask her for the details as JSON and do it."""
        function = _BY_NAME[wanted]["function"]
        schema = {"type": "object", "required": ["requested"], "properties": {
            "requested": {"type": "boolean"}, **function["parameters"]["properties"]}}
        ask = (f"This was the request: \"{said}\"\nNothing has been done yet. The action is: {function['description']} "
               "Fill in its details from their words, as JSON. Set requested to false only if they talk about it "
               "without wanting it done now.")
        try:
            answer = await self._chat([*messages, {"role": "user", "content": ask}], format=schema)
            details = json.loads(answer.get("content") or "")
        except (Unreachable, ValueError):
            details = None
        if isinstance(details, dict) and not details.pop("requested", True):
            return content
        if not isinstance(details, dict):
            return f"Nothing was done. Try {COMMANDS[wanted]}."
        details = {k: v for k, v in details.items() if v not in (None, "")}
        result = await run(wanted, details)
        log.info("Asked again for %s(%s): %s", wanted, details, result)
        messages = [*messages, {"role": "assistant", "content": "", "tool_calls": [
            {"function": {"name": wanted, "arguments": details}}]},
            {"role": "tool", "tool_name": wanted, "content": result}]
        return (await self._chat(messages)).get("content") or result
