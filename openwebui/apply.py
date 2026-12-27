#!/usr/bin/env python3
"""Push GLaDOS's chat config (chat.toml plus persona/) into Open WebUI.

  apply.py --print    show what would be sent, contact nothing
  apply.py            create or update the two models and the router
  apply.py --voice    only set the speech settings from voice.toml
  apply.py --default  only make her the model that new chats start with

Needs OPENWEBUI_URL and OPENWEBUI_API_KEY (an admin's key). Set TODO_TOKEN and
MUSIC_TOKEN as well to give her the todo list and the music. Only the ids named
in chat.toml are touched; other models and routers are left alone. The speech
settings are shared by every model, so --voice is separate.
Python 3.11+, standard library only.
"""

import argparse
import json
import os
import re
import sys
import tomllib
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MIN_VERSION = (0, 13, 5)  # first release with router models


def load_config(path):
    with open(path, "rb") as f:
        config = tomllib.load(f)
    re.compile(config["router"]["code_pattern"], re.IGNORECASE)
    return config


def build_model(section, tools, tokens):
    prompts = list(section["prompt"])
    for name, tool in tools.items():
        prompt = tool.get("prompt" if name in tokens else "prompt_off")
        prompts += [prompt] if prompt else []
    system = "\n\n".join((ROOT / p).read_text(encoding="utf-8").strip() for p in prompts)
    return {
        "id": section["id"],
        "name": section["name"],
        "base_model_id": section["base_model"],
        "params": {**section.get("params", {}), "system": system},
        # Hidden from the model picker; the router is the one to pick.
        # Open WebUI's built-in tools stay off: she isn't told about them, and
        # their definitions would eat into an 8k context.
        "meta": {
            "description": section["description"],
            "hidden": True,
            "capabilities": {"builtin_tools": False},
            "toolIds": [f"server:{tools[name]['id']}" for name in tools if name in tokens],
        },
        "is_active": True,
    }


def build_router(config):
    router = config["router"]
    return {
        "id": router["id"],
        "name": router["name"],
        "meta": {
            "description": router["description"],
            "routes": [
                {"model_id": config["code"]["id"], "pattern": router["code_pattern"]},
                {"model_id": config["chat"]["id"]},
            ],
        },
        "config": {},
    }


def build_tool_server(tool, token):
    # Without access grants, only Open WebUI admins can use it.
    return {
        "url": tool["url"].rstrip("/"),
        "path": "openapi.json",
        "type": "openapi",
        "auth_type": "bearer",
        "key": token,
        "headers": tool.get("headers") or {},
        "config": {"enable": True},
        "info": {"id": tool["id"], "name": tool["name"], "description": tool["name"]},
    }


def build_audio(voice, current):
    """The current speech settings with voice.toml's on top. The endpoint wants the full set."""
    audio = {}
    for part in ("tts", "stt"):
        ours = {
            **voice[part],
            "OPENAI_API_BASE_URL": voice["speech_url"].rstrip("/"),
            "OPENAI_API_KEY": "unused",  # the orchestrator has no login; never send it a real key
        }
        audio[part] = {**current.get(part, {}), **ours}
    # Extra request parameters meant for the previous provider.
    audio["tts"]["OPENAI_PARAMS"] = {}
    return audio


def call(base_url, key, method, path, body=None):
    request = urllib.request.Request(
        base_url.rstrip("/") + path,
        method=method,
        data=None if body is None else json.dumps(body).encode(),
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            return json.load(response)
    except urllib.error.HTTPError as e:
        sys.exit(f"{method} {path} failed: {e.code} {e.read().decode(errors='replace')[:500]}")
    except urllib.error.URLError as e:
        sys.exit(f"Cannot reach {base_url}: {e.reason}")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--config", type=Path, default=Path(__file__).with_name("chat.toml"))
    parser.add_argument("--print", action="store_true", dest="show", help="print the payloads and exit")
    parser.add_argument("--voice", action="store_true", help="set the speech settings instead of the chat models")
    parser.add_argument("--default", action="store_true", help="make her the model that new chats start with")
    parser.add_argument("--voice-config", type=Path, default=Path(__file__).with_name("voice.toml"))
    args = parser.parse_args()

    if args.voice:
        apply_voice(args)
    elif args.default:
        apply_default(args)
    else:
        apply_chat(args)


def connect():
    url, key = os.environ.get("OPENWEBUI_URL"), os.environ.get("OPENWEBUI_API_KEY")
    if not url or not key:
        sys.exit("Set OPENWEBUI_URL and OPENWEBUI_API_KEY.")
    return url, key


def apply_voice(args):
    with open(args.voice_config, "rb") as f:
        voice = tomllib.load(f)
    if args.show:
        print(json.dumps(build_audio(voice, {}), indent=2))
        return
    url, key = connect()
    current = call(url, key, "GET", "/api/v1/audio/config")
    call(url, key, "POST", "/api/v1/audio/config/update", build_audio(voice, current))
    print("Done. Reload Open WebUI, open a GLaDOS chat and press the call button.")


def apply_default(args):
    router = load_config(args.config)["router"]
    if args.show:
        print(json.dumps({"DEFAULT_MODELS": router["id"]}, indent=2))
        return
    url, key = connect()
    current = call(url, key, "GET", "/api/v1/configs/models")
    # The endpoint wants the full set. The pinned models and their order stay as they are.
    call(url, key, "POST", "/api/v1/configs/models", {**current, "DEFAULT_MODELS": router["id"]})
    print(f"Done. New chats start with \"{router['name']}\". Before: {current.get('DEFAULT_MODELS') or 'no default'}.")


def exists(base_url, key, model_id):
    """Whether Open WebUI has a model of its own (Workspace > Models) with this id."""
    found = call(base_url, key, "GET", "/api/v1/models/export")
    return any(m["id"] == model_id for m in found)


def apply_chat(args):
    config = load_config(args.config)
    tools = config["tools"]
    tokens = {name: os.environ[tool["token"]] for name, tool in tools.items() if os.environ.get(tool["token"])}
    models = [build_model(config[part], tools, tokens) for part in ("chat", "code")]
    router = build_router(config)

    if args.show:
        print(json.dumps({"models": models, "router": router}, indent=2, ensure_ascii=False))
        return

    url, key = connect()
    version = call(url, key, "GET", "/api/version")["version"]
    if tuple(int(n) for n in re.findall(r"\d+", version)[:3]) < MIN_VERSION:
        sys.exit(f"Open WebUI {version} has no router models; update to {'.'.join(map(str, MIN_VERSION))} or later.")

    available = {m["id"] for m in call(url, key, "GET", "/api/models/base")["data"]}
    missing = [m["base_model_id"] for m in models if m["base_model_id"] not in available]
    if missing:
        sys.exit(f"Open WebUI doesn't list: {', '.join(missing)}. Pull or import them, or edit {args.config.name}.")

    if exists(url, key, router["id"]):
        sys.exit(f"Open WebUI already has a model with the id \"{router['id']}\", from an earlier setup. Export it if you want "
                 "to keep it, delete it under Workspace > Models, and run this again.")

    # Also a full list, so keep the others. Without a token, ours is taken out.
    servers = call(url, key, "GET", "/api/v1/configs/tool_servers")["TOOL_SERVER_CONNECTIONS"]
    our_ids = {tool["id"] for tool in tools.values()}
    others = [s for s in servers if (s.get("info") or {}).get("id") not in our_ids]
    ours = [build_tool_server(tools[name], token) for name, token in tokens.items()]
    for server in ours:
        call(url, key, "POST", "/api/v1/configs/tool_servers/verify", server)  # stops here if it can't be reached
    # Open WebUI remembers a tool's list of actions until this is sent, so send it even if the connection is the same.
    if ours or servers != others:
        call(url, key, "POST", "/api/v1/configs/tool_servers", {"TOOL_SERVER_CONNECTIONS": others + ours})

    call(url, key, "POST", "/api/v1/models/import", {"models": models})

    # The endpoint replaces the whole list, so keep the routers that aren't ours.
    routers = call(url, key, "GET", "/api/v1/configs/router_models")["ROUTER_MODELS"]
    routers = [r for r in routers if r["id"] != router["id"]] + [router]
    call(url, key, "POST", "/api/v1/configs/router_models", {"ROUTER_MODELS": routers})
    state = ", ".join(f"{name} {'on' if name in tokens else 'off (' + tool['token'] + ' is not set)'}" for name, tool in tools.items())
    print(f"Done. Pick \"{router['name']}\" in Open WebUI. Tools: {state}.")


if __name__ == "__main__":
    main()
