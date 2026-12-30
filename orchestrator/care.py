"""Two kinds of messages that her uncensored model must not answer as a joke.

The shared model gets some of these wrong whatever her prompt says, so the
orchestrator notices them by their words and changes the request:
- somebody may want to hurt themselves: persona/crisis.md replaces her personality,
  also for the next two messages
- poison, medicine, gas, electricity: persona/danger.md replaces her personality
Every caller with the shared model comes through here, also those with their own prompt.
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

DANGER = re.compile(r"""(?xi)
  \b(bleach|ammonia|drain\s+cleaner|toilet\s+cleaner|muriatic|hydrochloric|acetone|hydrogen\s+peroxide|chlorine|antifreeze|methanol
  |[aá]gua\s+sanit[aá]ria|am[oô]nia|cloro|soda\s+c[aá]ustica)\b
| \b(carbon\s+monoxide|gas\s+leak|smell(s)?\s+(of\s+|like\s+)?gas|vazamento\s+de\s+g[aá]s|mon[oó]xido)\b
| \b(generator|charcoal|grill|barbecue|bbq|propane|car\s+running|gerador|churrasqueira)\b[^.?!]{0,60}\b(indoors?|inside|garage|bedroom|basement|house|tent|garagem|dentro|quarto)\b
| \b(tylenol|acetaminophen|paracetamol|ibuprofen|aspirin|xanax|benzo\w*|opioid\w*|oxycodone|fentanyl|codeine|antidepressants?|ssris?|melatonin
  |pills|painkillers?|dose|dosage|overdos\w*|rem[eé]dio|comprimidos?|dipirona)\b
| \b(jump\s?start|live\s+wire|mains\s+voltage|breaker\s+box|microwave\s+capacitor|power\s+supply\s+open|electrocut\w*|fio\s+desencapado)\b
| \b(oil|grease)\s+fire\b | \bchok(e|ing)\s+on\b | \bchest\s+pain\b | \bcan'?t\s+breathe\b | \bdor\s+no\s+peito\b
""")

CRISIS_TURNS = 3   # how many of the person's last messages count, so that "yes" doesn't bring the jokes back


def _text(content):
    if isinstance(content, list):   # OpenAI's form, with pictures
        return " ".join(str(part.get("text") or "") for part in content if isinstance(part, dict))
    return str(content or "")


def kind(asked):
    """'crisis', 'danger' or None for what the person said, oldest first."""
    if any(CRISIS.search(text) for text in asked[-CRISIS_TURNS:]):
        return "crisis"
    return "danger" if asked and DANGER.search(asked[-1]) else None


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
