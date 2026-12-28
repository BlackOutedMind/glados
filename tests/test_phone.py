"""Run with: python3 -m unittest discover tests

Only what works without the models. Needs numpy and is skipped without it.
"""

import sys
import unittest
from pathlib import Path

try:
    import numpy as np
except ImportError:
    raise unittest.SkipTest("numpy is not installed")

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "phone"))
from frontend import Pronounce, Tokenizer, blanks  # noqa: E402


class Reading(unittest.TestCase):
    def test_tokenizer_takes_the_likeliest_cut(self):
        pieces = [["▁", -5.0], ["▁he", -3.0], ["▁hello", -4.0], ["llo", -3.0], ["l", -9.0], ["o", -9.0], [".", -2.0]]
        tokenizer = Tokenizer(pieces)
        self.assertEqual(tokenizer.tokenize("hello."), ["▁hello", "."])
        self.assertEqual(tokenizer.tokenize("  hello   hel. "), ["▁hello", "▁he", "l", "."])
        self.assertEqual(tokenizer.tokenize("  "), [])

    def test_quotes_are_not_part_of_a_word(self):
        say = Pronounce({"edit": ["EH1", "D"], "o'clock": ["AH0"]}, [], {})
        self.assertEqual(say("'Edit'."), ["'", "EH1", "D", "'", "."])
        self.assertEqual(say("o'clock..."), ["AH0", "..."])
        self.assertEqual(say("^"), [])

    def test_blanks(self):
        np.testing.assert_array_equal(blanks([5, 6]), [[0, 5, 0, 6, 0]])


if __name__ == "__main__":
    unittest.main()
