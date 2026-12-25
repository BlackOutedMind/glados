"""Run with: python3 -m unittest discover tests"""

import importlib.util
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "voice"))
import speech_text  # noqa: E402
from speech_text import MAX_CHARS, clean, sentences  # noqa: E402

spec = importlib.util.spec_from_file_location("apply", ROOT / "openwebui" / "apply.py")
apply = importlib.util.module_from_spec(spec)
spec.loader.exec_module(apply)


class SpeechText(unittest.TestCase):
    def test_clean(self):
        for text, spoken in {
            "**Oh.** It's _you_.": "Oh. It's you.",
            "See [the docs](http://x.y/z) now": "See the docs now",
            "Before ```rm -rf /``` after": "Before after",
            "- one\n- two": "one\ntwo",
            "It is 21°C at 98%.": "It is 21 degrees Celsius at 98 percent.",
            "At 8:05, 8:45 and 9:00": "At 8 oh 5, 8 45 and 9 o'clock",
            "Host 192.168.1.90": "Host 192 dot 168 dot 1 dot 90",
            "Café 😀 olá": "Cafe ola",
            "I am GLaDOS.": "I am Glad oss.",
            "3.5 is a number": "3.5 is a number",
            "Look at https://x.y/z?a=1.": "Look at a link.",
            "*sighs* Oh. It's you. (laughs darkly) Good.": "Oh. It's you. Good.",
            "That is *really* bad (about ten).": "That is really bad (about ten).",
            'add_todo{"item": "milk"}': speech_text.TOOL_TEXT_SPOKEN,
            '<tool_call>{"name": "x"}</tool_call>': speech_text.TOOL_TEXT_SPOKEN,
        }.items():
            with self.subTest(text):
                self.assertEqual(clean(text), spoken)

    def test_sentences(self):
        self.assertEqual(sentences("Oh. It's you!\nHello"), ["Oh.", "It's you!", "Hello"])
        self.assertEqual(sentences("... 😀 !"), [])
        long = sentences("word " * 200)
        self.assertTrue(all(0 < len(p) <= MAX_CHARS for p in long))
        self.assertEqual(" ".join(long).split(), ["word"] * 200)
        self.assertEqual("".join(sentences("x" * 1000)), "x" * 1000)


class OpenWebuiVoice(unittest.TestCase):
    def test_keeps_other_settings_but_not_the_old_key(self):
        voice = {"bridge_url": "http://b/v1/", "tts": {"ENGINE": "openai"}, "stt": {"ENGINE": "openai"}}
        current = {
            "tts": {"ENGINE": "azure", "OPENAI_API_KEY": "secret", "OPENAI_PARAMS": {"speed": 2}, "API_KEY": "kept"},
            "stt": {"WHISPER_MODEL": "base"},
        }
        audio = apply.build_audio(voice, current)
        self.assertEqual(audio["tts"]["OPENAI_API_BASE_URL"], "http://b/v1")
        self.assertEqual(audio["tts"]["ENGINE"], "openai")
        self.assertEqual(audio["tts"]["API_KEY"], "kept")
        self.assertEqual(audio["tts"]["OPENAI_PARAMS"], {})
        self.assertEqual(audio["stt"]["WHISPER_MODEL"], "base")
        self.assertNotIn("secret", json.dumps(audio))


if __name__ == "__main__":
    unittest.main()
