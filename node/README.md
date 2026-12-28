# Node

Runs on each GPU machine: Ollama, and a small service in front of it on port 8766. The service refuses work and frees the GPU while the machine is in use, and keeps the shared model downloaded and loaded. Ollama itself isn't reachable from the network.

## Install

In this folder:

1. Create `.env`:

   ```bash
   NODE_NAME=tesla            # or desktop, as in the orchestrator's NODES
   OLLAMA_DIR=/path/to/ollama # a folder with models in it, or an empty one on a big disk
   ```

   Without `OLLAMA_DIR`, models go into a Docker volume. They take 12 GB or more, so set it if `/var/lib/docker` is short on space (`df -h /var/lib/docker`).

   On a machine that comes first in the orchestrator's `VOICE_NODES` and runs the voice on its GPU (by default the desktop), also add:

   ```bash
   WARMUP=0                   # don't load the chat model until it is needed
   OLLAMA_KEEP_ALIVE=5m       # and free the GPU soon after
   ```

   8 GB is too little for the chat model and a fast voice together. On an RTX 5050, a 7 s line took 13 to 22 s with the model loaded and 0.25 s without. The machine still answers chats when the other one can't.

2. Start it:

   ```bash
   docker compose up -d --build                                             # Tesla P4
   docker compose -f compose.yaml -f compose.gpu-cdi.yaml up -d --build     # NixOS desktop
   ```

   NixOS needs `hardware.nvidia-container-toolkit.enable = true;`.

3. The shared model downloads by itself, about 6 GB. Add the coding model:

   ```bash
   docker compose exec ollama ollama pull hf.co/IFM/K2-Horizon-7B-GGUF:Q4_K_M
   docker compose exec ollama ollama cp hf.co/IFM/K2-Horizon-7B-GGUF:Q4_K_M k2-horizon:7b
   ```

   The pull can fail because Ollama can't fetch the model's licence file. Supplying that file by hand and pulling again has worked. Importing the downloaded model file avoids it: see `openwebui/README.md`.

`curl -s http://localhost:8766/node/status` shows the model, and why the machine is busy if it is. Before the orchestrator runs, `orchestrator_error` is expected.

On the desktop, `hosts/desktop/ai-node-busy.nix` writes the file that says it is in use, and opens the ports.

## Settings

| Variable | Default | Meaning |
| --- | --- | --- |
| `NODE_NAME` | required | Its name in the orchestrator's `NODES` |
| `OLLAMA_DIR` | a new volume | Where the models are |
| `OLLAMA_VERSION` | `0.40.25` | |
| `ORCHESTRATOR_URL` | `http://192.168.1.110:11434` | Where it learns the shared model |
| `LLM_NUM_CTX` | `12288` | Same as the orchestrator's |
| `OLLAMA_KEEP_ALIVE` | `30m` | How long an unused model stays loaded. `5m` on the machine that speaks first |
| `LLAMA_ARG_CACHE_RAM` | `2048` | MiB of normal memory for saved conversations, about 300 each. Too low, and she reads everything again when voice and Discord take turns. Set it higher on a machine with memory to spare |
| `WARMUP` | `1` | Load the model as soon as the machine is free. `0` on the machine that speaks first |
| `AI_NODE_DIR` | `/var/lib/ai-node` | Folder of the busy file |
