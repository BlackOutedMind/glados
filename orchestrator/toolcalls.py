"""Rescues tool calls that the model wrote out as text.

Small models sometimes answer add_todo{item: "milk"} in words instead of making
the call, often followed by a claim that it's done. The caller would show that and
do nothing. Every caller's chat passes through here, so this turns such text into
a real call and drops the claim. For Ollama's /api/chat only.
"""

import json
import re

STRING = re.compile(r'<\|"\|>(.*?)<\|"\|>|"((?:[^"\\]|\\.)*)"|\'((?:[^\'\\]|\\.)*)\'', re.DOTALL)
WRAPPING = re.compile(r"^(?:[\s`]|<\|?tool_(?:code|call)\|?>|tool_code\b|json\b|call:|print\()*")
LONGEST_WRAPPING = 40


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


def _known(names):
    """Every way she may write a tool's name. Home Assistant's are like script__play, and she drops the prefix."""
    short = [n.rpartition("__")[2] for n in names]
    return {**{s: n for s, n in zip(short, names) if short.count(s) == 1}, **{n: n for n in names}}


def _pattern(known):
    return "|".join(map(re.escape, sorted(known, key=len, reverse=True)))


def parse(content, names):
    """[(name, arguments)] for the calls the text begins with."""
    known = _known(names)
    start = WRAPPING.match(content).end()
    if content[start:start + 1] == "{":
        try:
            found, _ = json.JSONDecoder().raw_decode(content, start)
        except ValueError:
            return []
        arguments = found.get("arguments", found.get("parameters")) or {}
        return [(known[found["name"]], arguments)] if found.get("name") in known and isinstance(arguments, dict) else []
    text, strings = _hide_strings(content[start:])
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
        calls.append((known[match[1]], arguments))
        text = text[end + 1:]
    return calls


def undecided(content, names):
    """Whether this beginning of an answer could still turn out to be a written call."""
    known, rest = _known(names), content[WRAPPING.match(content).end():]
    if not rest:
        return len(content) < LONGEST_WRAPPING
    if rest[0] == "{" or re.match(rf"(?:{_pattern(known)})\s*(?:$|[({{])", rest):
        return True
    return len(rest) < LONGEST_WRAPPING and any(o.startswith(rest) for o in [*known, "<tool_code>", "<|tool_call>", "tool_code", "call:"])


def as_message(calls):
    return {"role": "assistant", "content": "",
            "tool_calls": [{"function": {"index": i, "name": n, "arguments": a}} for i, (n, a) in enumerate(calls)]}


def tool_names(body):
    """The tools a request offers."""
    return [t["function"]["name"] for t in body.get("tools") or []
            if isinstance(t, dict) and isinstance(t.get("function"), dict) and t["function"].get("name")]


def fix_whole(answer, names):
    """The same for an answer that came in one piece."""
    message = answer.get("message") or {}
    calls = [] if message.get("tool_calls") else parse(message.get("content") or "", names)
    return {**answer, "message": as_message(calls)} if calls else answer


async def fix_stream(lines, names):
    """Pass an answer on piece by piece, holding back only what may be a written call."""
    held, text, deciding = [], "", True
    async for line in lines:
        if not line.strip():
            continue
        if not deciding:
            yield line
            continue
        piece = json.loads(line)
        message = piece.get("message") or {}
        text += message.get("content") or ""
        held.append(line)
        if message.get("tool_calls") or piece.get("error"):
            deciding = False
        elif piece.get("done"):
            calls = parse(text, names)
            if calls:
                yield json.dumps({**piece, "message": as_message(calls), "done": False}).encode() + b"\n"
                held = [json.dumps({**piece, "message": {"role": "assistant", "content": ""}}).encode() + b"\n"]
            deciding = False
        elif text and not undecided(text, names):
            deciding = False
        if not deciding:
            for line in held:
                yield line
            held = []
    for line in held:   # the answer was cut off
        yield line
