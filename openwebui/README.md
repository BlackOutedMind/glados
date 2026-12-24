# GLaDOS text chat

You pick **GLaDOS** in Open WebUI. Its router sends the chat to one of two models:

| Model | Runs on | Prompt | Used for |
| --- | --- | --- | --- |
| `glados-chat` | Gemma 4 E4B | `persona/glados.md` | everything else; also what voice, Discord and Home Assistant should call |
| `glados-code` | K2-Horizon 7B | `persona/glados-coding.md` | chats that match `code_pattern` in `chat.toml` |

`persona/capabilities.md` is added to both. It gives her the date and time, and stops her claiming she switched off lights she isn't connected to. Edit it as each tool goes live.

Once a chat has turned to code it stays on the coding model. Start a new chat to go back.

## Install

Needs Open WebUI 0.13.5 or later. Tested with Open WebUI 0.14.3 and Ollama 0.40.25.

1. On every machine that may run the LLM:

   ```bash
   ollama pull gemma4:e4b-it-qat
   ollama pull hf.co/IFM/K2-Horizon-7B-GGUF:Q4_K_M
   ollama cp hf.co/IFM/K2-Horizon-7B-GGUF:Q4_K_M k2-horizon:7b
   ```

   If the second pull fails, download `K2-Horizon-7B-Q4_K_M.gguf` from [the model page](https://huggingface.co/IFM/K2-Horizon-7B-GGUF), put `FROM ./K2-Horizon-7B-Q4_K_M.gguf` in a file named `Modelfile` next to it, and run `ollama create k2-horizon:7b -f Modelfile`.

2. In Open WebUI, under Admin Settings > Connections, point it at whatever serves the models: the orchestrator, or one machine directly. If the models have other names there, change `base_model` in `chat.toml`.

3. Push the config with an admin's API key. `--print` shows it without sending anything.

   ```bash
   OPENWEBUI_URL=http://192.168.1.110:<port> OPENWEBUI_API_KEY=<key> python3 openwebui/apply.py
   ```

Run step 3 again after changing a prompt or `chat.toml`. It overwrites edits made to these models in the web UI.

## Todo list

Set `TODO_TOKEN` when running `apply.py` and both models can use the todo list. Set up the service first: `todo/README.md`.

## Voice and Call Mode

`apply.py --voice` sends Open WebUI's speech and transcription to the GLaDOS voice, using `voice.toml`. Set up the voice itself first: `voice/README.md`.

## Memory

Measured on a CPU at 8192 tokens of context: K2-Horizon about 7.1 GB, Gemma about 6.1 GB. Each should fit an 8 GB card alone, not both together, so a change of model means a reload.

For 16384 tokens on K2-Horizon, set `OLLAMA_FLASH_ATTENTION=1` and `OLLAMA_KV_CACHE_TYPE=q8_0` on the Ollama server, then raise `num_ctx`. By calculation that takes about the same memory; it is untested.
