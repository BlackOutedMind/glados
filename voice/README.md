# GLaDOS voice

| Part | Runs on | Does |
| --- | --- | --- |
| Voice node (`server.py`) | Tesla P4 VM, optionally the desktop as a spare | Her speech (Wyoming, port 10201) and speech-to-text (Wyoming, port 10301) |
| Bridge (`bridge.py`) | Management server | Gives Open WebUI the HTTP API it needs (port 8770) and passes each request to the first node that accepts it |

- **Speech:** the English Style-Bert-VITS2 model from [WarriorMama777/GLaDOS_TTS](https://huggingface.co/WarriorMama777/GLaDOS_TTS), pinned to one version. English only.
- **Speech-to-text:** Whisper `small.en`.
- **Fallback:** a node whose `/var/lib/ai-node/busy` exists refuses requests and unloads its models, so the bridge moves on to the next one.

Stop anything already listening on ports 10201 and 10301 first, or change the ports in `compose.yaml`.

## Why it runs on the CPU

While the desktop is in use, the Tesla P4 also runs the LLM, and Gemma takes about 6.1 GB of its memory. Speech and Whisper on the GPU don't fit next to that with any margin, so both use the CPU by default and take no GPU memory.

Measured in the container on 4 CPU cores: 1 to 2 seconds for 4 to 8 seconds of speech, about 1 second to transcribe the same, and about 3.3 GB of RAM. An older CPU will be slower.

## Install

1. On the Tesla P4 VM, in this folder. The first start downloads about 1.6 GB of models.

   ```bash
   docker compose up -d --build
   docker compose logs -f     # wait for "Ready"
   ```

2. On the management server, in this folder:

   ```bash
   docker compose -f compose.bridge.yaml up -d --build
   curl -s http://localhost:8770/v1/audio/speech -d '{"input": "Oh. It is you."}' -o test.wav
   ```

3. Point Open WebUI at the bridge. This replaces its current speech settings for every user; `--print` shows them first.

   ```bash
   OPENWEBUI_URL=http://192.168.1.110:<port> OPENWEBUI_API_KEY=<key> python3 openwebui/apply.py --voice
   ```

4. Open a GLaDOS chat and press the voice mode button.

**Call Mode needs HTTPS.** Browsers block the microphone on a plain `http://192.168.1.110` address. [Open WebUI's guide](https://docs.openwebui.com/reference/https/) covers the options, such as a reverse proxy or Tailscale.

To use the desktop as a spare, repeat step 1 there. The bridge already lists it second.

The bridge has no login, like the Wyoming ports. Keep it on your LAN.

## Settings

Put these in a `.env` file next to the compose files.

| Variable | Default | Meaning |
| --- | --- | --- |
| `TTS_STYLE` | `Neutral` | Also `Standard`, `Deep` (softer, more assistant-like), `Light`, `Standard_02` |
| `TTS_LENGTH` | `1.0` | Higher is slower speech |
| `WHISPER_MODEL` | `small.en` | `base.en` is about twice as fast and less exact. Other languages need a model without `.en` |
| `WHISPER_LANGUAGE` | `en` | `auto` detects it |
| `IDLE_UNLOAD_SECONDS` | `0` (300 on a GPU) | Unload the models after this long without use; 0 keeps them |
| `TTS_NODES`, `STT_NODES` | the P4, then the desktop | Bridge only. `host:port` list, tried in order |

Words she mispronounces go in `SAY` in `speech_text.py`.

## On a GPU (untested)

`compose.gpu.yaml` (Tesla P4) and `compose.gpu-cdi.yaml` (RTX 5050 on NixOS) move both models to the GPU. I expect roughly 3 GB of GPU memory, so not on a card that is also running the LLM. They use different PyTorch builds because no single one supports both cards.
