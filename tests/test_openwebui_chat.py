"""Run with: python3 -m unittest discover tests"""

import contextlib
import importlib.util
import io
import os
import re
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("apply", ROOT / "openwebui" / "apply.py")
apply = importlib.util.module_from_spec(spec)
spec.loader.exec_module(apply)

CODING = [
    "Write a python script that renames my photos",
    "can you fix this function for me",
    "Give me a bash one-liner to count files",
    "I need a script to back up my media folder",
    "why does ```x = 1``` not work",
    "write me a docker compose file for jellyfin",
    "explain this code",
    "How do I undo a git commit?",
    "I'm getting a traceback when it starts",
    "reverse a string in rust",
    "make a systemd timer that runs nightly",
    "parse a date in C++",
    "write a nix module for ollama",
]

CHAT = [
    "Good morning",
    "How do I make a cup of tea?",
    "What should my next hobby be?",
    "Could I suggest learning to code? Then you could fail at something new, which would be excellent data.",
    "Is my server okay?",
    "Add laundry to my todo list under home",
    "Play Sirius XM on the home theater",
    "How do I get rust off a pan?",
    "What's the dress code for a wedding?",
    "Who wrote the script of Portal 2?",
    "Go to the living room and turn off the lights",
    "What's the area code for Lisbon?",
    "Move my dentist appointment to Friday",
]


class ChatConfigTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.config = apply.load_config(ROOT / "openwebui" / "chat.toml")

    def routed_to_code(self, text):
        # Same call Open WebUI makes in utils/router_models.py.
        return bool(re.search(self.config["router"]["code_pattern"], text, re.IGNORECASE))

    def test_coding_requests_go_to_the_coding_model(self):
        for text in CODING:
            with self.subTest(text):
                self.assertTrue(self.routed_to_code(text))

    def test_everything_else_stays_on_chat(self):
        for text in CHAT:
            with self.subTest(text):
                self.assertFalse(self.routed_to_code(text))

    def test_persona_replies_do_not_trigger_the_coding_model(self):
        # Her own messages are matched too.
        self.assertFalse(self.routed_to_code((ROOT / "persona" / "glados.md").read_text()))

    def test_router_falls_back_to_chat(self):
        routes = apply.build_router(self.config)["meta"]["routes"]
        self.assertEqual([r["model_id"] for r in routes if "pattern" not in r], [self.config["chat"]["id"]])

    def test_tool_connections_are_sent_even_if_unchanged(self):
        """Open WebUI only reads a tool's list of actions again when they are."""
        ours = apply.build_tool_server(self.config["tools"]["todo"], "t")
        other = {"info": {"id": "someone-elses"}}
        sent = []

        def call(url, key, method, path, body=None):
            if method == "POST":
                sent.append((path, body))
            return {
                "/api/version": {"version": "0.14.3"},
                "/api/models/base": {"data": [{"id": apply.build_model(self.config[part], self.config["tools"], {})["base_model_id"]} for part in ("chat", "code")]},
                "/api/v1/models/export": [],
                "/api/v1/configs/tool_servers": {"TOOL_SERVER_CONNECTIONS": servers},
                "/api/v1/configs/router_models": {"ROUTER_MODELS": []},
            }.get(path, {})

        args = mock.Mock(config=ROOT / "openwebui" / "chat.toml", show=False)
        for servers, token, expected in (([other, ours], "t", [other, ours]), ([other], "", None), ([other, ours], "", [other])):
            sent.clear()
            env = {"OPENWEBUI_URL": "http://x", "OPENWEBUI_API_KEY": "k", "TODO_TOKEN": token, "MUSIC_TOKEN": ""}
            with mock.patch.dict(os.environ, env), mock.patch.object(apply, "call", call), contextlib.redirect_stdout(io.StringIO()):
                apply.apply_chat(args)
            got = [body["TOOL_SERVER_CONNECTIONS"] for path, body in sent if path == "/api/v1/configs/tool_servers"]
            self.assertEqual(got, [] if expected is None else [expected])

    def test_default_keeps_the_other_model_settings(self):
        sent = []

        def call(url, key, method, path, body=None):
            sent.append((method, path, body))
            return {"DEFAULT_MODELS": "a,b", "DEFAULT_PINNED_MODELS": "a", "MODEL_ORDER_LIST": ["b", "a"]}

        args = mock.Mock(config=ROOT / "openwebui" / "chat.toml", show=False)
        env = {"OPENWEBUI_URL": "http://x", "OPENWEBUI_API_KEY": "k"}
        with mock.patch.dict(os.environ, env), mock.patch.object(apply, "call", call), contextlib.redirect_stdout(io.StringIO()):
            apply.apply_default(args)
        self.assertEqual(sent[-1], ("POST", "/api/v1/configs/models",
                                    {"DEFAULT_MODELS": "glados", "DEFAULT_PINNED_MODELS": "a", "MODEL_ORDER_LIST": ["b", "a"]}))


if __name__ == "__main__":
    unittest.main()
