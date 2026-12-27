#!/usr/bin/env python3
"""What the original makes of some texts, for ReadingTest.kt to compare. See README.md.

  readings.py FOLDER TEXT... > readings.tsv

FOLDER is the one phone/convert.py makes for Termux. Every line of the TEXT files is one text.
"""

import sys
from pathlib import Path

PHONE = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(PHONE), str(PHONE.parent / "voice")]
from frontend import Frontend  # noqa: E402
from speech_text import clean, sentences  # noqa: E402


def row(read, text):
    text = text.replace("\t", " ").replace("\\n", "n")
    cleaned = clean(text)
    found = "|".join(";".join(",".join(map(str, reading[name].reshape(-1))) for name in ("ids", "sounds", "tones", "token"))
                     for reading in map(read, sentences(cleaned)))
    return "\t".join([text, cleaned.replace("\n", "\\n"), found])


if __name__ == "__main__":
    if len(sys.argv) < 3:
        sys.exit(__doc__)
    read = Frontend(sys.argv[1])
    for file in sys.argv[2:]:
        for line in filter(str.strip, Path(file).read_text().splitlines()):
            print(row(read, line))
