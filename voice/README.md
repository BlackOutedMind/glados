# GLaDOS voice

Runs on each GPU machine: her speech (Wyoming, port 10201) and speech-to-text (Wyoming, port 10301). The orchestrator passes requests on to it and gives Open WebUI, Discord and Home Assistant one address for both.

- **Speech:** the English Style-Bert-VITS2 model from [WarriorMama777/GLaDOS_TTS](https://huggingface.co/WarriorMama777/GLaDOS_TTS), pinned to one version. English only.
- **Speech-to-text:** Whisper `small`, and Parakeet v3 for callers that ask for the model `parakeet`. The orchestrator does that for Home Assistant only. Discord calls find her name in the text, and Parakeet often gets that wrong. Callers can name the language of each request; English and Portuguese were tried. Parakeet ignores it and detects the language, so Whisper takes over when it hears nothing or writes in another alphabet.
- **Fallback:** a node whose `/var/lib/ai-node/busy` exists refuses requests and unloads its models, so the orchestrator moves on to the next one.

Stop anything already listening on ports 10201 and 10301 first, or change the ports in `compose.yaml`.

## Why it runs on the P4 machine's CPU

While the desktop is in use, the Tesla P4 also runs the LLM, and Gemma takes about 6.1 GB of its memory. Speech and Whisper on the GPU don't fit next to that with any margin, so both use the CPU by default and take no GPU memory.

Measured in the container on 4 modern CPU cores, with about 3.3 GB of RAM, before Parakeet, which adds about 1 GB. For the second column, the same cores were told to do without AVX:

| | AVX-512 | No AVX |
| --- | --- | --- |
| Speech, 6 seconds of audio | 1.8 s | 5.8 s, the first sentence after 0.8 s |
| Hearing the same | 1.0 s | 2.5 s |
| Hearing with `WHISPER_MODEL=base` | 0.4 s | 0.9 s |

Parakeet and Whisper `small` compared, on 4 cores without AVX and computer-made voices:

| | Whisper | Parakeet |
| --- | --- | --- |
| A request of 2 to 3 seconds | 3.4 s | 0.6 s |
| English requests exactly right, without her name | 68 of 84 | 72 of 84 |
| Portuguese requests exactly right, without her name | 25 of 60 | 33 of 60 |
| "GLaDOS" spelled right in English | 35 of 36 | 19 of 36 |

It runs on a CPU without AVX, but an older one will be slower than this table. `orchestrator/benchmark.py` measures yours. In a virtual machine, AVX is often only hidden: on Proxmox, setting the VM's processor type to `host` shows it to the VM after a restart, if the real processor has it.

## Install

In this folder. The first start downloads about 2.5 GB of models into a Docker volume. If `/var/lib/docker` is short on space (`df -h /var/lib/docker`), first name a folder on a bigger disk in `.env`, such as `VOICE_MODELS=/srv/glados/voice-models`.

```bash
docker compose up -d --build                                             # Tesla P4 VM, on the CPU
docker compose -f compose.yaml -f compose.gpu-cdi.yaml up -d --build     # NixOS desktop, on the GPU
docker compose logs -f                                                   # wait for "Ready"
```

Then point Open WebUI at the orchestrator. This replaces its current speech settings for every user; `--print` shows them first.

```bash
OPENWEBUI_URL=http://192.168.1.140:6700 OPENWEBUI_API_KEY=<key> python3 openwebui/apply.py --voice
```

Open a GLaDOS chat and press the voice mode button. Browsers block the microphone on a plain `http://192.168.1.140` address, so this needs HTTPS: see `caddy/README.md`.

The ports have no login. Keep them on your LAN.

## Settings

Put these in a `.env` file next to the compose files.

| Variable | Default | Meaning |
| --- | --- | --- |
| `TTS_STYLE` | `Neutral` | Also `Standard`, `Deep` (softer, more assistant-like), `Light`, `Standard_02` |
| `TTS_LENGTH` | `1.0` | Higher is slower speech |
| `WHISPER_MODEL` | `small` | `base` is faster and less exact, clearly so in Portuguese |
| `WHISPER_LANGUAGE` | `en` | When the caller names none. `auto` detects it, which takes longer |
| `WHISPER_PROMPT` | `Hey GLaDOS, are you there?` | Teaches it her name, for English only. Leave commands out of it: Whisper skips words that it already saw here |
| `PARAKEET` | `1` | `0` leaves Parakeet out, which saves its download and memory. Whisper then hears everything |
| `VOICE_MODELS` | a new volume | Folder for the downloaded models, as a full path |
| `IDLE_UNLOAD_SECONDS` | `0` (300 on a GPU) | Unload the models after this long without use; 0 keeps them |

Words she mispronounces go in `SAY` in `speech_text.py`.

## On a GPU (untested)

`compose.gpu.yaml` (Tesla P4) and `compose.gpu-cdi.yaml` (RTX 5050 on NixOS) move her speech and Whisper to the GPU. Parakeet stays on the CPU. I expect roughly 3 GB of GPU memory, so not on a card that is also running the LLM. They use different PyTorch builds because no single one supports both cards.
