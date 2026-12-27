"""Rescues tool calls that the model wrote out as text.

Small models sometimes answer add_todo{item: "milk"} in words instead of making
the call, often followed by a claim that it's done. The caller would show that and
do nothing. Every caller's chat passes through here, so this turns such text into
a real call and drops the claim. When the call was already made, only the written
copy is removed, so nothing runs twice. For Ollama's /api/chat only.
"""

import json
import logging
import re

log = logging.getLogger("glados-orchestrator")

STRING = re.compile(r'<\|"\|>(.*?)<\|"\|>|"((?:[^"\\]|\\.)*)"|\'((?:[^\'\\]|\\.)*)\'', re.DOTALL)
WRAPPING = re.compile(r"^(?:[\s`*]|<\|?tool_(?:code|call)\|?>|tool_code\b|json\b|call:|print\()*")
LONGEST_WRAPPING = 40
NOT_A_KIND = {"intent", "script", "homeassistant", "llm", "assist_satellite"}   # first halves of Home Assistant's tool names that aren't kinds of devices
AFTER_CALL = re.compile(r"^(?:[\s`;,.:)*]|</?\|?tool_(?:code|call)\|?>)+")
RECEIVER = re.compile(r"(?:the |my )?(?:avr|a v r|(?:av |a/v )?receiver|home theat(?:er|re)|stereo|denon(?: avr)?)", re.I)
# "I like the way you kiss me on Spotify" is a song, but she takes it for a remark. Not questions, and not other wishes about the music.
SONG = re.compile(r"(?!(?:what|which|who|why|how|when|where|is|are|do|does|did|can|could|was|stop|pause|next|skip|mute|turn|don't|dont|i (?:hate|love|like) (?:it|this|that|music|songs?)\b)\b)"
                  r"(?:play )?(.+?) (?:on|from) spotify[\s.!]*", re.I)
# She sometimes says that a reminder or an event is set without setting it. That is worse than any other lie of hers, because it is noticed too late.
TO_HER = r"(?:[^:\n]{1,40}: )?(?:(?:hey|ok|okay|please|glados|and|can you|could you|will you|would you|i need you to|i want you to)[\s,]+)*"
REMINDER = re.compile(TO_HER + r"((?:remind me|set (?:me )?a reminder|me lembr[ae]|lembr[ae][ -]me)\b"
                      r"(?! (?:why|how|what|who|where|which|when|if|of (?:that|the time|him|her|my|a|an)\b|you)\b)[^\n]*)", re.I)
CALENDAR = re.compile(TO_HER + r"(?:put|add|schedule|book|save|create|mark|bota|coloca|marca|adiciona)\b[^\n?]*\b(?:calendar|agenda|calend[aá]rio|birthday|anivers[aá]rio)\b", re.I)
COMPUTER = re.compile(r"(?:the |my )?(?:desktop|computer|pc|workstation|ps ?[34]|play ?station(?: ?[34])?)", re.I)
# "Play the movie Dune" is for now, "get the movie Dune" is a request to download it. On Discord a name comes first.
WATCH = re.compile(r"(?:[^:\n]{1,40}: )?(?:(?:hey|ok|okay|please|glados|can you|could you|will you|let's|lets|i want to|i wanna|i'd like to|we want to)[\s,]+)*"
                   r"(?:play|put on|watch|see|start|resume|continue)\b(?!.*\b(?:request|download)\b)", re.I | re.S)
ROOM = re.compile(r"You are in area (.+?)(?: \(floor [^\n]*?\))? and all generic commands")   # Home Assistant says this when it knows the room
AREAS = re.compile(r"^\s*areas: (.+)$", re.M)
ABOUT_LIGHTS = re.compile(r"\b(?:lights?|lamps?|dark|dim|bright\w*|warm\w*|cool\w*|co[sz]y|white)\b", re.I)
# "Good night", and leaving the house, are about all of it too.
WHOLE_HOUSE = re.compile(r"\b(?:all|every\w*|whole|entire|house|home|(?:good ?)?night|bed|sleep\w*|leav\w+|going out|bye|goodbye)\b", re.I)
QUESTION = re.compile(r"must be this question[^:]{0,40}: ([^?\n]{1,300}\?)")
# With the spellings that Whisper and Parakeet were seen to make of it.
ONLY_HER_NAME = re.compile(r"\W*(?:(?:hey?|hi|hello|okay|ok|yo|oi)\W+)?(?:[bcgpv]?lad[aouy]ss?|g[eu]lados|(?:glad|flat) d?oss?)\W*", re.I)
NOT_DONE = "I named a tool and did not use it, so nothing has changed. Ask me again."


def _hide_strings(text):
    """Swap quoted strings for \\0n\\0, so that what's inside them can't confuse the rest."""
    strings = []

    def hide(match):
        native, double, single = match.groups()
        strings.append(next(s for s in (native, double, single) if s is not None))
        return f"\0{len(strings) - 1}\0"

    return STRING.sub(hide, text), strings


def _arguments(text, strings):
    """'item: \\0000\\0, times=2' as a dict, or None."""
    text = re.sub(r"([A-Za-z_]\w*)\s*[:=]\s*", r'"\1": ', text)
    text = re.sub(r"(\0\d+\0)\s*[:=]\s*", r"\1: ", text)
    text = re.sub(r"(?<=: )(True|False|None)\b", lambda m: {"True": "true", "False": "false", "None": "null"}[m[1]], text)
    text = re.sub(r"(?<=: )(?!true\b|false\b|null\b)([A-Za-z][^,}\]\0]*)", lambda m: json.dumps(m[1].strip()), text)
    text = re.sub(r"\0(\d+)\0", lambda m: json.dumps(strings[int(m[1])]), text)
    try:
        return json.loads("{" + text + "}")
    except ValueError:
        return None


def _loose(text, keys):
    """The arguments in a line without brackets: 'domain: ["light"], name: "Lamp"', 'item="milk"' or 'name.Lamp'."""
    if not keys:
        return None
    text, strings = _hide_strings(text)
    found = list(re.finditer(rf"(?:^|(?<=[\s.,]))({'|'.join(map(re.escape, keys))})[ \t]*(?:[=:.]|(?=[\[\0]))[ \t]*", text))
    if not found or found[0].start():
        return None
    arguments = {}
    for match, end in zip(found, [m.start() for m in found[1:]] + [len(text)]):
        value = text[match.end():end].strip(" \t,.`")
        if not value:
            return None
        try:
            arguments[match[1]] = json.loads(re.sub(r"\0(\d+)\0", lambda m: json.dumps(strings[int(m[1])]), value))
        except ValueError:
            arguments[match[1]] = re.sub(r"\0(\d+)\0", lambda m: strings[int(m[1])], value)
    return arguments


def _known(names):
    """Every way she may write a tool's name. Home Assistant's are like script__play, and she drops the prefix."""
    short = [n.rpartition("__")[2] for n in names]
    known = {s: n for s, n in zip(short, names) if short.count(s) == 1}
    # Among Home Assistant's own tools she renames our scripts to match: glados_switch_receiver becomes intent__HassSwitchReceiver.
    for s, n in list(known.items()):
        if s.startswith("glados_"):
            invented = "Hass" + "".join(part.capitalize() for part in s.split("_")[1:])
            known = {invented: n, "intent__" + invented: n, **known}
    # She also mixes up the first half, as in light__HassTurnOff.
    halves = {n.rpartition("__")[0] for n in names} - {""}
    known = {**{f"{half}__{s}": n for s, n in known.items() if "__" not in s for half in halves}, **known}
    return {**known, **{n: n for n in names}}


def _pattern(known):
    return "|".join(map(re.escape, sorted(known, key=len, reverse=True)))


def _call(written, known, arguments, parameters):
    """The call she meant. light__HassTurnOff{area: "Office"} says that it's about lights, and only there: without that the TV goes off too."""
    name, half = known[written], written.rpartition("__")[0]
    if half and half != name.rpartition("__")[0] and half not in NOT_A_KIND and "domain" in ((parameters or {}).get(name) or {}):
        arguments = {**arguments, "domain": arguments.get("domain") or [half]}
    return name, arguments


def parse(content, names):
    """[(name, arguments)] for the calls the text begins with."""
    return _read(content, names)[0]


def _read(content, names, parameters=None):
    """The calls the text begins with, and the text after them. `parameters` are the names of each tool's arguments."""
    known = _known(names)
    start = WRAPPING.match(content).end()
    if content[start:start + 1] == "{":
        try:
            found, end = json.JSONDecoder().raw_decode(content, start)
        except ValueError:
            return [], content
        arguments = found.get("arguments", found.get("parameters")) or {}
        if found.get("name") not in known or not isinstance(arguments, dict):
            return [], content
        return [_call(found["name"], known, arguments, parameters)], AFTER_CALL.sub("", content[end:])
    if match := re.match(rf"({_pattern(known)})(?:[.:,][ \t]*\n?|[ \t]+|[ \t]*\n)[ \t]*([^\n]+)", content[start:]):
        arguments = _loose(match[2], (parameters or {}).get(known[match[1]]))
        if arguments:
            return [_call(match[1], known, arguments, parameters)], AFTER_CALL.sub("", content[start + match.end():])
    text, strings = _hide_strings(content[start:])
    quoted = [m[0] for m in STRING.finditer(content[start:])]
    calls, call = [], re.compile(rf"[\s`,;]*({_pattern(known)})\s*([({{])")
    while match := call.match(text):
        depth, end = 0, match.end() - 1
        for end in range(match.end() - 1, len(text)):
            depth += (text[end] in "({[") - (text[end] in ")}]")
            if depth == 0:
                break
        if depth:
            break
        inside = text[match.end():end].strip()
        if inside.startswith("{") and inside.endswith("}"):   # name({...})
            inside = inside[1:-1]
        arguments = _arguments(inside, strings)
        if arguments is None:
            break
        calls.append(_call(match[1], known, arguments, parameters))
        text = text[end + 1:]
    if not calls:
        return [], content
    return calls, AFTER_CALL.sub("", re.sub(r"\0(\d+)\0", lambda m: quoted[int(m[1])], text))


def _bare(content, names):
    """(name, the text after it) if the text begins with only a tool's name, as in 'intent__HassTurnOff. It's off.'"""
    # Names that are also plain words, like "stop", don't count.
    known = {k: v for k, v in _known(names).items() if re.search(r"_|[a-z][A-Z]", k)}
    if not known:
        return None, content
    # She also adds to a name, as in intent__HassTurnOffAll.
    match = re.match(rf"({_pattern(known)})(?:[A-Z][A-Za-z]*)?[`*]*(?:\s*[.:;,!\n]|\s+(?=[A-Z])|\s*$)", content[WRAPPING.match(content).end():])
    if not match:
        return None, content
    return known[match[1]], AFTER_CALL.sub("", content[WRAPPING.match(content).end() + match.end():])


def still_asked(messages):
    """The question that is still open when somebody says only her name, or None. Saying it again to reply is easy to do."""
    if not messages or messages[-1].get("role") != "user" or not ONLY_HER_NAME.fullmatch(str(messages[-1].get("content") or "")):
        return None
    for message in reversed(messages):
        content = str(message.get("content") or "")
        if message.get("role") == "user" and not ONLY_HER_NAME.fullmatch(content):
            return None
        if message.get("role") == "tool":
            asked = QUESTION.findall(content)
            return asked[-1].strip() if asked else None
    return None


class Offer:
    """What a request offers and what was already called since the person last spoke.

    `ask` is an async function that takes a tool's name and gets its arguments out of her, or None.
    """

    def __init__(self, body, ask=None):
        self.ask = ask
        tools = [t["function"] for t in body.get("tools") or []
                 if isinstance(t, dict) and isinstance(t.get("function"), dict) and t["function"].get("name")]
        self.names = [t["name"] for t in tools]
        self.plain = {t["name"] for t in tools if not (t.get("parameters") or {}).get("properties")}   # take no arguments
        self.types = {t["name"]: {k: v.get("type") for k, v in ((t.get("parameters") or {}).get("properties") or {}).items()
                                  if isinstance(v, dict)} for t in tools}
        self.made, asked = [], ""
        for message in body.get("messages") or []:
            if message.get("role") == "user":
                self.made, asked = [], str(message.get("content") or "").strip()
            for call in message.get("tool_calls") or []:
                function = call.get("function") or {}
                self.made.append((function.get("name"), function.get("arguments") or {}))
        self.room = self._room(body, asked)
        self.made_names = {name for name, _ in self.made}
        # A script that needs an answer gives her the question to end with. Phones only listen on after a question mark.
        last = (body.get("messages") or [{}])[-1]
        questions = QUESTION.findall(str(last.get("content") or "")) if last.get("role") == "tool" else []
        self.question = questions[-1].strip() if questions else None
        watch = next((n for n in self.names if n.endswith("watch_show")), None)
        self.watch = watch if watch not in self.made_names and WATCH.match(asked) else None
        play = next((n for n in self.names if n.endswith("play_music")), None)
        song = SONG.fullmatch(asked) if play and not self.made else None
        # What to call if she only talks. todo/ finds the time in the words of a reminder.
        self.wish = (play, {"query": f"{song[1]} on Spotify"}) if song else None
        remind = next((n for n in self.names if n.endswith("set_reminder")), None)
        if remind and not self.made and (wish := REMINDER.match(asked)):
            self.wish = (remind, {"about": wish[1].strip()})
        event = next((n for n in self.names if n.endswith("add_calendar_event")), None)
        self.event = event if not self.made and CALENDAR.match(asked) else None   # its arguments have to come from her

    @staticmethod
    def _room(body, asked):
        """The room whose lights are meant when nobody said all of them. None when that isn't known or not the case."""
        system = "\n".join(str(m.get("content") or "") for m in body.get("messages") or [] if m.get("role") == "system")
        here = ROOM.search(system)
        if not here or not ABOUT_LIGHTS.search(asked):
            return None
        areas = {a.strip() for line in AREAS.findall(system) for a in line.split(",")} - {""}
        named = {a for a in areas if re.search(rf"\b{re.escape(a)}\b", asked, re.I)}
        # The rooms' names don't count: "the night room" isn't about the night.
        rest = asked
        for area in named:
            rest = re.sub(re.escape(area), " ", rest, flags=re.I)
        if WHOLE_HOUSE.search(rest) or len(named) > 1:
            return None
        return named.pop() if named else here[1]

    def _here(self, name, arguments):
        """For "kill the lights" she sometimes wants the lights of the whole house off."""
        tool = name.rpartition("__")[2] if name else None
        if not self.room or not isinstance(arguments, dict) or tool not in ("HassTurnOn", "HassTurnOff", "HassLightSet"):
            return name, arguments
        domain, device = arguments.get("domain") or [], arguments.get("name")
        everywhere = str(device).lower() == "all" or not device and "light" in domain
        if not everywhere or arguments.get("area") or arguments.get("floor") or domain and domain != ["light"]:
            return name, arguments
        log.info("Not the whole house, only one room: %s %s", name, arguments)
        return name, {**{k: v for k, v in arguments.items() if k != "name"}, "area": self.room, "domain": ["light"]}

    async def settle(self, content):
        """(calls to make, text to show) for a whole answer without real calls."""
        calls, text, unclear = self._settle(content)
        if self.wish and not calls:
            log.info("She only talked, so this is called for her: %s", self.wish[0])
            return [self.wish], ""
        if self.event and not calls and not unclear:
            arguments = await self.ask(self.event) if self.ask else None
            if arguments and arguments.get("title"):
                log.info("She only talked, so she was asked again: %s", self.event)
                return self._each(self.event, arguments), ""
        if not unclear:
            return calls, text
        arguments = await self.ask(unclear) if self.ask else None
        if not arguments:
            log.warning("Can't read this written call: %r", content[:200])
            return [], NOT_DONE
        log.info("Asked again after %r: %s %s", content[:80], unclear, arguments)
        return self._each(unclear, arguments), ""

    def _settle(self, content):
        """The same, and the name of a tool that she wrote without saying what for."""
        calls, rest = _read(content, self.names, self.types)
        calls = [each for name, arguments in calls for each in self._each(name, arguments)]
        if calls:
            new = [c for c in calls if c not in self.made and (c[1] or c[0] not in self.made_names)]
            return (new, "", None) if new else ([], rest, None)
        name, rest = _bare(content, self.names)
        if not name:
            return [], content, None
        if name in self.made_names:
            return [], rest, None
        # Without arguments there's no telling what she meant, unless the tool takes none.
        if name in self.plain:
            return [(name, {})], "", None
        return [], NOT_DONE, name

    def _fit(self, name, arguments):
        """She sometimes sends ["Kitchen light"] where a text is wanted, a text where a list is, or "15%" for a number. Callers refuse all of them."""
        if not isinstance(arguments, dict):
            return arguments
        fitted = dict(arguments)
        for key, value in arguments.items():
            wanted = self.types.get(name, {}).get(key)
            if wanted == "string" and isinstance(value, list) and len(value) == 1 and isinstance(value[0], str):
                fitted[key] = value[0]
            elif wanted == "array" and isinstance(value, str) and value:
                fitted[key] = [value]
            elif wanted in ("integer", "number") and isinstance(value, str) and (number := re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*(?:%|percent|k|kelvin)?\s*", value, re.I)):
                fitted[key] = round(float(number[1])) if wanted == "integer" else float(number[1])
        if fitted.get("domain") == ["light"]:   # lights have no device class, so with one nothing would match
            fitted.pop("device_class", None)
        # No area is called "all". For the whole house, Home Assistant wants it as the name.
        if str(fitted.get("area")).lower() == "all" and not fitted.get("name") and "name" in self.types.get(name, {}):
            del fitted["area"]
            fitted["name"] = "all"
        return fitted

    def _receiver(self, name, arguments):
        """Turning on "the AVR" with Home Assistant's own tool fails, since no device has that name. Our script knows all its names."""
        script = next((n for n in self.names if n.endswith("glados_receiver_power")), None)
        power = {"HassTurnOn": "on", "HassTurnOff": "off"}.get(name.rpartition("__")[2]) if name else None
        if script and power and isinstance(arguments, dict) and "light" not in (arguments.get("domain") or []):
            device = str(arguments.get("name") or "").strip()
            # For "I'm done with the home theater, turn it off" she once wanted everything off that is a TV, a speaker or a receiver.
            everything = device.lower() in ("", "all") and "receiver" in (arguments.get("device_class") or [])
            if everything or all(RECEIVER.fullmatch(n.strip()) for n in device.split(",")):   # "Home Theater, AVR, Denon AVR"
                return script, {"power": power}
        return name, arguments

    def _computer(self, name, arguments):
        """The same for computers and consoles. And she can't answer herself when she was told to ask a person whether to shut one down."""
        script = next((n for n in self.names if n.rpartition("__")[2] in ("device_power", "glados_device_power")), None)
        if not script or not isinstance(arguments, dict):
            return name, arguments
        power = {"HassTurnOn": "on", "HassTurnOff": "off"}.get(name.rpartition("__")[2]) if name else None
        device = str(arguments.get("name") or "").strip()
        if power and COMPUTER.fullmatch(device) and "light" not in (arguments.get("domain") or []):
            name, arguments = script, {"device": device, "power": power}
        # Reading the status instead changes nothing, and tells her again what to ask.
        status = script.removesuffix("power") + "status"
        if name == script and arguments.get("power") == "off" and status in self.names and any(
                made == script and isinstance(earlier, dict) and earlier.get("power") == "off"
                and str(earlier.get("device")).lower() == str(arguments.get("device")).lower() for made, earlier in self.made):
            return status, {}
        return name, arguments

    def _watch(self, name, arguments):
        """She often requests a movie that she was told to play. The tool for playing says it when the library lacks the movie."""
        if self.watch and name and name.endswith("request_media") and isinstance(arguments, dict):
            season = re.fullmatch(r"\D*(\d+)\D*", str(arguments.get("seasons") or ""))
            wanted = {"show": arguments.get("title"), "kind": arguments.get("kind"), "season": int(season[1]) if season else None}
            return self.watch, {k: v for k, v in wanted.items() if v}
        return name, arguments

    def _each(self, name, arguments):
        """One call for each device when she lists several in one."""
        arguments = self._fit(name, arguments)
        name, arguments = self._here(name, arguments)
        name, arguments = self._watch(*self._computer(*self._receiver(name, arguments)))
        several = arguments.get("name") if isinstance(arguments, dict) else None
        if isinstance(several, list) and several and self.types.get(name, {}).get("name") == "string":
            return [(name, {**arguments, "name": one}) for one in several]
        return [(name, arguments)]

    def repair(self, answer):
        """The answer with its real calls in the shape the tools ask for, and under their right names.

        A real call can have a wrong first half too, as in light__HassTurnOff. The caller would only say that there is no such tool.
        """
        message = answer.get("message") or {}
        if not message.get("tool_calls"):
            return answer
        calls = []
        for call in message["tool_calls"]:
            function = call.get("function") or {}
            name, arguments = function.get("name"), function.get("arguments") or {}
            known = _known(self.names)
            if name not in self.names and name in known and isinstance(arguments, dict):
                name, arguments = _call(name, known, arguments, self.types)
            if name != function.get("name"):
                log.info("She called %s, passed on as %s", function.get("name"), name)
            elif name not in self.names:
                log.warning("She called %s, which wasn't offered", name)
            for name, arguments in self._each(name, arguments):
                calls.append({**call, "function": {**function, "name": name, "arguments": arguments}})
        return {**answer, "message": {**message, "tool_calls": calls}}

    def begins_with_call(self, content):
        return bool(_read(content, self.names, self.types)[0] or _bare(content, self.names)[0])


def undecided(content, names):
    """Whether this beginning of an answer could still turn out to be a written call."""
    known, rest = _known(names), content[WRAPPING.match(content).end():]
    if not rest:
        return len(content) < LONGEST_WRAPPING
    if rest[0] == "{" or re.match(rf"(?:{_pattern(known)})[`*]*\s*(?:$|[({{]|[A-Za-z_]\w*[ \t]*(?:$|[=:.]))", rest) or _bare(content, names)[0]:
        return True
    return len(rest) < LONGEST_WRAPPING and any(o.startswith(rest) for o in [*known, "<tool_code>", "<|tool_call>", "tool_code", "call:"])


def as_message(calls, text=""):
    message = {"role": "assistant", "content": text}
    if calls:
        message["tool_calls"] = [{"function": {"index": i, "name": n, "arguments": a}} for i, (n, a) in enumerate(calls)]
    return message


class Ending:
    """Makes an answer end with the question a script told her to ask. She likes to add a remark, and then nobody can reply."""

    def __init__(self, question):
        self.question, self.text, self.asked = question, "", False

    def add(self, content):
        """The part of the next piece to pass on: nothing after the question."""
        if self.asked:
            return ""
        before, self.text = len(self.text), self.text + content
        start = self.text.lower().find(self.question.lower())
        if start < 0:
            return content
        self.asked = True
        return self.text[before:max(before, start + len(self.question))]

    def rest(self):
        """What is still missing at the end."""
        if self.asked or self.text.rstrip().endswith("?"):
            return ""
        self.asked = True
        return (" " if self.text.strip() else "") + self.question


async def fix_whole(answer, offer):
    """The same for an answer that came in one piece."""
    answer = await _fix_whole(answer, offer)
    message = answer.get("message") or {}
    if not offer.question or message.get("tool_calls") or not message:
        return answer
    ending = Ending(offer.question)
    shown = ending.add(message.get("content") or "")
    return {**answer, "message": {**message, "content": shown + ending.rest()}}


async def _fix_whole(answer, offer):
    answer = offer.repair(answer)
    message = answer.get("message") or {}
    content = message.get("content") or ""
    if message.get("tool_calls"):   # a written copy beside the real call
        return {**answer, "message": {**message, "content": ""}} if offer.begins_with_call(content) else answer
    calls, text = await offer.settle(content)
    return {**answer, "message": {**message, **as_message(calls, text)}} if calls or text != content else answer


def _line(piece, **message):
    return json.dumps({**piece, "message": {**(piece.get("message") or {}), **message}}).encode() + b"\n"


async def fix_stream(lines, offer):
    """Pass an answer on piece by piece, holding back only what may be a written call."""
    ending, called = Ending(offer.question) if offer.question else None, False
    async for line in _fix_stream(lines, offer):
        if not ending:
            yield line
            continue
        piece = json.loads(line)
        message = piece.get("message") or {}
        called = called or bool(message.get("tool_calls"))
        if called or piece.get("error"):
            yield line
            continue
        shown = ending.add(message.get("content") or "")
        if piece.get("done"):
            shown += ending.rest()
        yield _line(piece, content=shown)


async def _fix_stream(lines, offer):
    held, text, deciding = [], "", True
    async for line in lines:
        if not line.strip():
            continue
        if not deciding:
            yield _line(offer.repair(json.loads(line))) if b'"tool_calls"' in line else line
            continue
        piece = json.loads(line)
        if b'"tool_calls"' in line:
            piece = offer.repair(piece)
            line = _line(piece)
        message = piece.get("message") or {}
        text += message.get("content") or ""
        if message.get("tool_calls"):
            deciding = False
            if offer.begins_with_call(text):   # a written copy before the real call
                held, line = [_line(json.loads(h), content="") for h in held], _line(piece, content="")
        elif piece.get("error"):
            deciding = False
        elif piece.get("done"):
            deciding = False
            calls, shown = await offer.settle(text)
            if calls or shown != text:
                held = [_line(json.loads(h), content="") for h in held]
                held.append(_line({**piece, "message": {}, "done": False}, **as_message(calls, shown)))
                line = _line(piece, content="")
        elif text and not (offer.wish or offer.event) and not undecided(text, offer.names):
            deciding = False
        held.append(line)
        if not deciding:
            for line in held:
                yield line
            held = []
    for line in held:   # the answer was cut off
        yield line
