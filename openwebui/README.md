# GLaDOS text chat

You pick **GLaDOS** in Open WebUI. Its router sends the chat to one of two models:

| Model | Runs on | Prompt | Used for |
| --- | --- | --- | --- |
| `glados-chat` | Gemma 4 E4B, uncensored | `persona/glados.md` | everything else |
| `glados-code` | K2-Horizon 7B | `persona/glados-coding.md` | chats that match `code_pattern` in `chat.toml` |

`persona/capabilities.md` is added to both. It gives her the date and time, and stops her claiming she did something she has no tool for.

Once a chat has turned to code it stays on the coding model. Start a new chat to go back.

## Install

Needs Open WebUI 0.13.5 or later. Tested with Open WebUI 0.14.3 and Ollama 0.40.25.

1. Set up `node/` on every GPU machine, including the coding model, and `orchestrator/`.

   If the coding model's download fails, take `K2-Horizon-7B-Q4_K_M.gguf` from [the model page](https://huggingface.co/IFM/K2-Horizon-7B-GGUF), put `FROM ./K2-Horizon-7B-Q4_K_M.gguf` in a file named `Modelfile` next to it, and run `ollama create k2-horizon:7b -f Modelfile` inside the Ollama container.

2. In Open WebUI, under Admin Settings > Connections, set the Ollama address to the orchestrator, `http://192.168.1.110:11434`, and remove other Ollama addresses.

3. Push the config with an admin's API key. `--print` shows it without sending anything.

   ```bash
   OPENWEBUI_URL=http://192.168.1.140:6700 OPENWEBUI_API_KEY=<key> python3 openwebui/apply.py
   ```

If Open WebUI already has a model with the id `glados`, the script stops and asks you to delete it first.

Run step 3 again after changing a prompt or `chat.toml`. It overwrites edits made to these models in the web UI.

## Todo list and music

Set `TODO_TOKEN` and `MUSIC_TOKEN` when running `apply.py` and both models can use them. `TODO_TOKEN` covers much more than the todo list: also the weather, the receiver, shows, servers, computers and consoles, movie requests, and the lights and other devices exposed to Assist. Set up the services first: `todo/README.md` and `music/README.md`. A tool whose token isn't set is switched off. After an update that adds actions to `todo/` or `music/`, run it again: Open WebUI remembers the old list until then.

Only admins can use them until you give others access to the two connections in the admin settings.

## Default model

`apply.py --default` makes new chats start with GLaDOS. The other models stay in the picker. It is for everyone, but a default that somebody set for themselves in the picker wins over it. It prints the old default, which you can set again under Admin Settings > Models.

## Voice and Call Mode

`apply.py --voice` sends Open WebUI's speech and transcription to the GLaDOS voice, using `voice.toml`. Set up the voice itself first: `voice/README.md`.

## Memory

Measured on a CPU at 8192 tokens of context: K2-Horizon about 7.1 GB, Gemma about 6.1 GB. Each should fit an 8 GB card alone, not both together, so a change of model means a reload.

The orchestrator gives Gemma 12288 tokens, whatever is set in `chat.toml`. That takes about 70 MB more. K2-Horizon stays at 8192.

For K2-Horizon at 16384 tokens, set `EXACT_NUM_CTX` in `orchestrator/.env`, and `OLLAMA_KV_CACHE_TYPE=q8_0` on Ollama. By calculation that fits K2-Horizon; it is untested.
