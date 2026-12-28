"""What the bot remembers between restarts: state.json, and each server's memes."""

import json
import os
from pathlib import Path


def read_json(path, default):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return default


def write_json(path, value):
    """Replace the file in one step, so a crash can't leave half of it."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(temporary, path)


class State:
    """state.json. Any field may be missing; ones this version doesn't know are kept."""

    def __init__(self, path):
        self.path = Path(path)
        self.data = read_json(self.path, {})
        self.data.setdefault("guilds", {})

    def guild(self, guild_id):
        return self.data["guilds"].setdefault(str(guild_id), {})

    def save(self):
        write_json(self.path, self.data)
