# GLaDOS

A sarcastic assistant for a homelab: chat, voice, a Discord bot, music, a todo list, reminders, your calendar and Home Assistant, all on your own machines.

| Folder | Runs on | Does |
| --- | --- | --- |
| [`orchestrator/`](orchestrator/README.md) | management server | One address for chat and speech. Picks a machine that is free |
| [`node/`](node/README.md) | each GPU machine | Ollama, and a small service that says whether the machine is free |
| [`voice/`](voice/README.md) | each GPU machine | Her speech and her hearing |
| [`phone/`](phone/README.md) | an Android phone | Optional: her speech on a fast phone, so no computer has to do it, and an app that also listens and shows her |
| [`openwebui/`](openwebui/README.md) | management script | Her personality, tools and speech settings for Open WebUI |
| [`bot/`](bot/README.md) | management server | Discord: talk, calls, game nights, memes, reminders, and Grafana's critical alerts |
| [`music/`](music/README.md) | Tesla P4 VM | Music from the library, Spotify and the radio |
| [`todo/`](todo/README.md) | Tesla P4 VM | Your Home Assistant to-do lists, reminders, Google Calendar, the weather, the receiver, shows on the Fire TV, computers and consoles, how the servers are doing, and movie and show requests, for chat and Discord |
| [`grafana/`](grafana/README.md) | management script | Critical alerts for her to pass on, and her view of the servers |
| [`homeassistant/`](homeassistant/README.md) | Home Assistant | Voice assistant, with scripts for music, tasks, the weather, the receiver, shows, computers, consoles, servers, and movie and show requests |
| [`caddy/`](caddy/README.md) | management server | HTTPS at home, for the microphone |
| [`hosts/desktop/`](hosts/desktop) | desktop | Notices when you use the desktop, so she leaves its GPU alone |
| [`persona/`](persona) | | Her prompts |

[`config/hosts.yaml`](config/hosts.yaml) lists the machines, addresses and ports.

## How the work is split

Chat goes to the Tesla P4 first and speech to the desktop first, so with both free each does one. While the desktop is in use, the P4 does everything, with speech on its CPU. If the P4 is off, the desktop does everything. With a phone in `VOICE_NODES`, speech goes there first and hearing stays on the other two.

## Install order

1. `node/` and `voice/` on the Tesla P4 VM, then on the desktop
2. `orchestrator/` on the management server, then check it with `orchestrator/benchmark.py`
3. `music/` on the Tesla P4 VM, the to-do lists from `homeassistant/`, then `todo/` on the Tesla P4 VM
4. `openwebui/apply.py`
5. `phone/`, if you have a fast spare phone
6. `bot/`, `homeassistant/` and, if you want it, `caddy/`

## Security

The orchestrator, node and voice ports have no login. Anyone on your network can talk to her, but not change or delete models. Keep these ports off the internet. The todo list, the music and the alerts need a token.

Settings and secrets go in `.env` files, which git ignores.

## Tests

```bash
pip install -r orchestrator/requirements.txt -r music/requirements.txt -r bot/requirements.txt
python3 -m unittest discover tests
```

Python 3.13. Tests whose packages are missing are skipped.
