#!/usr/bin/env python3
"""Sign in to Google once, so that GLaDOS can use your calendar. Run it on the computer where your browser is.

  google_login.py                      takes the newest client_secret*.json from ~/Downloads
  google_login.py FILE.json            takes this one
  google_login.py [FILE.json] --save ENV   adds the three lines to this file instead of showing them

README.md says how to get the file. Python 3.11+, standard library only.
"""

import argparse
import base64
import hashlib
import json
import os
import secrets
import ssl
import sys
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

from gcal import SCOPES, TOKENS, Google, SignInNeeded

SIGN_IN = "https://accounts.google.com/o/oauth2/v2/auth"
SWITCH_ON = "https://console.cloud.google.com/apis/library/calendar-json.googleapis.com"
CA_FILES = ("/etc/ssl/certs/ca-certificates.crt", "/etc/ssl/certs/ca-bundle.crt", "/etc/pki/tls/certs/ca-bundle.crt")
NAMES = ("GOOGLE_CLIENT_ID", "GOOGLE_CLIENT_SECRET", "GOOGLE_REFRESH_TOKEN")


def find_certificates(files=CA_FILES):
    """Some Pythons, such as uv's on NixOS, don't know where the system keeps its certificates. Every check stays on."""
    if os.environ.get("SSL_CERT_FILE") or ssl.create_default_context().cert_store_stats()["x509_ca"]:
        return
    if found := next((f for f in files if os.path.isfile(f)), None):
        os.environ["SSL_CERT_FILE"] = found


def check_connection(tokens=TOKENS):
    """Before the browser opens, so that a sign-in isn't wasted. Google refuses this empty request, which is enough."""
    try:
        urllib.request.urlopen(tokens, b"", timeout=15).close()
    except urllib.error.HTTPError as e:
        e.close()
    except OSError as e:
        sys.exit(f"Google can't be reached from here: {getattr(e, 'reason', e)}")


def read_client(path):
    client = json.loads(Path(path).read_text(encoding="utf-8")).get("installed")
    if not client:
        sys.exit(f"{path} isn't for a desktop app. Create the client again with the application type Desktop app.")
    return client["client_id"], client["client_secret"]


def ask_browser(client_id, open_page=webbrowser.open):
    """The code Google sends back to this computer, with what is needed to use it."""
    state, verifier, answer = secrets.token_urlsafe(24), secrets.token_urlsafe(64), {}

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            query = {k: v[0] for k, v in urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query).items()}
            mine = query.get("state") == state and ("code" in query or "error" in query)
            if mine:
                answer.update(query)
            self.send_response(200 if mine else 404)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.end_headers()
            self.wfile.write(b"Done. You can close this page and go back to the terminal." if mine else b"")

        def log_message(self, *_):   # it would show the code
            pass

    with HTTPServer(("127.0.0.1", 0), Handler) as server:
        back = f"http://127.0.0.1:{server.server_port}"
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
        page = SIGN_IN + "?" + urllib.parse.urlencode({
            "client_id": client_id, "redirect_uri": back, "response_type": "code", "scope": " ".join(SCOPES), "state": state,
            "code_challenge": challenge, "code_challenge_method": "S256", "access_type": "offline", "prompt": "consent"})
        print(f"Sign in and allow both permissions. If no page opens, open this one:\n{page}\n", flush=True)
        open_page(page)
        while not answer:
            server.handle_request()
    if "code" not in answer:
        sys.exit(f"Google said no: {answer['error']}")
    return {"code": answer["code"], "code_verifier": verifier, "redirect_uri": back}


def exchange(client_id, secret, answer, tokens=TOKENS):
    form = {"client_id": client_id, "client_secret": secret, "grant_type": "authorization_code", **answer}
    try:
        with urllib.request.urlopen(tokens, urllib.parse.urlencode(form).encode(), timeout=30) as response:
            got = json.load(response)
    except urllib.error.HTTPError as e:
        sys.exit(f"Google didn't accept the sign-in: {e.read().decode(errors='replace')[:300]}")
    except OSError as e:
        sys.exit(f"Google can't be reached from here: {getattr(e, 'reason', e)}")
    if missing := set(SCOPES) - set(got.get("scope", "").split()):
        sys.exit(f"Not all permissions were allowed ({', '.join(m.rpartition('/')[2] for m in sorted(missing))}). Run this again and tick them.")
    return got["refresh_token"]


def save(path, values):
    """Put the lines in, in place of older ones. Everything else in the file stays."""
    path = Path(path)
    old = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    lines = [line for line in old if line.partition("=")[0].strip() not in NAMES] + [f"{n}={v}" for n, v in zip(NAMES, values)]
    temporary = path.with_name(path.name + ".tmp")
    with open(os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    os.replace(temporary, path)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("file", nargs="?", type=Path)
    parser.add_argument("--save", type=Path, metavar="ENV")
    args = parser.parse_args()
    found = [args.file] if args.file else sorted(Path.home().glob("Downloads/client_secret*.json"), key=lambda p: p.stat().st_mtime)
    if not found:
        sys.exit("There is no client_secret*.json in ~/Downloads. README.md says how to get it.")
    client_id, secret = read_client(found[-1])
    find_certificates()
    check_connection()
    token = exchange(client_id, secret, ask_browser(client_id))
    google = Google(client_id, secret, token)
    while True:
        try:
            calendars = google.call("GET", "users/me/calendarList").get("items", [])
            break
        except SignInNeeded:
            sys.exit("Google withdrew the login right away. Run this again.")
        except OSError as e:
            if not any(word in str(e) for word in ("accessNotConfigured", "SERVICE_DISABLED", "has not been used")):
                sys.exit(f"The sign-in worked, but the calendar can't be read: {e}")
            input(f"The Google Calendar API is off in your project. Open {SWITCH_ON}, choose the project, press Enable, wait a minute, then press Enter here. ")
    print(f"It works. Calendars found: {len(calendars)}.")
    if args.save:
        save(args.save, (client_id, secret, token))
        print(f"Saved in {args.save}. You can delete {found[-1]}.")
    else:
        print("Put these lines in todo/.env. Whoever has them can change your calendar:\n")
        print("\n".join(f"{n}={v}" for n, v in zip(NAMES, (client_id, secret, token))))


if __name__ == "__main__":
    main()
