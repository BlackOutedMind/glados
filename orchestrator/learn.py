#!/usr/bin/env python3
"""Collect things she has said, as examples of how she talks.

  learn.py https://example.com/quotes notes.txt "https://www.youtube.com/watch?v=..."

Takes web pages, text files and videos with subtitles (videos need yt-dlp).
Lines go to style/glados_lines.txt, without repeats; the orchestrator spreads a
few of them into her prompt. That file stays on your machine: git ignores it,
as the lines belong to whoever wrote them. Read it through and delete the rubbish.
Python 3.11+, standard library only.
"""

import argparse
import html.parser
import json
import re
import subprocess
import tempfile
import urllib.parse
import urllib.request
from pathlib import Path

OUT = Path(__file__).with_name("style") / "glados_lines.txt"
VIDEO_HOSTS = ("youtube.com", "youtu.be", "vimeo.com")
MIN_WORDS, MAX_CHARS = 4, 300


class PageText(html.parser.HTMLParser):
    """The text of a page, one line per paragraph, list item or table cell."""
    BLOCKS = {"p", "li", "td", "th", "dd", "dt", "blockquote", "div", "br", "tr", "h1", "h2", "h3", "h4"}
    HIDDEN = {"script", "style", "nav", "header", "footer", "noscript"}

    def __init__(self):
        super().__init__()
        self.parts, self.hidden = [], 0

    def handle_starttag(self, tag, attrs):
        self.hidden += tag in self.HIDDEN
        if tag in self.BLOCKS:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in self.HIDDEN and self.hidden:
            self.hidden -= 1
        if tag in self.BLOCKS:
            self.parts.append("\n")

    def handle_data(self, data):
        if not self.hidden:
            self.parts.append(re.sub(r"\s+", " ", data))


def page_lines(source):
    request = urllib.request.Request(source, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(request, timeout=30) as r:
        parser = PageText()
        parser.feed(r.read().decode(r.headers.get_content_charset() or "utf-8", errors="replace"))
    return "".join(parser.parts).splitlines()


def video_lines(source):
    with tempfile.TemporaryDirectory() as folder:
        subprocess.run(["yt-dlp", "--skip-download", "--write-subs", "--write-auto-subs", "--sub-langs", "en.*,en",
                        "--sub-format", "json3", "-o", folder + "/%(id)s", source], check=True)
        files = sorted(Path(folder).glob("*.json3"), key=lambda p: len(p.name))
        if not files:
            raise SystemExit(f"No English subtitles: {source}")
        text = "".join(seg.get("utf8", "") for event in json.loads(files[0].read_text())["events"]
                       for seg in event.get("segs", []))
    return re.split(r"(?<=[.!?])\s+", re.sub(r"\s+", " ", text))


def read(source):
    if not re.match(r"https?://", source):
        return Path(source).read_text(encoding="utf-8").splitlines()
    host = urllib.parse.urlsplit(source).hostname or ""
    if any(host == h or host.endswith("." + h) for h in VIDEO_HOSTS):
        return video_lines(source)
    return page_lines(source)


def tidy(line):
    """One of her lines, or None if it is something else."""
    line = re.sub(r"\[[^\]]*\]|\([^)]*\)", "", line)                 # [sound], (note)
    speaker = re.match(r"\s*([A-Z][\w .'-]{0,24}):\s+", line)
    if speaker:
        if speaker[1].strip().lower() != "glados":
            return None
        line = line[speaker.end():]
    line = re.sub(r"\s+", " ", line).strip(" \"“”*•-–")
    if len(line) > MAX_CHARS or len(line.split()) < MIN_WORDS or not re.search(r"[.!?…]$", line):
        return None
    return line


def key(line):
    return re.sub(r"\W+", " ", line).strip().lower()


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("source", nargs="+")
    parser.add_argument("--out", type=Path, default=OUT)
    args = parser.parse_args()
    known = args.out.read_text(encoding="utf-8").splitlines() if args.out.exists() else []
    seen, new = {key(line) for line in known}, []
    for source in args.source:
        before = len(new)
        for line in filter(None, map(tidy, read(source))):
            if key(line) not in seen:
                seen.add(key(line))
                new.append(line)
        print(f"{len(new) - before} new lines from {source}")
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text("\n".join(known + new) + "\n", encoding="utf-8")
    print(f"{args.out} now has {len(known) + len(new)} lines.")


if __name__ == "__main__":
    main()
