#!/usr/bin/env python3
"""GLaDOS's todo list: a small HTTP service that edits one markdown file.

Runs next to the file on the Tesla P4. Open WebUI reads /openapi.json and offers
the four actions to her as tools. You can keep editing the file by hand; only the
lines an action concerns are changed.

Needs TODO_TOKEN. Python 3.11+, standard library only.
"""

import hmac
import json
import os
import re
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

DONE = "Done"
MAX_TEXT = 500
HEADING = re.compile(r"^##\s+(.+?)\s*#*\s*$")
ITEM = re.compile(r"^[-*+] \[([ xX])\]\s+(.*?)\s*$")


class Problem(Exception):
    """Something the user has to clear up. Its text goes back to the model."""


def tidy(value, name):
    if not isinstance(value, str) or not value.strip():
        raise Problem(f"No {name} was given.")
    value = " ".join(value.split())  # one line, so it can't add headings or items
    if len(value) > MAX_TEXT:
        raise Problem(f"The {name} is too long.")
    return value


def words(text):
    return " ".join(re.findall(r"\w+", text.casefold()))


class TodoList:
    def __init__(self, path, template, default_category="Home"):
        self.path = Path(path)
        self.template = Path(template)
        self.default_category = default_category
        self.lock = threading.Lock()

    def read(self):
        source = self.path if self.path.exists() else self.template
        return source.read_text(encoding="utf-8").splitlines()

    def write(self, lines):
        """Replace the file in one step, so a crash can't leave half a list."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, temp = tempfile.mkstemp(dir=self.path.parent, prefix=".todo-")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write("\n".join(lines).rstrip("\n") + "\n")
                f.flush()
                os.fsync(f.fileno())
            if self.path.exists():
                old = self.path.stat()
                os.chmod(temp, old.st_mode & 0o777)
                if (old.st_uid, old.st_gid) != (os.geteuid(), os.getegid()):
                    try:
                        os.chown(temp, old.st_uid, old.st_gid)
                    except PermissionError:
                        pass
            else:
                os.chmod(temp, 0o644)
            os.replace(temp, self.path)
        except BaseException:
            Path(temp).unlink(missing_ok=True)
            raise

    @staticmethod
    def parse(lines):
        """The headings as {name: line}, and the items with the lines they span."""
        headings, items, category, hidden = {}, [], None, None
        for number, line in enumerate(lines):
            # Skip comments and code blocks: the template's comment has example items.
            if hidden:
                hidden = None if hidden in line else hidden
                continue
            if line.lstrip().startswith("<!--"):
                hidden = None if "-->" in line else "-->"
                continue
            if line.startswith("```"):
                hidden = "```"
                continue
            if heading := HEADING.match(line):
                category = heading[1]
                headings.setdefault(category, number)
            elif item := ITEM.match(line):
                items.append({"text": item[2], "done": item[1] != " ", "category": category,
                              "start": number, "end": number + 1})
            elif items and line[:1] in (" ", "\t") and line.strip() and items[-1]["end"] == number:
                items[-1]["end"] = number + 1  # indented notes belong to the item above
        for item in items:
            item["done"] = item["done"] or (item["category"] or "").casefold() == DONE.casefold()
        return headings, items

    @staticmethod
    def match_category(headings, name):
        return next((h for h in headings if h.casefold() == name.casefold()), None)

    @classmethod
    def insert(cls, lines, category, block):
        """Put block at the end of a category, making the category if needed."""
        headings, _ = cls.parse(lines)
        found = cls.match_category(headings, category)
        if found is None:
            done = cls.match_category(headings, DONE)
            at = headings[done] if done else len(lines)
            before = [""] if at and lines[at - 1].strip() else []
            after = [""] if done else []
            lines[at:at] = [*before, f"## {category}", "", *block, *after]
            return
        start = headings[found]
        end = min((n for n in headings.values() if n > start), default=len(lines))
        while end > start + 1 and not lines[end - 1].strip():
            end -= 1
        if end == start + 1:
            block = ["", *block]
        if end < len(lines) and lines[end].strip():
            block = [*block, ""]
        lines[end:end] = block

    @staticmethod
    def find(items, text, category=None):
        """The one item meant by text: the exact wording first, then any that contains it."""
        if category:
            items = [i for i in items if (i["category"] or "").casefold() == category.casefold()]
        wanted = words(text)
        matches = [i for i in items if words(i["text"]) == wanted]
        if not matches and wanted:
            matches = [i for i in items if f" {wanted} " in f" {words(i['text'])} "]
        if not matches:
            raise Problem(f'Nothing on the list matches "{text}".')
        if len(matches) > 1:
            options = "; ".join(f"{i['text']} ({i['category']})" for i in matches[:10])
            raise Problem(f'"{text}" matches more than one item. Nothing was changed. Ask which one: {options}')
        return matches[0]

    # The four actions. Each returns a sentence for the model.

    def add(self, item, category=None):
        item = tidy(item, "item")
        category = tidy(category, "category") if category else self.default_category
        category = category.lstrip("# ") or self.default_category
        if category.casefold() == DONE.casefold():
            raise Problem("Items can't be added to Done. Complete them instead.")
        with self.lock:
            lines = self.read()
            headings, items = self.parse(lines)
            category = self.match_category(headings, category) or category
            if any(not i["done"] and i["category"] == category and words(i["text"]) == words(item) for i in items):
                return f'"{item}" is already on the list under {category}.'
            self.insert(lines, category, [f"- [ ] {item}"])
            self.write(lines)
        return f'Added "{item}" under {category}.'

    def list(self, category=None):
        with self.lock:
            headings, items = self.parse(self.read())
        if category:
            asked = tidy(category, "category")
            category = self.match_category(headings, asked)
            if category is None:
                raise Problem(f'There is no category "{asked}". Categories: {", ".join(headings)}.')
        if category and category.casefold() == DONE.casefold():
            shown = [i for i in items if i["done"]]
        else:
            shown = [i for i in items if not i["done"] and category in (None, i["category"])]
        if not shown:
            return f"Nothing under {category}." if category else "The todo list is empty."
        groups = {}
        for i in shown:
            groups.setdefault(category or i["category"] or "No category", []).append(i["text"])
        return "\n".join(f"{name}: {'; '.join(texts)}" for name, texts in groups.items())

    def complete(self, item, category=None):
        with self.lock:
            lines = self.read()
            _, items = self.parse(lines)
            found = self.find([i for i in items if not i["done"]], tidy(item, "item"), category)
            block = lines[found["start"]:found["end"]]
            block[0] = f"- [x] {found['text']}"
            del lines[found["start"]:found["end"]]
            self.insert(lines, DONE, block)
            self.write(lines)
        return f'Marked "{found["text"]}" as done.'

    def remove(self, item, category=None):
        with self.lock:
            lines = self.read()
            _, items = self.parse(lines)
            found = self.find(items, tidy(item, "item"), category)
            del lines[found["start"]:found["end"]]
            self.write(lines)
        return f'Removed "{found["text"]}" from {found["category"]}.'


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
        "info": {"title": "GLaDOS todo list", "description": "The user's todo list", "version": "1.0.0"},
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
            try:
                self.reply(200, {"result": getattr(todos, method)(**args)})
            except Problem as e:
                self.reply(200, {"result": str(e)})  # not a failure: she should tell the user
            except OSError as e:
                self.log_error("%s", e)
                self.reply(500, {"error": "The todo file could not be read or saved. Nothing was changed."})

    return ThreadingHTTPServer(address, Handler)


if __name__ == "__main__":
    token = os.environ.get("TODO_TOKEN")
    if not token:
        sys.exit("Set TODO_TOKEN.")
    todo_list = TodoList(
        os.environ.get("TODO_FILE") or "/data/TODO.md",
        Path(__file__).with_name("TODO.md"),
        os.environ.get("TODO_DEFAULT_CATEGORY") or "Home",
    )
    server = make_server(todo_list, token, ("0.0.0.0", int(os.environ.get("PORT") or 8771)))
    print(f"Todo list at {todo_list.path}, listening on {server.server_port}", flush=True)
    server.serve_forever()
