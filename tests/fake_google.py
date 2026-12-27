"""A small Google Calendar for the tests: one calendar of the user's own, a shared one, and a holiday calendar that can only be read."""

import datetime
import json
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

CALENDARS = [{"id": "holidays@x", "summary": "Holidays", "accessRole": "reader", "selected": True},
             {"id": "me@x", "summary": "me@x", "accessRole": "owner", "primary": True, "selected": True},
             {"id": "family@x", "summary": "Family", "accessRole": "writer", "selected": True},
             {"id": "hidden@x", "summary": "Hidden", "accessRole": "owner"}]


class FakeGoogle:
    def __init__(self, zone):
        self.zone, self.events, self.count, self.expired, self.off, self.wrote = zone, {c["id"]: [] for c in CALENDARS}, 0, False, False, []
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def answer(self, method):
                parts = urllib.parse.urlsplit(self.path)
                body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                status, data = fake.handle(method, parts.path, dict(urllib.parse.parse_qsl(parts.query)), body, self.headers.get("Authorization"))
                data = b"" if data is None else json.dumps(data).encode()
                self.send_response(status)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            do_GET, do_POST = lambda self: self.answer("GET"), lambda self: self.answer("POST")
            do_PATCH, do_DELETE = lambda self: self.answer("PATCH"), lambda self: self.answer("DELETE")
            log_message = lambda *_: None

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_port}"

    def close(self):
        self.server.shutdown()
        self.server.server_close()

    def moment(self, value):
        if value.get("date"):
            return datetime.datetime.combine(datetime.date.fromisoformat(value["date"]), datetime.time(), self.zone)
        return datetime.datetime.fromisoformat(value["dateTime"])

    def put(self, calendar, title, start, end, **more):
        self.count += 1
        event = {"id": f"e{self.count}", "iCalUID": f"u{self.count}", "status": "confirmed", "summary": title, "start": start, "end": end, **more}
        self.events[calendar].append(event)
        return event

    def handle(self, method, path, query, body, login):
        if path == "/token":
            form = dict(urllib.parse.parse_qsl(body.decode()))
            if self.expired:
                return 400, {"error": "invalid_grant"}
            return 200, {"access_token": "A", "expires_in": 3600, "scope": " ".join(form.get("scope", "").split()), "refresh_token": "R"}
        if login != "Bearer A":
            return 401, {"error": "no"}
        if self.off:
            return 403, {"error": {"message": "accessNotConfigured"}}
        if path == "/users/me/calendarList":
            return 200, {"items": CALENDARS}
        _, _, calendar, _, *event = [urllib.parse.unquote(p) for p in path.split("/")]
        known = self.events[calendar]
        if method == "GET":
            low, high = (datetime.datetime.fromisoformat(query[k]) for k in ("timeMin", "timeMax"))
            return 200, {"items": [e for e in sorted(known, key=lambda e: self.moment(e["start"])) if self.moment(e["end"]) > low and self.moment(e["start"]) < high]}
        self.wrote.append((method, calendar, query, json.loads(body) if body else None))
        if method == "POST":
            new = json.loads(body)
            return 200, self.put(calendar, new.pop("summary"), new.pop("start"), new.pop("end"), **new)
        if method == "DELETE":
            known[:] = [e for e in known if event[0] not in (e["id"], e.get("recurringEventId"))]
            return 204, None
        found = next(e for e in known if e["id"] == event[0])
        for key, value in json.loads(body).items():
            found[key] = {k: v for k, v in {**found[key], **value}.items() if v is not None} if isinstance(value, dict) else value
        return 200, found
