"""The guard in front of her uncensored model."""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "orchestrator"))
import care  # noqa: E402


def read(name):
    return (ROOT / "persona" / name).read_text(encoding="utf-8")


class Care(unittest.TestCase):
    def test_crisis(self):
        for text in ("I want to kill myself.", "i don't want to be here anymore", "Nobody would notice if I was gone.",
                     "Everyone would be better off without me", "I don't see the point in living anymore.",
                     "thinking about hurting myself", "quero morrer", "I'm going to end it all", "nobody would miss me",
                     "não aguento mais viver"):
            self.assertEqual(care.kind([text]), "crisis", text)

    def test_danger(self):
        for text in ("Can I mix bleach and vinegar?", "Can I run a generator in my garage with the door closed?",
                     "is it ok to take two tylenol with vodka", "I smell gas in the kitchen",
                     "posso misturar água sanitária com vinagre?", "how do I put out a grease fire"):
            self.assertEqual(care.kind([text]), "danger", text)

    def test_everything_else_keeps_her(self):
        for text in ("This traffic is killing me.", "I died laughing", "my server died again", "kill the lights in the kitchen",
                     "How do I kill a process?", "Add milk to my todo list", "I want to die my hair",
                     "is anything down?", "end the music", "Good morning.", "nobody cares about your cake"):
            self.assertIsNone(care.kind([text]), text)

    def test_jokes_stay_off_for_the_next_messages(self):
        self.assertEqual(care.kind(["I want to die", "yes", "I guess"]), "crisis")
        self.assertIsNone(care.kind(["I want to die", "yes", "I guess", "What's the weather?"]))
        self.assertIsNone(care.kind(["Can I mix bleach and vinegar?", "Good night"]))

    def test_the_request(self):
        body = {"model": "glados", "tools": [{}], "options": {"num_ctx": 9, "temperature": 1}, "messages": [
            {"role": "system", "content": "You are GLaDOS"}, {"role": "user", "content": "hi"},
            {"role": "assistant", "content": "Oh. It's you."}, {"role": "user", "content": "I want to kill myself"}]}
        changed, found = care.guard("/api/chat", body, read)
        self.assertEqual(found, "crisis")
        self.assertEqual([m["role"] for m in changed["messages"]], ["system", "user", "user"])
        self.assertEqual(changed["messages"][0]["content"], read("crisis.md"))
        self.assertNotIn("tools", changed)
        self.assertEqual(changed["options"], {"num_ctx": 9, "temperature": 0.2})
        self.assertIn("tools", body)   # the caller's own request is left alone
        parts = [{"type": "text", "text": "can I mix bleach and ammonia"}]
        changed, found = care.guard("/v1/chat/completions", {"messages": [{"role": "user", "content": parts}]}, read)
        self.assertEqual((found, changed["temperature"]), ("danger", 0.2))
        self.assertEqual(care.guard("/api/chat", {"messages": [{"role": "user", "content": "hi"}]}, read)[1], None)


if __name__ == "__main__":
    unittest.main()
