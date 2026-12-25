"""Her personality, for callers that ask for the model "glados".

Open WebUI's own models carry their prompt themselves (openwebui/chat.toml) and
don't come through here.
"""

import datetime
import os
from pathlib import Path

NAMES = {"glados", "glados:latest", "default", "default:latest"}
OPTIONS = {"temperature": 0.3, "top_p": 0.95, "top_k": 64}  # as in openwebui/chat.toml

VOICE_OFF_NOTE = "Your voice is offline at the moment, so this conversation is text only. Mention it only if asked."


def read_lines(path, limit):
    """Up to `limit` of her collected lines (learn.py), spread evenly through the file."""
    try:
        lines = [line.strip() for line in Path(path).read_text(encoding="utf-8").splitlines() if line.strip()]
    except OSError:
        return []
    if len(lines) <= limit:
        return lines
    return [lines[i * len(lines) // limit] for i in range(limit)]


class Persona:
    def __init__(self, folder, style_file=None, style_lines=40, voice_off_note=VOICE_OFF_NOTE):
        self.folder = Path(folder)
        self.style_file, self.style_lines = style_file, style_lines
        self.voice_off_note = voice_off_note

    def _read(self, name):
        text = (self.folder / name).read_text(encoding="utf-8").strip()
        now = datetime.datetime.now()  # TZ sets the time zone
        for placeholder, value in {
            "{{CURRENT_WEEKDAY}}": now.strftime("%A"),
            "{{CURRENT_DATE}}": now.strftime("%Y-%m-%d"),
            "{{CURRENT_TIME}}": now.strftime("%H:%M"),
        }.items():
            text = text.replace(placeholder, value)
        return text

    def system(self, client_text="", has_tools=False, voice_on=True):
        """Her prompt, then the caller's. The date is last, so Ollama can reuse what's before it."""
        parts = [self._read("glados.md")]
        if self.style_file:
            lines = read_lines(self.style_file, self.style_lines)
            if lines:
                parts.append("Things you have said before. Match the manner, don't quote them:\n" + "\n".join(lines))
        if not voice_on:
            parts.append(self.voice_off_note)
        if client_text:
            # The caller describes what she can do there, and brings the date if it matters.
            parts.append(client_text)
        elif not has_tools:
            parts += [self._read("capabilities.md"), self._read("todo-off.md")]
        return "\n\n".join(parts)

    def apply(self, path, body, voice_on):
        """Put her prompt into an Ollama or OpenAI request."""
        has_tools = bool(body.get("tools"))
        if path == "/api/generate":
            if body.get("prompt"):
                body["system"] = self.system(body.get("system") or "", has_tools, voice_on)
        else:
            messages = [m for m in body.get("messages") or [] if isinstance(m, dict)]
            if not messages:
                return body  # only loads the model
            theirs = "\n\n".join(str(m.get("content") or "") for m in messages if m.get("role") == "system").strip()
            others = [m for m in messages if m.get("role") != "system"]
            body["messages"] = [{"role": "system", "content": self.system(theirs, has_tools, voice_on)}, *others]
        if path.startswith("/v1/"):
            for name in ("temperature", "top_p"):
                body.setdefault(name, OPTIONS[name])
            body.setdefault("reasoning_effort", "none")
        else:
            body["options"] = {**OPTIONS, **(body.get("options") or {})}
            body.setdefault("think", False)
        return body
