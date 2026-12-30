# Orchestrator

The one address that everything else talks to. It runs on the management server, does no heavy work and uses about 70 MB of memory.

| Port | What |
| --- | --- |
| 11434 | Ollama's API (`/api/...`), OpenAI's (`/v1/...`), speech, and a small web page to talk to her |
| 8765 | the same |
| 10200 | Wyoming speech, for Home Assistant. Beeps after a question, since its phones then listen for an answer without a sound of their own |
| 10300 | Wyoming speech-to-text, for Home Assistant |

## Install

Set up `node/` and `voice/` on at least one GPU machine first. Then, in this folder on the management server:

```bash
mkdir -p data      # yourself, so that it belongs to you and not to root
docker compose up -d --build
curl -s http://localhost:11434/orchestrator/status
python3 benchmark.py http://localhost:11434
```

`benchmark.py` times a chat, a tool call, speech and hearing, and changes nothing.

## What it does

- **Chat** goes to the first free machine in `LLM_NODES`. If one is busy, off or doesn't answer, the next one gets it.
- **Speech** is made sentence by sentence, and a long first sentence in parts between its commas, so Home Assistant starts playing a long answer while she is still thinking of the rest. Each sentence goes to the first machine in `VOICE_NODES` whose voice answers. If that takes longer than 3 seconds plus 1 for every 20 letters, the next machine gets the sentence too and the first to finish is used. The slow one then comes last for a minute. A machine that stops halfway is replaced for the rest. When you call her again before Home Assistant has all of her last answer, the new answer goes first. With none, callers get status 503 with `X-Voice-Offline: 1`, and Home Assistant gets an error. Never silence: Home Assistant keeps every sound and would play the silence again for the same sentence.
- **The log** (`docker compose logs orchestrator`) shows how long each step took: hearing, reading the question, writing the answer, and each spoken sentence. These lines have numbers only, not what was said.
- **Models:** `glados` adds her personality to the shared model. Names in `EXACT_MODELS` are used as they are. Any other name gets the shared model, so one caller can't push another's model out of GPU memory. The header `X-AI-Exact-Model: 1` overrides that.
- **Safety:** the shared model is uncensored and gets some dangerous questions wrong, whatever her prompt says. `care.py` recognizes two kinds of messages by their words, in English and Portuguese, for every caller of the shared model. If somebody may want to hurt themselves, `persona/crisis.md` replaces her personality for that message and the next two. For poison, medicine, gas and electricity, `persona/danger.md` does. The log says when it happened, not what was said. It can't catch everything, so don't rely on her for safety.
- **A new `LLM_MODEL`** is downloaded by each machine while the old one keeps answering.
- **Written-out tool calls:** Gemma sometimes writes `add_todo{item: "milk"}` as text and then claims it's done. On `/api/chat` this is turned into a real tool call. If the call was already made, only the text is removed, so nothing runs twice.
- **Memory:** a caller's `keep_alive` is ignored. `OLLAMA_KEEP_ALIVE` in `node/.env` decides how long a model stays loaded.
- **Loaded or not:** `llm_loaded` in `/orchestrator/status` says whether the machine that gets the next chat has the shared model in GPU memory. The Discord bot shows it as online or away.
- **Usual hours:** it learns when you use her and loads the shared model 10 minutes before, on the first machine of `LLM_NODES`, then keeps it loaded until the hour is over. It needs a week first. An hour is usual if you used her then on half of the last four same weekdays (at least twice) or on half of the last 14 days. It never does this while the machine is busy or has another model loaded. Only dates and hours are kept, in `data/habits.json`. `/orchestrator/status` shows them under `preload`. Delete the file to start over.
- **Changing models** (pull, delete, create) is refused from the network. Do it on the machine: `docker compose exec ollama ollama pull <model>` in `node/`.

## Settings

In `.env` beside `compose.yaml`:

| Variable | Default | Meaning |
| --- | --- | --- |
| `NODES` | `tesla=192.168.1.140,desktop=192.168.1.90` | Machines, best for chat first |
| `LLM_NODES` | all of `NODES` | Order for chat. Set it if `NODES` has a machine that only speaks, such as a [phone](../phone/README.md) |
| `VOICE_NODES` | `desktop,tesla` | Order for speech |
| `HOME_HEARING` | `parakeet` | Speech-to-text for Home Assistant. `whisper` goes back to the one that Discord and Open WebUI always use |
| `LLM_MODEL` | `hf.co/llmfan46/gemma-4-E4B-it-ultra-uncensored-heretic-GGUF:Q4_K_M` | The shared model |
| `EXACT_MODELS` | `k2-horizon:7b` | Other models that may be asked for by name |
| `LLM_NUM_CTX` | `12288` | Context size for the shared model. Set the same in `node/.env`. In long talks the oldest turns are left out, so that there is always room for an answer |
| `EXACT_NUM_CTX` | `8192` | Context size for `EXACT_MODELS` |
| `PRELOAD` | `1` | `0` stops it from learning your hours and loading her early |
| `PRELOAD_MINUTES` | `10` | How long before a usual hour |
| `PRELOAD_IGNORE` | `qwen3.5:9b` | Model names that programs ask for, which don't count as you using her |
| `ORCHESTRATOR_DATA` | `./data` | Folder for the usual hours |
| `ORCHESTRATOR_UID`, `ORCHESTRATOR_GID` | `1000` | Owner of that folder |
| `STYLE_DIR` | `./style` | Folder with `glados_lines.txt` |
| `TZ` | `UTC` | Time zone for the time she tells and the usual hours, such as `America/New_York` |

## Teach her how she talks

`learn.py` collects lines from web pages, text files and subtitled videos into `style/glados_lines.txt`:

```bash
python3 learn.py https://example.com/quotes lines.txt
```

Up to 40 of them, spread through the file, go into her prompt. Delete the bad ones by hand. The file is not committed: the lines belong to whoever wrote them.
