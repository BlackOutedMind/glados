# Orchestrator

The one address that everything else talks to. It runs on the management server, does no heavy work and uses about 70 MB of memory.

| Port | What |
| --- | --- |
| 11434 | Ollama's API (`/api/...`), OpenAI's (`/v1/...`), speech, and a small web page to talk to her |
| 8765 | the same |
| 10200 | Wyoming speech, for Home Assistant |
| 10300 | Wyoming speech-to-text, for Home Assistant |

## Install

Set up `node/` and `voice/` on at least one GPU machine first. Then, in this folder on the management server:

```bash
docker compose up -d --build
curl -s http://localhost:11434/orchestrator/status
python3 benchmark.py http://localhost:11434
```

`benchmark.py` times a chat, a tool call, speech and hearing, and changes nothing.

## What it does

- **Chat** goes to the first free machine in `LLM_NODES`. If one is busy, off or doesn't answer, the next one gets it.
- **Speech** goes to the first machine in `VOICE_NODES` whose voice is running. With none, callers get status 503 with `X-Voice-Offline: 1`.
- **Models:** `glados` adds her personality to the shared model. Names in `EXACT_MODELS` are used as they are. Any other name gets the shared model, so one caller can't push another's model out of GPU memory. The header `X-AI-Exact-Model: 1` overrides that.
- **A new `LLM_MODEL`** is downloaded by each machine while the old one keeps answering.
- **Written-out tool calls:** Gemma sometimes writes `add_todo{item: "milk"}` as text and then claims it's done. On `/api/chat` this is turned into a real tool call. If the call was already made, only the text is removed, so nothing runs twice.
- **Memory:** a caller's `keep_alive` is ignored. `OLLAMA_KEEP_ALIVE` in `node/.env` decides how long a model stays loaded.
- **Changing models** (pull, delete, create) is refused from the network. Do it on the machine: `docker compose exec ollama ollama pull <model>` in `node/`.

## Settings

In `.env` beside `compose.yaml`:

| Variable | Default | Meaning |
| --- | --- | --- |
| `NODES` | `tesla=192.168.1.140,desktop=192.168.1.90` | GPU machines, best for chat first |
| `LLM_NODES` | all of `NODES` | Order for chat |
| `VOICE_NODES` | `desktop,tesla` | Order for speech |
| `LLM_MODEL` | `gemma4:e4b-it-qat` | The shared model |
| `EXACT_MODELS` | `k2-horizon:7b` | Other models that may be asked for by name |
| `LLM_NUM_CTX` | `8192` | Context size for everyone. Set the same in `node/.env` |
| `STYLE_DIR` | `./style` | Folder with `glados_lines.txt` |
| `TZ` | `UTC` | Time zone she tells the time in |

## Teach her how she talks

`learn.py` collects lines from web pages, text files and subtitled videos into `style/glados_lines.txt`:

```bash
python3 learn.py https://example.com/quotes lines.txt
```

Up to 40 of them, spread through the file, go into her prompt. Delete the bad ones by hand. The file is not committed: the lines belong to whoever wrote them.
