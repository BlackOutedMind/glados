"""Run with: python3 -m unittest discover tests"""

import importlib.util
import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("todo_server", ROOT / "todo" / "server.py")
todo = importlib.util.module_from_spec(spec)
spec.loader.exec_module(todo)

spec = importlib.util.spec_from_file_location("apply", ROOT / "openwebui" / "apply.py")
apply = importlib.util.module_from_spec(spec)
spec.loader.exec_module(apply)


class Base(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "glados" / "TODO.md"
        self.list = todo.TodoList(self.path, ROOT / "todo" / "TODO.md")

    def write(self, text):
        self.path.parent.mkdir(exist_ok=True)
        self.path.write_text(text)


class TodoList(Base):
    def test_starts_from_the_template(self):
        self.assertEqual(self.list.list(), "The todo list is empty.")
        self.assertEqual(self.list.add("Laundry", "home"), 'Added "Laundry" under Home.')
        text = self.path.read_text()
        template = (ROOT / "todo" / "TODO.md").read_text()
        self.assertEqual(text, template.replace("## Home\n", "## Home\n\n- [ ] Laundry\n"))

    def test_whole_life_of_an_item(self):
        self.list.add("Laundry")
        self.list.add("Fix the NAS", "Projects")
        self.assertEqual(self.list.list(), "Home: Laundry\nProjects: Fix the NAS")
        self.assertEqual(self.list.complete("nas"), 'Marked "Fix the NAS" as done.')
        self.assertEqual(self.list.list(), "Home: Laundry")
        self.assertEqual(self.list.list("done"), "Done: Fix the NAS")
        self.list.remove("laundry")
        self.assertEqual(self.list.list(), "The todo list is empty.")

    def test_new_category_goes_before_done(self):
        self.list.add("Order seeds", "Garden")
        text = self.path.read_text()
        self.assertIn("## Errands\n\n## Garden\n\n- [ ] Order seeds\n\n## Done\n", text)

    def test_leaves_hand_written_parts_alone(self):
        before = "# Mine\nnotes\n\n## Home\nintro\n- [ ] A\n  - detail\n\n  - [ ] B\n* [X] old\n\n### Sub\n- [ ] C\n## Work\n- [ ] D\n"
        self.write(before)
        self.list.add("E", "home")
        self.assertEqual(self.path.read_text(), before.replace("- [ ] C\n", "- [ ] C\n- [ ] E\n\n"))
        self.list.complete("A")
        text = self.path.read_text()
        self.assertTrue(text.endswith("## Done\n\n- [x] A\n  - detail\n"), text)
        self.assertIn("* [X] old", text)

    def test_ignores_items_in_comments_and_code(self):
        self.write("<!--\n## No\n- [ ] no\n-->\n```\n- [ ] no\n```\n## Home\n- [ ] yes\n")
        self.assertEqual(self.list.list(), "Home: yes")

    def test_asks_when_unclear(self):
        self.write("## Home\n- [ ] Call mum\n- [ ] Call the bank\n## Work\n- [ ] Call\n")
        before = self.path.read_text()
        with self.assertRaisesRegex(todo.Problem, "Call mum .Home.; Call the bank"):
            self.list.remove("call", "Home")
        with self.assertRaisesRegex(todo.Problem, "Nothing on the list"):
            self.list.complete("all")
        self.assertEqual(self.path.read_text(), before)
        self.assertEqual(self.list.remove("call"), 'Removed "Call" from Work.')  # the exact name wins

    def test_text_cannot_break_the_file(self):
        self.list.add("a\n## Evil\n- [ ] b", "x\n# y")
        self.assertEqual(self.list.list(), "x # y: a ## Evil - [ ] b")
        for bad in ("", "  ", None, 3, "x" * 501):
            with self.assertRaises(todo.Problem):
                self.list.add(bad)
        with self.assertRaises(todo.Problem):
            self.list.add("x", "done")

    def test_no_duplicates(self):
        self.list.add("Laundry")
        self.assertIn("already", self.list.add("laundry."))

    def test_many_at_once(self):
        threads = [threading.Thread(target=self.list.add, args=(f"task {n}",)) for n in range(20)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.assertEqual(self.list.list().count("task"), 20)
        self.assertEqual([p.name for p in self.path.parent.iterdir()], ["TODO.md"])


class Http(Base):
    def setUp(self):
        super().setUp()
        server = todo.make_server(self.list, "secret", ("127.0.0.1", 0))
        server.RequestHandlerClass.log_message = lambda *_: None
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.url = f"http://127.0.0.1:{server.server_port}"

    def call(self, path, body=None, token="secret"):
        request = urllib.request.Request(self.url + path, data=body, headers={"Authorization": f"Bearer {token}"})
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
