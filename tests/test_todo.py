"""Run with: python3 -m unittest discover tests"""

import contextlib
import importlib.util
import io
import json
import sys
import tempfile
import threading
import unittest
import unittest.mock
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "todo"))   # server.py imports the files beside it
spec = importlib.util.spec_from_file_location("todo_server", ROOT / "todo" / "server.py")
todo = importlib.util.module_from_spec(spec)
spec.loader.exec_module(todo)

spec = importlib.util.spec_from_file_location("apply", ROOT / "openwebui" / "apply.py")
apply = importlib.util.module_from_spec(spec)
spec.loader.exec_module(apply)


class FakeHome:
    """Home Assistant's to-do lists, as its REST API shows them."""

    def __init__(self, **lists):
        self.data = {f"todo.{name.lower()}": (name, list(items)) for name, items in lists.items()}
        self.may_create, self.down, self.count = True, False, 0

    def call(self, path, body=None, timeout=15):
        if self.down:
            raise urllib.error.URLError("refused")
        if path == "/api/states":
            return [{"entity_id": e, "state": "0", "attributes": {"friendly_name": n}} for e, (n, _) in self.data.items()] + [
                {"entity_id": "todo.gone", "state": "unavailable", "attributes": {}}, {"entity_id": "light.x", "state": "on", "attributes": {}}]
        if path == "/api/config/config_entries/flow":
            if not self.may_create:
                raise urllib.error.HTTPError(path, 401, "no", None, None)
            return {"flow_id": "f1"}
        if path == "/api/config/config_entries/flow/f1":
            self.data["todo." + body["todo_list_name"].lower()] = (body["todo_list_name"], [])
            return {"type": "create_entry"}
        if path == "/api/services/script/glados_weather?return_response":
            return {"changed_states": [], "service_response": {"message": f"Now: clear, 21 °C. {body or ''}".strip()}}
        if path == "/api/services/script/glados_list_inputs?return_response":
            return {"service_response": {"message": "The receiver is on, and its input is TV."}}
        if path == "/api/services/script/glados_switch_receiver?return_response":
            return {"service_response": {"message": f"The receiver is now on {body['input']}."}}
        if path == "/api/services/script/glados_receiver_power?return_response":
            return {"service_response": {"message": f"The receiver is now {body['power']}."}}
        if path == "/api/services/script/glados_device_power?return_response":
            return {"service_response": {"message": f"The {body['device']} is now {body['power']}."}}
        if path == "/api/services/script/glados_device_status?return_response":
            return {"service_response": {"message": "The desktop is on."}}
        if path == "/api/conversation/process":
            return {"response": {"speech": {"plain": {"speech": f"{body['agent_id']} did: {body['text']}"}}}}
        action = path.rpartition("/")[2]
        if action == "get_items?return_response":
            return {"service_response": {e: {"items": [dict(i) for i in self.data[e][1]]} for e in body["entity_id"]}}
        items = self.data[body["entity_id"]][1]
        if action == "add_item":
            self.count += 1
            items.append({"uid": f"u{self.count}", "summary": body["item"], "status": "needs_action",
                          **({"description": body["description"]} if "description" in body else {})})
            return []
        found = next(i for i in items if i["uid"] == body["item"])
        if action == "update_item":
            found["status"] = body["status"]
        else:
            items.remove(found)
        return []


class Base(unittest.TestCase):
    def setUp(self):
        self.fake = FakeHome(Home=[], Work=[])
        home = todo.HomeAssistant("http://unused", "x")
        home.call = self.fake.call
        self.list = todo.TodoList(home)


class TodoList(Base):
    def test_whole_life_of_an_item(self):
        self.assertEqual(self.list.list(), "The todo list is empty.")
        self.assertEqual(self.list.add("Laundry"), 'Added "Laundry" under Home.')
        self.assertEqual(self.list.add("laundry", "home"), '"laundry" is already on the list under Home.')
        self.assertEqual(self.list.add("Fix the NAS", "Projects"), 'Added "Fix the NAS" under Projects.')   # a new list
        self.assertEqual(self.list.list(), "Home: Laundry\nProjects: Fix the NAS")
        self.assertEqual(self.list.list("work"), "Nothing under work.")
        self.assertEqual(self.list.complete("nas"), 'Marked "Fix the NAS" as done.')
        self.assertEqual(self.list.list(), "Home: Laundry")
        self.assertEqual(self.list.list("done"), "Done: Fix the NAS")
        self.list.add("Fix the NAS", "Projects")                    # needed again
        self.list.remove("fix the nas")                             # the open one
        self.assertEqual(self.list.list("done"), "Done: Fix the NAS")
        self.list.remove("fix the nas")
        self.assertEqual(self.list.list("done"), "Nothing under done.")

    def test_the_model_picks_the_category(self):
        asked = []

        class Sorter:
            def pick(self, task, existing, default):
                asked.append((task, existing, default))
                return "Shopping"

        self.list.sorter = Sorter()
        self.list.save_info("Cabin", "code 1234")
        self.assertEqual(self.list.add("Milk"), 'Added "Milk" under Shopping.')
        self.assertEqual(asked, [("Milk", ["Home", "Work"], "Home")])   # not Useful info
        self.assertEqual(self.list.add("milk"), '"milk" is already on the list under Shopping.')
        self.assertEqual(self.list.add("Boss", "Work"), 'Added "Boss" under Work.')
        self.assertEqual(len(asked), 1)

    def test_sorter(self):
        sorter = todo.categories.Sorter("http://127.0.0.1:9")
        self.assertEqual(sorter.pick("Milk", ["Casa"], "Home"), "Home")   # the model can't be reached
        self.assertEqual(todo.categories.choices(["Shopping List", "Garden"], "Home", ("Home", "Shopping")), ["Shopping List", "Garden", "Home"])
        for answer, wanted in (('{"list": "Shopping"}', "Shopping"), ('{"list": "Nonsense"}', "Home"), ("I refuse", "Home")):
            reply = unittest.mock.MagicMock()
            reply.__enter__.return_value.read.return_value = json.dumps({"message": {"content": answer}}).encode()
            with unittest.mock.patch.object(todo.categories.urllib.request, "urlopen", return_value=reply) as opened:
                self.assertEqual(sorter.pick("Milk", ["Home"], "Home"), wanted)
            self.assertEqual(opened.call_args[0][0].get_header("X-glados-sorting"), "1")

    def test_useful_info(self):
        self.assertEqual(self.list.find_info(), "Nothing was saved.")
        self.assertEqual(self.list.save_info("Air filter size", "it is 20x25x1\nhttps://x/1"), 'Saved "Air filter size" under Useful info.')
        self.list.save_info("Cabin code", "1234")
        self.assertEqual(self.list.list(), "The todo list is empty.")
        self.assertIn("Air filter size: it is 20x25x1 https://x/1", self.list.find_info("what size is the filter"))
        self.assertNotIn("Cabin", self.list.find_info("filter"))
        self.assertEqual(self.list.find_info("boat"), "Nothing about boat was saved.")
        with self.assertRaises(todo.Problem):
            self.list.remove("cabin code")
        self.list.remove("cabin code", "Useful info")
        self.assertIn("Nothing", self.list.find_info("cabin"))

    def test_asks_when_unclear(self):
        for item, category in (("Call mum", "Home"), ("Call the bank", "Home"), ("Call", "Work")):
            self.list.add(item, category)
        with self.assertRaisesRegex(todo.Problem, "Call mum .Home.; Call the bank"):
            self.list.remove("call", "Home")
        self.assertEqual(self.list.remove("call"), 'Removed "Call" from Work.')   # the exact wording wins
        with self.assertRaisesRegex(todo.Problem, "Nothing on the list"):
            self.list.complete("dentist")
        self.list.add("Clean the coffee machine")
        self.assertEqual(self.list.complete("I cleaned the coffee machine"), 'Marked "Clean the coffee machine" as done.')
        self.list.add("Lavar a louça")
        self.assertEqual(self.list.complete("lavei a louça"), 'Marked "Lavar a louça" as done.')
        with self.assertRaisesRegex(todo.Problem, "Categories: Home, Work"):
            self.list.list("Garden")
        with self.assertRaisesRegex(todo.Problem, "Complete them instead"):
            self.list.add("x", "done")

    def test_not_allowed_to_make_lists(self):
        self.fake.may_create = False
        with self.assertRaisesRegex(todo.Problem, "Create it in Home Assistant"):
            self.list.add("Seeds", "Garden")

    def test_import(self):
        text = ("# T\n<!--\n## No\n- [ ] no\n-->\n## Home\n- [ ] Laundry\n  - warm\n- [x] old\n  - note\n"
                "```\n- [ ] no\n```\n## Garden\n* [ ] Seeds\n## Done\n- [ ] odd\n")
        self.assertEqual(todo.read_markdown(text), [("Home", "Laundry", "- warm"), ("Garden", "Seeds", "")])
        with tempfile.TemporaryDirectory() as folder, contextlib.redirect_stdout(io.StringIO()):
            path = Path(folder) / "TODO.md"
            path.write_text(text)
            for _ in range(2):
                self.assertEqual(todo.import_markdown(self.list, path), 0)
        self.assertEqual(self.list.list(), "Home: Laundry\nGarden: Seeds")
        self.assertEqual(self.fake.data["todo.home"][1][0]["description"], "- warm")


class Http(Base):
    def setUp(self):
        super().setUp()
        server = todo.make_server(self.list, "secret", ("127.0.0.1", 0))
        server.RequestHandlerClass.log_message = lambda *_: None
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.url = f"http://127.0.0.1:{server.server_port}"

    def call(self, path, body=None, token="secret", headers={}):
        request = urllib.request.Request(self.url + path, data=body, headers={"Authorization": f"Bearer {token}", **headers})
        try:
            with urllib.request.urlopen(request) as response:
                return response.status, json.load(response)
        except urllib.error.HTTPError as e:
            with e:
                return e.code, json.load(e)

    def test_actions(self):
        status, body = self.call("/add_todo", b'{"item": "Laundry", "category": ""}')
        self.assertEqual((status, body["result"]), (200, 'Added "Laundry" under Home.'))
        self.assertEqual(self.call("/list_todos", b"{}")[1]["result"], "Home: Laundry")
        self.assertIn("Nothing on the list", self.call("/remove_todo", b'{"item": "x"}')[1]["result"])

    def test_weather(self):
        self.assertEqual(self.call("/get_weather", b"{}"), (200, {"result": "Now: clear, 21 °C."}))
        self.assertIn("{'place': 'Paris', 'away': True}", self.call("/get_weather", b'{"place": "Paris", "away": true}')[1]["result"])
        self.assertIn("{'away': True}", self.call("/get_weather", b'{"place": "", "away": true}')[1]["result"])
        self.fake.down = True
        status, body = self.call("/get_weather", b"{}")
        self.assertEqual(status, 500)
        self.assertIn("weather is unknown", body["error"])

    def test_receiver(self):
        self.assertEqual(self.call("/list_inputs", b"{}"), (200, {"result": "The receiver is on, and its input is TV."}))
        self.assertEqual(self.call("/switch_receiver", b'{"input": "Tuner"}'), (200, {"result": "The receiver is now on Tuner."}))
        self.assertEqual(self.call("/receiver_power", b'{"power": "off"}'), (200, {"result": "The receiver is now off."}))
        self.assertIn("No input was given", self.call("/switch_receiver", b"{}")[1]["result"])
        self.fake.down = True
        status, body = self.call("/switch_receiver", b'{"input": "Tuner"}')
        self.assertEqual(status, 500)
        self.assertIn("may not have switched", body["error"])

    def test_computers(self):
        self.assertEqual(self.call("/device_status", b"{}"), (200, {"result": "The desktop is on."}))
        self.assertEqual(self.call("/device_power", b'{"device": "PS4", "power": "off"}'), (200, {"result": "The PS4 is now off."}))
        self.assertIn("No device was given", self.call("/device_power", b'{"power": "off"}')[1]["result"])
        self.fake.down = True
        status, body = self.call("/device_power", b'{"device": "PS4", "power": "off"}')
        self.assertEqual(status, 500)
        self.assertIn("unknown whether", body["error"])

    def test_servers(self):
        self.assertIn("not set up yet", self.call("/check_servers", b"{}")[1]["result"])
        self.list.servers = todo.Servers("http://127.0.0.1:1", "x")   # nothing listens there
        with contextlib.redirect_stdout(io.StringIO()):
            status, body = self.call("/check_servers", b"{}")
        self.assertEqual(status, 500)
        self.assertIn("servers is unknown", body["error"])

    def test_requests_need_their_settings(self):
        status, body = self.call("/request_media", b'{"title": "Dune"}')
        self.assertEqual(status, 200)
        self.assertIn("aren't set up", body["result"])

    def test_request_media(self):
        class Fake:
            def request(self, *args):
                return str(args)

        self.list.jellyseerr = Fake()
        self.assertEqual(self.call("/request_media", b'{"title": " Fargo ", "kind": "show", "year": "", "seasons": 2}')[1]["result"],
                         "('Fargo', 'show', None, 2)")
        self.assertIn("No title", self.call("/request_media", b"{}")[1]["result"])
        self.list.jellyseerr = todo.Jellyseerr("http://127.0.0.1:9", "x")
        status, body = self.call("/request_media", b'{"title": "Dune"}')
        self.assertEqual(status, 500)
        self.assertIn("may not have gone through", body["error"])

    def test_watch_show(self):
        def watch(*asked):
            raise todo.watch.NotFound(f"Jellyfin has nothing called {asked[0]}.")

        self.list.cinema.watch = watch
        self.assertEqual(self.call("/watch_show", b'{"show": "Dark"}'), (200, {"result": "Jellyfin has nothing called Dark."}))
        self.list.jellyseerr = object()
        self.assertTrue(self.call("/watch_show", b'{"show": "Dark"}')[1]["result"].endswith("Should I request it?"))
        self.list.cinema.watch = lambda *asked: f"Now playing: {asked}"
        self.assertEqual(self.call("/watch_show", b'{"show": "Dark", "season": 2}')[1]["result"], "Now playing: ('Dark', 2, None, None)")

    def test_control_home(self):
        ask = lambda: self.call("/control_home", b'{"request": "Lights off", "conversation": "discord-7"}')   # noqa: E731
        self.assertIn("HA_AGENT", ask()[1]["result"])   # no assistant yet
        self.fake.data["conversation.home_assistant"] = ("Home Assistant", [])
        self.fake.data["conversation.other"] = ("Jarvis", [])
        self.assertEqual(ask()[1]["result"], "conversation.other did: Lights off")
        self.fake.data["conversation.ollama"] = ("GLaDOS 3.5", [])
        self.assertEqual(ask()[1]["result"], "conversation.ollama did: Lights off")
        self.assertIn("device_power", self.call("/control_home", b'{"request": "Shut down the desktop"}')[1]["result"])
        self.assertIn("did: Desktop lamp off", self.call("/control_home", b'{"request": "Desktop lamp off"}')[1]["result"])
        self.assertIn("No request", self.call("/control_home", b"{}")[1]["result"])
        # Each chat in Open WebUI is a conversation of its own.
        used = []
        self.list.home.converse = lambda words, conversation: used.append(conversation) or "Done."
        self.call("/control_home", b'{"request": "Lights off"}')
        self.call("/control_home", b'{"request": "Lights off"}', headers={"X-Chat-Id": "abc"})
        self.call("/control_home", b'{"request": "Lights off", "conversation": "discord-7"}')
        self.assertEqual(used, ["glados-chat", "openwebui-abc", "discord-7"])
        del self.list.home.converse
        self.fake.down = True
        status, body = ask()
        self.assertEqual(status, 500)
        self.assertIn("unknown whether", body["error"])

    def test_home_assistant_is_off(self):
        self.fake.down = True
        status, body = self.call("/add_todo", b'{"item": "Laundry"}')
        self.assertEqual(status, 500)
        self.assertIn("did not answer", body["error"])

    def test_refuses(self):
        self.assertEqual(self.call("/list_todos", b"{}", token="wrong")[0], 401)
        self.assertEqual(self.call("/openapi.json", token="")[0], 401)
        self.assertEqual(self.call("/nope", b"{}")[0], 404)
        self.assertEqual(self.call("/add_todo", b"[1]")[0], 400)
        self.assertEqual(self.call("/add_todo", b"{")[0], 400)

    def test_openapi_matches_the_actions(self):
        paths = self.call("/openapi.json")[1]["paths"]
        self.assertEqual({p["post"]["operationId"] for p in paths.values()}, set(todo.ACTIONS))


class OpenWebui(unittest.TestCase):
    def test_prompt_and_tools_go_together(self):
        """Told about a list she has no tools for, she makes up its contents."""
        config = apply.load_config(ROOT / "openwebui" / "chat.toml")
        for part in ("chat", "code"):
            on = apply.build_model(config[part], config["tools"], {"todo": "x"})
            off = apply.build_model(config[part], config["tools"], {})
            both = apply.build_model(config[part], config["tools"], {"todo": "x", "music": "y"})
            self.assertEqual(on["meta"]["toolIds"], ["server:glados-todo"])
            self.assertEqual(both["meta"]["toolIds"], ["server:glados-todo", "server:glados-music"])
            self.assertIn("play_music", both["params"]["system"])
            self.assertNotIn("play_music", on["params"]["system"])
            self.assertEqual(off["meta"]["toolIds"], [])
            for action in todo.ACTIONS:
                self.assertIn(action, on["params"]["system"])
                self.assertNotIn(action, off["params"]["system"])


if __name__ == "__main__":
    unittest.main()
