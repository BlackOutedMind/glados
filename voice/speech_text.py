"""Turn a chat reply into text the GLaDOS voice can read. Standard library only."""

import re
import unicodedata

MAX_CHARS = 300  # one pass of the voice model; longer sentences are cut at a comma or space

SYMBOLS = {
    "°C": " degrees Celsius",
    "°F": " degrees Fahrenheit",
    "°": " degrees",
    "%": " percent",
    "&": " and ",
    "+": " plus ",
    "=": " equals ",
    "@": " at ",
    "€": " euros ",
}

# Words the model gets wrong as written.
SAY = {
    "GLaDOS": "Glad oss",
    "homelab": "home lab",
    "Jellyfin": "Jelly fin",
}


# A tool call the model wrote out as text instead of making it.
TOOL_TEXT = re.compile(r"<\|?tool_call|^\s*\{\s*\"(name|function|tool)\"\s*:|^\s*\w+_\w+\s*[({].*[)}]\s*$", re.MULTILINE)
TOOL_TEXT_SPOKEN = "I seem to have recited machine code at you. Nothing actually happened. Ask me again."

# *sighs* or (laughs) standing alone between sentences. "*really* bad" is emphasis and stays.
STAGE_DIRECTION = re.compile(
    r"(?:^|(?<=[.!?])\s+)(?:\*[a-z][^*\n]{0,39}\*|\([a-z][^()\n]{0,39}\)|\[[a-z][^\[\]\n]{0,39}\])(?=\s*(?:$|[A-Z\"]))",
    re.MULTILINE,
)


def clean(text):
    """Drop markdown, links and emoji, and spell out symbols the model skips."""
    if TOOL_TEXT.search(text):
        return TOOL_TEXT_SPOKEN
    text = re.sub(r"```.*?(```|\Z)", " ", text, flags=re.DOTALL)        # code isn't for reading out
    text = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", text)               # [label](url)
    text = re.sub(r"https?://\S+?(?=[.,;:!?)]*(\s|$))", "a link", text)
    text = STAGE_DIRECTION.sub(" ", text)
    text = re.sub(r"^\s*(#{1,6}|[-*+>]|\d+[.)])\s+", "", text, flags=re.MULTILINE)
    text = re.sub(r"\b(\d{1,2}):(\d{2})\b", _clock, text)
    # Versions and addresses: 192.168.1.90, v2.0.1
    text = re.sub(r"\bv?(\d+(?:\.\d+){2,})\b", lambda m: m[1].replace(".", " dot "), text)
    for word, spoken in SAY.items():
        text = re.sub(rf"\b{word}\b", spoken, text, flags=re.IGNORECASE)
    for symbol, words in SYMBOLS.items():
        text = text.replace(symbol, words)
    text = re.sub(r"[*_`#|~<>\\{}^]", " ", text)
    text = text.translate(str.maketrans("“”‘’—–", "\"\"''--"))
    # The voice is English only: é becomes e, and what has no plain form is dropped.
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    text = re.sub(r"[ \t]+", " ", text)
    return re.sub(r" ([,.;:!?])", r"\1", text).strip()


def _clock(match):
    hour, minute = int(match[1]), int(match[2])
    if minute == 0:
        return f"{hour} o'clock" if 1 <= hour <= 12 else f"{hour} hundred"
    return f"{hour} oh {minute}" if minute < 10 else f"{hour} {minute}"


def sentences(text):
    """Split cleaned text into pieces to synthesize one after another."""
    pieces = []
    for part in re.split(r"(?<=[.!?])\s+|\n+", text):
        part = part.strip()
        while len(part) > MAX_CHARS:
            cut = max(part.rfind(", ", 0, MAX_CHARS), part.rfind("; ", 0, MAX_CHARS)) + 1
            cut = cut or part.rfind(" ", 0, MAX_CHARS)
            cut = cut if cut > 0 else MAX_CHARS
            pieces.append(part[:cut].strip())
            part = part[cut:].strip()
        if re.search(r"[A-Za-z0-9]", part):
            pieces.append(part)
    return pieces
