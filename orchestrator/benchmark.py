#!/usr/bin/env python3
"""Check and time a running setup: chat, tool use, speech, speech-to-text.

  benchmark.py [http://192.168.1.110:11434]

Changes nothing: the lamp in the tool test doesn't exist. Standard library only.
"""

import io
import json
import re
import sys
import time
import urllib.error
import urllib.request
import uuid
import wave

BASE = (sys.argv[1] if len(sys.argv) > 1 else "http://192.168.1.110:11434").rstrip("/")
SENTENCE = "The enrichment center reminds you that the weighted companion cube cannot speak."
LAMP = {"type": "function", "function": {
    "name": "set_lamp", "description": "Turn a lamp on or off.",
    "parameters": {"type": "object", "required": ["room", "on"], "properties": {
        "room": {"type": "string"}, "on": {"type": "boolean"}}}}}
TOOL_TESTS = [("Turn on the kitchen lamp.", "kitchen", True), ("Lights out in the bedroom, please.", "bedroom", False),
              ("It's dark in the office. Fix that.", "office", True), ("Good morning.", None, None)]


def post(path, body, content_type="application/json"):
    data = body if isinstance(body, bytes) else json.dumps(body).encode()
    request = urllib.request.Request(BASE + path, data=data, headers={"Content-Type": content_type})
    start = time.monotonic()
    with urllib.request.urlopen(request, timeout=300) as r:
        return r.read(), time.monotonic() - start, r.headers


def chat():
    messages = [{"role": "user", "content": "Explain in four sentences why cake is important to science."}]
    raw, seconds, headers = post("/api/chat", {"model": "glados", "messages": messages, "stream": False})
    answer = json.loads(raw)
    rate = answer["eval_count"] / (answer["eval_duration"] / 1e9)
    print(f"Chat     {seconds:5.1f} s on {headers['X-AI-Node']} with {answer['model']}, {rate:.0f} tokens/s")
    print("        ", answer["message"]["content"].strip())


def tools():
    right = 0
    for text, room, on in TOOL_TESTS:
        body = {"model": "glados", "stream": False, "tools": [LAMP],
                "messages": [{"role": "system", "content": "You control the lamps with set_lamp. For a request about a "
                              "lamp, call the tool before you say anything. Otherwise just talk."},
                             {"role": "user", "content": text}]}
        calls = json.loads(post("/api/chat", body)[0])["message"].get("tool_calls") or []
        got = [c["function"]["arguments"] for c in calls]
        ok = not got if room is None else len(got) == 1 and room in got[0].get("room", "").lower() and got[0].get("on") is on
        right += ok
        if not ok:
            print(f"         {text!r}: {got}")
    print(f"Tools    {right} of {len(TOOL_TESTS)} right")


def voice():
    try:
        wav, seconds, _ = post("/v1/audio/speech", {"input": SENTENCE})
        with wave.open(io.BytesIO(wav)) as w:
            print(f"Speech   {seconds:5.1f} s for {w.getnframes() / w.getframerate():.1f} s of audio")
        edge = uuid.uuid4().hex
        form = (f'--{edge}\r\nContent-Disposition: form-data; name="file"; filename="a.wav"\r\n\r\n').encode() + wav
        raw, seconds, _ = post("/v1/audio/transcriptions", form + f"\r\n--{edge}--\r\n".encode(),
                               f"multipart/form-data; boundary={edge}")
    except urllib.error.HTTPError as e:
        print("Voice   ", e.read().decode())
        return
    text = json.loads(raw)["text"]
    same = re.sub(r"\W", "", text).lower() == re.sub(r"\W", "", SENTENCE).lower()
    print(f"Hearing  {seconds:5.1f} s, {'every word right' if same else 'heard: ' + text}")


for step in (chat, tools, voice):
    step()
