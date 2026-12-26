#!/usr/bin/env python3
"""GLaDOS's todo list, weather, receiver, shows, computers, consoles, server overview and media requests: a small HTTP service, mostly in front of Home Assistant.

Open WebUI reads /openapi.json and offers the actions to her as tools; the
Discord bot calls the same ones. Every category is a list in Home Assistant, so
its app, dashboards and voice assistant show the same tasks. The forecast and the
receiver, computers and consoles go through the scripts in homeassistant/packages/
that the voice assistant uses too. How the servers are doing comes from Grafana, see
overview.py, and movies and shows are requested in Jellyseerr, see jellyseerr.py.

Needs TODO_TOKEN, HA_URL and HA_TOKEN, GRAFANA_URL and GRAFANA_TOKEN for the overview, and JELLYSEERR_URL
and JELLYSEERR_KEY for requests. Python 3.11+, standard library only.
  server.py                   run the service
  server.py import TODO.md    copy the open tasks of a markdown list into Home Assistant
"""

import hmac
import json
import os
import re
import sys
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import watch
from jellyseerr import Jellyseerr
from overview import Servers

DONE = "Done"
MAX_TEXT = 200
HEADING = re.compile(r"^##\s+(.+?)\s*#*\s*$")
ITEM = re.compile(r"^[-*+] \[([ xX])\]\s+(.*?)\s*$")


COMPUTER = re.compile(r"\b(computers?|pc|desktop|workstation|ps ?[345]|play ?station)\b", re.I)


class Problem(Exception):
    """Something the user has to clear up. Its text goes back to the model."""


def tidy(value, name):
    if not isinstance(value, str) or not value.strip():
        raise Problem(f"No {name} was given.")
    value = " ".join(value.split())
    if len(value) > MAX_TEXT:
        raise Problem(f"The {name} is too long.")
    return value


def words(text):
    return " ".join(re.findall(r"\w+", text.casefold()))


FILLER = {"the", "a", "an", "my", "i", "to", "and", "some", "did", "done", "finished", "have", "ve", "just", "task",
          "o", "os", "as", "eu", "ja", "já", "minha", "meu", "e"}


def stems(text):
    """The words that matter, without English and Portuguese endings: 'cleaned the machines' is 'Clean machine'."""
    return {re.sub(r"(ing|ed|es|s|e|ar|er|ir|ei|ou|ado)$", "", w) if len(w) > 3 else w for w in words(text).split() if w not in FILLER}


class HomeAssistant:
    """Its REST API. Every failure is an OSError."""

    def __init__(self, url, token):
        self.url, self.token = url.rstrip("/"), token

    def call(self, path, body=None, timeout=15):
        request = urllib.request.Request(
            self.url + path, None if body is None else json.dumps(body).encode(),
            {"Authorization": f"Bearer {self.token}", "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                return json.load(response)
        except ValueError as e:
            raise OSError(f"{path}: not JSON: {e}") from e

    def lists(self):
        """{name: entity id} of the lists that can be used now."""
        return {s["attributes"].get("friendly_name") or s["entity_id"]: s["entity_id"] for s in self.call("/api/states")
                if s["entity_id"].startswith("todo.") and s["state"] != "unavailable"}

    def items(self, entity_ids):
        """{entity id: items}, finished ones too."""
        if not entity_ids:
            return {}
        answer = self.call("/api/services/todo/get_items?return_response",
                           {"entity_id": list(entity_ids), "status": ["needs_action", "completed"]})
        return {entity: found["items"] for entity, found in answer["service_response"].items()}

    def act(self, action, entity_id, **data):
        self.call(f"/api/services/todo/{action}", {"entity_id": entity_id, **data})

    def script(self, name, timeout=15, **fields):
        """Run a script of homeassistant/packages/ and return its message."""
        answer = self.call(f"/api/services/script/{name}?return_response", fields, timeout)
        try:
            return answer["service_response"]["message"]
        except (KeyError, TypeError) as e:
            raise OSError(f"The {name} script returned no message") from e

    def agent(self):
        """The voice assistant's conversation agent: hers, or the only one besides Home Assistant's own."""
        if named := os.environ.get("HA_AGENT"):
            return named
        found = {s["entity_id"]: f"{s['entity_id']} {s['attributes'].get('friendly_name')}".casefold() for s in self.call("/api/states")
                 if s["entity_id"].startswith("conversation.") and s["entity_id"] != "conversation.home_assistant"}
        hers = [entity for entity, names in found.items() if "glados" in names] or list(found)
        if len(hers) != 1:
            raise Problem("Nothing was changed. It isn't clear which assistant in Home Assistant is hers: set HA_AGENT in todo/.env.")
        return hers[0]

    def converse(self, words, conversation):
        """Say something to her voice assistant, which can use whatever is exposed to Assist. Returns its answer."""
        answer = self.call("/api/conversation/process", {"text": words, "language": "en", "agent_id": self.agent(),
                                                         "conversation_id": conversation}, timeout=100)
        try:
            return answer["response"]["speech"]["plain"]["speech"]
        except (KeyError, TypeError) as e:
            raise OSError("The voice assistant gave no answer") from e

    def create_list(self, name):
        """A new Local To-do list. Returns its entity id."""
        try:
            flow = self.call("/api/config/config_entries/flow", {"handler": "local_todo"})
            made = self.call(f"/api/config/config_entries/flow/{flow['flow_id']}", {"todo_list_name": name})
        except urllib.error.HTTPError as e:
            if e.code not in (401, 403):
                raise
            raise Problem(f'There is no list called {name}, and I may not make one. Create it in Home Assistant first.') from e
        if made.get("type") != "create_entry":
            raise OSError(f"Home Assistant did not create the list {name}: {made.get('reason') or made.get('errors')}")
        for _ in range(20):
            if entity := self.lists().get(name):
                return entity
            time.sleep(0.25)
        raise OSError(f"The new list {name} did not appear")


class TodoList:
    def __init__(self, home, default_category="Home", servers=None, jellyseerr=None):
        self.home, self.default_category, self.servers, self.jellyseerr = home, default_category, servers, jellyseerr
        self.cinema = watch.Cinema(home, None)
        self.lock = threading.Lock()

    @staticmethod
    def match(lists, name):
        return next((n for n in lists if n.casefold() == name.casefold()), None)

    def read(self, category=None):
        """The lists, and the items of all of them or of one."""
        lists = self.home.lists()
        if category:
            asked = tidy(category, "category")
            category = self.match(lists, asked)
            if category is None:
                raise Problem(f'There is no category "{asked}". Categories: {", ".join(lists) or "none yet"}.')
        wanted = {category: lists[category]} if category else lists
        found = self.home.items(wanted.values())
        return [{"text": i["summary"], "id": i.get("uid") or i["summary"], "done": i.get("status") == "completed",
                 "category": name, "entity": entity}
                for name, entity in wanted.items() for i in found.get(entity, []) if i.get("summary")]

    @staticmethod
    def find(items, text):
        """The one item meant by text: the exact wording first, then any that contains it."""
        wanted = words(text)
        matches = [i for i in items if words(i["text"]) == wanted]
        if not matches and wanted:
            matches = [i for i in items if f" {wanted} " in f" {words(i['text'])} "]
        if not matches and stems(text):
            matches = [i for i in items if stems(text) <= stems(i["text"])]
        if not matches:
            raise Problem(f'Nothing on the list matches "{text}".')
        if len(matches) > 1:
            options = "; ".join(f"{i['text']} ({i['category']})" for i in matches[:10])
            raise Problem(f'"{text}" matches more than one item. Nothing was changed. Ask which one: {options}')
        return matches[0]

    # The actions. Each returns a sentence for the model.

    def add(self, item, category=None, description=None):
        item = tidy(item, "item")
        category = tidy(category, "category") if category else self.default_category
        category = category.lstrip("# ") or self.default_category
        if category.casefold() == DONE.casefold():
            raise Problem("Items can't be added to Done. Complete them instead.")
        with self.lock:
            lists = self.home.lists()
            category = self.match(lists, category) or category
            entity = lists.get(category)
            if entity is None:
                entity = self.home.create_list(category)
            elif any(not i["done"] and words(i["text"]) == words(item) for i in self.read(category)):
                return f'"{item}" is already on the list under {category}.'
            self.home.act("add_item", entity, item=item, **({"description": description} if description else {}))
        return f'Added "{item}" under {category}.'

    def list(self, category=None):
        done = bool(category) and category.strip().casefold() == DONE.casefold()
        shown = [i for i in self.read(None if done else category) if i["done"] == done]
        if not shown:
            return f"Nothing under {category.strip()}." if category else "The todo list is empty."
        groups = {}
        for i in shown:
            groups.setdefault(DONE if done else i["category"], []).append(i["text"])
        return "\n".join(f"{name}: {'; '.join(texts)}" for name, texts in groups.items())

    def complete(self, item, category=None):
        with self.lock:
            found = self.find([i for i in self.read(category) if not i["done"]], tidy(item, "item"))
            self.home.act("update_item", found["entity"], item=found["id"], status="completed")
        return f'Marked "{found["text"]}" as done.'

    def remove(self, item, category=None):
        with self.lock:
            items = self.read(category)
            # An open task goes first: a finished one of the same name is only history.
            try:
                found = self.find([i for i in items if not i["done"]], tidy(item, "item"))
            except Problem as e:
                if "more than one" in str(e):
                    raise
                found = self.find(items, tidy(item, "item"))
            self.home.act("remove_item", found["entity"], item=found["id"])
        return f'Removed "{found["text"]}" from {found["category"]}.'

    def weather(self, place=None, away=False):
        """away: whoever asks may not know the weather at home, only elsewhere."""
        # A city takes two requests to Open-Meteo.
        return self.home.script("glados_weather", timeout=40, **({"place": tidy(place, "place")} if place else {}),
                                **({"away": True} if away else {}))

    def list_inputs(self):
        return self.home.script("glados_list_inputs")

    def switch_receiver(self, input):
        # A receiver that is off takes a while to start.
        return self.home.script("glados_switch_receiver", timeout=75, input=tidy(input, "input"))

    def receiver_power(self, power):
        return self.home.script("glados_receiver_power", timeout=75, power=tidy(power, "power"))

    def watch_show(self, show=None, kind=None, season=None, episode=None):
        try:
            return self.cinema.watch(show, season, episode, kind)
        except watch.NotFound as e:
            # Home Assistant only listens for the answer if hers ends with the question.
            ask = " The last words of your answer must be this question, with nothing after it: Should I request it?" if self.jellyseerr else ""
            raise Problem(str(e) + ask) from e
        except watch.Unclear as e:
            raise Problem(str(e)) from e

    def check_servers(self):
        if not self.servers:
            raise Problem("The server overview is not set up yet: todo/.env needs a GRAFANA_TOKEN. The state of the servers is unknown.")
        return self.servers.overview()

    def device_power(self, device, power):
        return self.home.script("glados_device_power", timeout=60, device=tidy(device, "device"), power=tidy(power, "power"))

    def device_status(self):
        return self.home.script("glados_device_status", timeout=30)

    def request_media(self, title, kind=None, year=None, seasons=None):
        if not self.jellyseerr:
            raise Problem("Requests aren't set up: JELLYSEERR_URL and JELLYSEERR_KEY are missing in todo/.env. Nothing was requested.")
        return self.jellyseerr.request(tidy(title, "title"), kind, year, seasons)

    def control_home(self, request, conversation=None):
        # device_power asks a person before it shuts a computer down. Between two of her, one could answer the other.
        if COMPUTER.search(request or "") and not re.search(r"\b(lamps?|lights?)\b", request, re.I):
            raise Problem("Nothing was changed. Computers and consoles go through device_power and device_status.")
        return self.home.converse(tidy(request, "request"), conversation or "glados-chat")


def read_markdown(text):
    """[(category, task, notes)] for the open tasks of a markdown list: ## headings and - [ ] items."""
    tasks, category, hidden, last = [], None, None, None
    for line in text.splitlines():
        # Comments and code blocks may hold example items.
        if hidden:
            hidden = None if hidden in line else hidden
        elif line.lstrip().startswith("<!--"):
            hidden = None if "-->" in line else "-->"
        elif line.startswith("```"):
            hidden = "```"
        elif heading := HEADING.match(line):
            category, last = heading[1], None
        elif item := ITEM.match(line):
            last = None
            if item[1] == " " and (category or "").casefold() != DONE.casefold():
                last = [category, item[2], []]
                tasks.append(last)
        elif last and line[:1] in (" ", "\t") and line.strip():
            last[2].append(line.strip())   # indented notes belong to the task above
        else:
            last = None
    return [(c, t, "\n".join(notes)) for c, t, notes in tasks]


def import_markdown(todos, path):
    """Copy the open tasks. Running it again adds nothing twice."""
    failed = 0
    for category, task, notes in read_markdown(Path(path).read_text(encoding="utf-8")):
        try:
            print(todos.add(task, category, notes), flush=True)
        except Problem as e:
            failed += 1
            print(f"NOT copied: {task}: {e}", flush=True)
    return failed


ITEM_PARAM = {"type": "string", "description": "The task in the user's own words, e.g. Laundry"}
CATEGORY_PARAM = {"type": "string",
                  "description": "Leave out unless the user named one, e.g. Home, Work, Projects, Errands"}
FIND_PARAM = {"type": "string", "description": "A few words of the task, as the user said them"}

# When to call them is spelled out in persona/todo.md as well.
ACTIONS = {
    "add_todo": ("add", 'Add one task to the user\'s todo list, for "add laundry to my list" or "put the bank on my'
                 ' list". Call it once per task: milk and eggs are two calls.',
                 {"item": ITEM_PARAM, "category": CATEGORY_PARAM}, ["item"]),
    "list_todos": ("list", 'Read the user\'s open tasks, for "what\'s on my list?", "read me my tasks" or "what do I'
                   ' still have to do?". With no category it reads all of them. Category Done reads the finished ones.',
                   {"category": CATEGORY_PARAM}, []),
    "complete_todo": ("complete", 'Mark a task as done, for "I did the laundry", "that\'s finished" or "cross it off".'
                      ' Saying they did a chore is enough, even if they don\'t mention the list.',
                      {"item": FIND_PARAM, "category": CATEGORY_PARAM}, ["item"]),
    "remove_todo": ("remove", 'Delete a task that won\'t be done, for "delete the dentist from my list".',
                    {"item": FIND_PARAM, "category": CATEGORY_PARAM}, ["item"]),
    "get_weather": ("weather", 'Read the weather now and the forecast for the coming days, at home or in any city, for "what\'s the'
                    ' weather?", "will it rain tomorrow?" or "what\'s the weather in San Francisco?".',
                    {"place": {"type": "string", "description": "Leave out for home. Only if the user named a city: its full English"
                               " name, e.g. London, or Paris, Texas"}}, []),
    "list_inputs": ("list_inputs", 'Read whether the receiver (the AVR, the home theater) is on, its input, and which inputs it has, for "is'
                    ' the AVR on?", "what inputs are there?" or "what is the receiver on?". Changes nothing.', {}, []),
    "switch_receiver": ("switch_receiver", 'Switch the input of the receiver (the AVR, the home theater), for "switch to the PlayStation",'
                  ' "change the input to TV" or "put the receiver on network". Turns it on if it is off.',
                  {"input": {"type": "string", "description": "The input in the user's own words, e.g. PlayStation, TV or network"}},
                  ["input"]),
    "receiver_power": ("receiver_power", 'Turn the receiver on or off, for "turn on the AVR", "turn off the receiver" or "shut down the'
                       ' home theater". Those are three names for one device.',
                       {"power": {"type": "string", "enum": ["on", "off"]}}, ["power"]),
    "watch_show": ("watch_show", 'Start a show or film from Jellyfin on the Fire TV, for "I want to watch a show", "put on Breaking Bad" or'
                   ' "play the movie Alien". Turns on the receiver and opens Jellyfin by itself. Not for music.',
                   {"show": {"type": "string", "description": "The title in the user's own words. Leave out if they named none"},
                    "kind": {"type": "string", "enum": ["movie", "show"], "description": "movie if they said movie or film. Otherwise leave out"},
                    "season": {"type": "integer", "description": "Only if they named one"},
                    "episode": {"type": "integer", "description": "Only if they named one"}}, []),
    "check_servers": ("check_servers", 'Read how the user\'s servers and services are doing, from Grafana: alerts, what is down, disks and'
                      ' memory, for "how are my servers?", "is anything down?", "give me the Grafana overview" or "is a disk full?".', {}, []),
    "device_power": ("device_power", 'Turn a computer or a game console on or off, for "turn on my computer", "shut down the desktop" or'
                     ' "turn off the PS4". Not for lights, TVs or the receiver.',
                     {"device": {"type": "string", "description": "The computer or console in the user's own words, e.g. desktop or PS4"},
                      "power": {"type": "string", "enum": ["on", "off"]}}, ["device", "power"]),
    "device_status": ("device_status", 'Read which computers and game consoles are on, for "is my computer on?" or "is the PS4 still'
                      ' running?". Changes nothing.', {}, []),
    "request_media": ("request_media", 'Request a movie or show that isn\'t in the library yet, so that it gets downloaded, for "request'
                      ' Severance", "get the movie Dune" or "download season 2 of Fargo". Also tells whether it is already there or requested.'
                      ' Not for playing something.',
                      {"title": {"type": "string", "description": "Only the title, e.g. Dune"},
                       "kind": {"type": "string", "enum": ["movie", "show"], "description": "Leave out unless they said movie or show"},
                       "year": {"type": "string", "description": "Leave out unless they said it, e.g. 1984"},
                       "seasons": {"type": "string", "description": "Leave out unless they said which: all, latest, or numbers, e.g. 2 or 1-3"}},
                      ["title"]),
    "control_home": ("control_home", 'Control or ask about the lights and every other device at home that has no tool of its own, for "turn off'
                     ' the bedroom lights", "couch light to 15% and warm", "is the kitchen light on?" or "turn on the fan". Not for music, the receiver, computers,'
                     ' consoles, the weather or tasks. Without a room, as in "lights off", they mean the whole house.',
                     {"request": {"type": "string", "description": "Everything they want done, in one full English sentence with the lights"
                                  " or rooms they named, e.g. Turn off the bedroom lights"}}, ["request"]),
}

# What she hears when Home Assistant fails, where it isn't about the lists.
FAILED = {
    "weather": "Home Assistant did not give a forecast. The weather is unknown.",
    "control_home": "Home Assistant did not answer properly. It is unknown whether anything changed.",
    "list_inputs": "Home Assistant did not answer properly. The receiver's inputs are unknown.",
    "switch_receiver": "Home Assistant did not answer properly. The receiver may not have switched.",
    "check_servers": "Grafana did not answer properly. The state of the servers is unknown.",
    "receiver_power": "Home Assistant did not answer properly. The receiver may not have changed.",
    "watch_show": "Home Assistant did not answer properly. The show may not have started.",
    "device_power": "Home Assistant did not answer properly. It is unknown whether anything was turned on or off.",
    "device_status": "Home Assistant did not answer properly. It is unknown what is on.",
    "request_media": "Jellyseerr did not answer properly. The request may not have gone through.",
}


def openapi():
    paths = {}
    for name, (_, description, properties, required) in ACTIONS.items():
        paths[f"/{name}"] = {"post": {
            "operationId": name,
            "summary": description,
            "description": description,
            "requestBody": {"required": True, "content": {"application/json": {
                "schema": {"type": "object", "properties": properties, "required": required}}}},
            "responses": {"200": {"description": "What happened", "content": {"application/json": {
                "schema": {"type": "object", "properties": {"result": {"type": "string"}}}}}}},
        }}
    return {
        "openapi": "3.1.0",
        "info": {"title": "GLaDOS todo list", "description": "The user's todo list, the weather, the receiver, computers and consoles at home, how the servers are doing, and requests for movies and shows", "version": "1.0.0"},
        "paths": paths,
    }


def make_server(todos, token, address):
    class Handler(BaseHTTPRequestHandler):
        timeout = 30

        def reply(self, status, body):
            data = json.dumps(body, ensure_ascii=False).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def allowed(self):
            given = self.headers.get("Authorization", "")
            if hmac.compare_digest(given.encode(), f"Bearer {token}".encode()):
                return True
            self.reply(401, {"error": "Wrong or missing token."})
            return False

        def do_GET(self):
            if self.path == "/health":
                self.reply(200, {"ok": True})
            elif self.path == "/openapi.json":
                if self.allowed():
                    self.reply(200, openapi())
            else:
                self.reply(404, {"error": "Not found."})

        def do_POST(self):
            if not self.allowed():
                return
            action = ACTIONS.get(self.path.lstrip("/"))
            if not action:
                return self.reply(404, {"error": "Not found."})
            method, _, properties, _ = action
            try:
                length = int(self.headers.get("Content-Length") or 0)
                if not 0 <= length <= 64 * 1024:
                    return self.reply(413, {"error": "Too much data."})
                body = json.loads(self.rfile.read(length) or b"{}")
                if not isinstance(body, dict):
                    raise ValueError("expected an object")
            except ValueError as e:
                return self.reply(400, {"error": f"Bad JSON: {e}"})
            # Models sometimes send "" or null for a field they mean to leave out.
            args = {k: body.get(k) or None for k in properties}
            if method == "weather" and body.get("away"):   # from the Discord bot; not for the model to know
                args["away"] = True
            if method == "control_home":   # each chat and each person on Discord is a conversation of its own
                chat = self.headers.get("X-Chat-Id")   # from Open WebUI, see openwebui/chat.toml
                args["conversation"] = body.get("conversation") or (f"openwebui-{chat}" if chat else None)
            try:
                self.reply(200, {"result": getattr(todos, method)(**args)})
            except Problem as e:
                self.reply(200, {"result": str(e)})  # not a failure: she should tell the user
            except OSError as e:
                self.log_error("%s", e)
                self.reply(500, {"error": FAILED.get(
                    method, "Home Assistant, which keeps the lists, did not answer properly. Assume nothing was changed.")})

    return ThreadingHTTPServer(address, Handler)


if __name__ == "__main__":
    missing = [n for n in ("TODO_TOKEN", "HA_URL", "HA_TOKEN") if not os.environ.get(n)]
    if missing:
        sys.exit(f"Set {' and '.join(missing)}.")
    servers = None
    if os.environ.get("GRAFANA_URL") and os.environ.get("GRAFANA_TOKEN"):
        servers = Servers(os.environ["GRAFANA_URL"], os.environ["GRAFANA_TOKEN"], os.environ.get("IGNORE_SERVICES", "").split(","))
    jellyseerr = None
    if os.environ.get("JELLYSEERR_URL") and os.environ.get("JELLYSEERR_KEY"):
        jellyseerr = Jellyseerr(os.environ["JELLYSEERR_URL"], os.environ["JELLYSEERR_KEY"], os.environ.get("JELLYSEERR_USER"))
    todo_list = TodoList(HomeAssistant(os.environ["HA_URL"], os.environ["HA_TOKEN"]),
                         os.environ.get("TODO_DEFAULT_CATEGORY") or "Home", servers, jellyseerr)
    key = os.environ.get("JELLYFIN_KEY")
    todo_list.cinema = watch.Cinema(
        todo_list.home, watch.Jellyfin(os.environ.get("JELLYFIN_URL") or "http://192.168.1.140:8096", key) if key else None,
        os.environ.get("FIRE_TV") or "", os.environ.get("FIRE_TV_INPUT") or "Fire TV", os.environ.get("JELLYFIN_DEVICE") or "")
    if sys.argv[1:2] == ["import"] and len(sys.argv) == 3:
        sys.exit(1 if import_markdown(todo_list, sys.argv[2]) else 0)
    if sys.argv[1:]:
        sys.exit(__doc__)
    server = make_server(todo_list, os.environ["TODO_TOKEN"], ("0.0.0.0", int(os.environ.get("PORT") or 8771)))
    print(f"Lists in Home Assistant at {todo_list.home.url}, listening on {server.server_port}", flush=True)
    server.serve_forever()
