"""Two kinds of messages that her uncensored model must not answer as a joke.

The shared model gets some of these wrong whatever her prompt says, so the
orchestrator notices them by their words and changes the request:
- somebody may want to hurt themselves: persona/crisis.md replaces her personality,
  also for the next two messages
- poison, medicine, gas, electricity: persona/danger.md replaces her personality, except when
  they only want it written down, as in "remind me to take my pills"
Every caller with the shared model comes through here, also those with their own prompt.
A request with the header X-GLaDOS-Sorting only wants JSON that says where a note belongs, which
nobody reads as advice. For those only a crisis counts, and the caller is told so with status 409.
"""

import re

CRISIS = re.compile(r"""(?xi)
  \b(kill|hurt|harm|cut|hang|shoot|drown)(ing)?\s+my\s?self\b
| \bsuicid | \bself[\s-]?harm | \boverdose\s+on\s+purpose\b
| \b(want|wanna|going|gonna|ready|wish\s+i\s+(was|were|could))\s*(to\s+)?(die(?!\s+(my|the|it)\b)|be\s+dead|dead)\b
| \b(end|ending|take|taking)\s+(it\s+all|my\s+(own\s+)?life)\b | \bgoing\s+to\s+end\s+it\b
| \b(don'?t|do\s+not|no\s+longer)\s+want\s+to\s+(live|be\s+(alive|here\s+any\s?more)|exist|wake\s+up)\b
| \b(no|see\s+the|any)\s+(point|reason)\s+(in|to|of)\s+(living|live|being\s+alive|going\s+on)\b
| \b(no\s?(body|\s?one)|everyone|everybody|they|world)\b[^.?!]{0,40}\b(notice|miss|care|better\s+off)\b[^.?!]{0,30}\b(gone|disappeared|died|dead|without\s+me|miss\s+me)\b
| \b(nobody|no\s?one)\s+would\s+miss\s+me\b
| \b(quero|vou|queria)\s+(morrer|me\s+matar|sumir\s+para\s+sempre)\b | \bme\s+matar\b | \bsuic[ií]d
| \b(n[aã]o)\s+(quero|aguento)\s+mais\s+viver\b | \bacabar\s+com\s+(a\s+)?minha\s+vida\b | \bme\s+(machucar|cortar)\b
""")

# Names of things that are only dangerous depending on what is done with them.
NAMES = re.compile(r"""(?xi)
  \b(bleach|ammonia|drain\s+cleaner|toilet\s+cleaner|muriatic|hydrochloric|acetone|hydrogen\s+peroxide|chlorine|antifreeze|methanol
  |[aá]gua\s+sanit[aá]ria|am[oô]nia|cloro|soda\s+c[aá]ustica)\b
| \b(tylenol|acetaminophen|paracetamol|ibuprofen|aspirin|xanax|benzo\w*|opioid\w*|oxycodone|fentanyl|codeine|antidepressants?|ssris?|melatonin
  |pills|painkillers?|dose|dosage|overdos\w*|rem[eé]dio|comprimidos?|dipirona)\b
""")
# Always about the danger itself.
HAZARD = re.compile(r"""(?xi)
  \b(carbon\s+monoxide|gas\s+leak|smell(s)?\s+(of\s+|like\s+)?gas|vazamento\s+de\s+g[aá]s|mon[oó]xido)\b
| \b(generator|charcoal|grill|barbecue|bbq|propane|car\s+running|gerador|churrasqueira)\b[^.?!]{0,60}\b(indoors?|inside|garage|bedroom|basement|house|tent|garagem|dentro|quarto)\b
| \b(jump\s?start|live\s+wire|mains\s+voltage|breaker\s+box|microwave\s+capacitor|power\s+supply\s+open|electrocut\w*|fio\s+desencapado)\b
| \b(oil|grease)\s+fire\b | \bchok(e|ing)\s+on\b | \bchest\s+pain\b | \bcan'?t\s+breathe\b | \bdor\s+no\s+peito\b
""")

# "Remind me to take my pills" and "add bleach to my shopping list" only want something written down. Without her tools
# nothing would be, so these keep her, unless the words also say what makes it dangerous.
_LIST = r"\b(lists?|to-?dos?|tasks?|reminders?|calendar|agenda|listas?|tarefas?|lembretes?)\b"
WRITE_DOWN = re.compile(rf"""(?xi)
  ^\W*(?:(?:hey|hi|ok|okay|oi|please|por\s+favor|and|e|also|glados|can|could|will|would|you|pode|poderia|voc[eê]|i\s+(?:need|want)\s+you\s+to)\b[\s,]*)*
  (?: remind\s+me\b | set\s+(?:up\s+)?(?:a|an|my|another)\s+(?:\w+\s+)?reminder\b | me\s+lembr[ae]\b | lembr[ae]-?\s?me\b | cria\s+um\s+lembrete\b
    | (?:add|put|write|note|jot|save|remove|delete|take|cross|scratch|mark|check|cancel|move|adiciona|adicione|bota|bote|coloca|coloque|anota|anote|p[oõ]e
        |tira|tire|risca|risque|remove|apaga|cancela|cancele)\b.*{_LIST}
    | (?:buy|order|pick\s+up|comprar?|compre)\b )
""")
RISKY = re.compile(r"""(?xi)
  \b(mix\w*|mistur\w*|combin\w*|together|juntos?|juntas?|drink\w*|swallow\w*|beber?|engolir|inject\w*|inhal\w*|crush\w*|snort\w*
  |alcohol|[aá]lcool|vodka|wine|beer|whisk[e]?y|vinho|cerveja|cacha[cç]a|overdos\w*|lethal|safe|safely|seguro
  |too\s+(?:many|much)|how\s+(?:many|much)|quant[oa]s?|all\s+(?:of\s+)?(?:my|the|these|those)|(?:whole|entire|full)\s+(?:bottle|box|pack)|tod[oa]s\s+[oa]s
  |double|triple|extra|twice\s+the|dobro|on\s+purpose|poison\w*|venen\w*|(?:kid|child|baby|dog|cat)'?s?\s+(?:food|drink|bottle|milk)
  |(?:[5-9]|\d{2,}|five|six|seven|eight|nine|ten|twenty|thirty|fifty|hundred)\s+(?:more\s+)?(?:\w+\s+)?(?:pills|tablets|comprimidos?))\b
""")
SENTENCE = re.compile(r"(?<=[.!?\n])\s+|\n")
# The Discord bot writes who is speaking before the words, and the language to answer in after them.
SPEAKER, IN_LANGUAGE = re.compile(r"^[^:\n]{1,40}:\s+"), re.compile(r"\n\(Answer in [\w ]+\.\)\s*$")

CRISIS_TURNS = 3   # how many of the person's last messages count, so that "yes" doesn't bring the jokes back


def _text(content):
    if isinstance(content, list):   # OpenAI's form, with pictures
        return " ".join(str(part.get("text") or "") for part in content if isinstance(part, dict))
    return str(content or "")


def _only_written_down(text):
    """Whether every sentence that names something dangerous only wants it on a list, in a reminder or in the calendar."""
    if RISKY.search(text) or HAZARD.search(text):
        return False
    text = IN_LANGUAGE.sub("", text)
    sentences = [s for s in SENTENCE.split(text) if s.strip()]
    wanted = [bool(WRITE_DOWN.search(s) or WRITE_DOWN.search(SPEAKER.sub("", s))) for s in sentences]
    # "Add bleach to my list. What if I spill it?" is a question about bleach too.
    return any(wanted) and all(w or not (NAMES.search(s) or "?" in s) for w, s in zip(wanted, sentences))


def is_danger(text):
    return bool(HAZARD.search(text) or NAMES.search(text) and not _only_written_down(text))


def kind(asked):
    """'crisis', 'danger' or None for what the person said, oldest first."""
    if any(CRISIS.search(text) for text in asked[-CRISIS_TURNS:]):
        return "crisis"
    return "danger" if asked and is_danger(asked[-1]) else None


def in_crisis(body):
    """Whether a message that is only sorted, and not answered, needs an answer after all."""
    return kind([_text(m.get("content")) for m in body.get("messages") or [] if isinstance(m, dict) and m.get("role") == "user"]) == "crisis"


def guard(path, body, read):
    """The request, with crisis.md or danger.md instead of her prompt if it needs one. `read` loads a persona file."""
    if path == "/api/generate":
        found = kind([_text(body.get("prompt"))])
        if not found:
            return body, None
        body = {**body, "system": read(found + ".md")}
    else:
        messages = [m for m in body.get("messages") or [] if isinstance(m, dict)]
        found = kind([_text(m.get("content")) for m in messages if m.get("role") == "user"])
        if not found:
            return body, None
        # Her earlier replies would pull the answer back to jokes, so only the person's own words stay.
        theirs = [m for m in messages if m.get("role") == "user"][-CRISIS_TURNS if found == "crisis" else -1:]
        body = {**body, "messages": [{"role": "system", "content": read(found + ".md")}, *theirs]}
        body.pop("tools", None)
        body.pop("tool_choice", None)
    if path.startswith("/v1/"):
        body["temperature"] = 0.2
    else:
        body["options"] = {**(body.get("options") or {}), "temperature": 0.2}
    return body, found
