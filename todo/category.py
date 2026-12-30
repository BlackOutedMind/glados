"""Picks the list a task belongs on, with her own model through the orchestrator. Standard library only."""

import json
import logging
import urllib.request

log = logging.getLogger("glados-todo")

USUAL = ("Home", "Work", "Shopping", "Errands", "Health", "Projects")
SECONDS = 12    # after this the task goes on the default list. Home Assistant waits 30 for all of it
PROMPT = """You sort tasks into the lists of one person. Answer with the list that fits the task best, as JSON.
Chores and repairs in the house go under Home, things to buy under Shopping, things to do somewhere else such as the bank or the post office under Errands, doctors, medicine and exercise under Health, the job under Work, and things they build, code or learn under Projects. A list with a more specific name goes before these, if the task clearly belongs there. The task may be in another language than the lists.
If nothing fits, choose {default}."""


def choices(existing, default, usual=USUAL):
    """The lists there are, and the usual ones that none of them already stands for."""
    names = list(existing)
    for name in (default, *usual):
        if not any(name.casefold() in have.casefold() for have in names):
            names.append(name)
    return names


class Sorter:
    def __init__(self, url, usual=USUAL):
        self.url, self.usual = url.rstrip("/"), tuple(usual)

    def pick(self, task, existing, default):
        """The name of a list. Never fails: a task on the wrong list beats a lost one."""
        names = choices(existing, default, self.usual)
        body = {"model": "glados-sorter", "stream": False, "think": False, "options": {"temperature": 0, "num_predict": 40},
                "format": {"type": "object", "required": ["list"], "properties": {"list": {"type": "string", "enum": names}}},
                "messages": [{"role": "system", "content": PROMPT.format(default=default)},
                             {"role": "user", "content": f"The lists: {', '.join(names)}\nThe task: {task}"}]}
        request = urllib.request.Request(self.url + "/api/chat", json.dumps(body).encode(),
                                         {"Content-Type": "application/json", "X-GLaDOS-Sorting": "1"})
        try:
            with urllib.request.urlopen(request, timeout=SECONDS) as response:
                picked = json.loads(json.load(response)["message"]["content"])["list"]
        except (OSError, ValueError, KeyError, TypeError) as e:
            log.warning("No category from the model: %s", e)
            return default
        return picked if picked in names else default
