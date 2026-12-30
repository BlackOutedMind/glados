#!/usr/bin/env python3
"""The part of GLaDOS that runs on each GPU host, in front of that host's Ollama.

It says whether the machine is free, refuses work while it isn't, and keeps the
chat model that the orchestrator names downloaded and loaded. Everything else is
passed to Ollama unchanged. Settings are environment variables, see README.md.
"""

import asyncio
import json
import logging
import os
import socket
import time
from pathlib import Path

import aiohttp
from aiohttp import web

log = logging.getLogger("glados-node")

# Anyone on the network can reach this port, so models can't be changed through it.
MANAGEMENT = ("/api/pull", "/api/push", "/api/create", "/api/copy", "/api/delete", "/api/blobs")
HOP_HEADERS = {"host", "connection", "keep-alive", "transfer-encoding", "upgrade", "content-length", "content-encoding",
               "accept-encoding", "te", "trailer", "proxy-authorization", "proxy-authenticate"}


def env(name, default):
    return os.environ.get(name) or default


def full_name(model):
    return model if ":" in model.rsplit("/", 1)[-1] else model + ":latest"


class Node:
    def __init__(self):
        self.name = env("NODE_NAME", socket.gethostname())
        self.ollama = env("OLLAMA_URL", "http://ollama:11434").rstrip("/")
        self.orchestrator = env("ORCHESTRATOR_URL", "").rstrip("/")
        self.wanted = env("LLM_MODEL", "hf.co/llmfan46/gemma-4-E4B-it-ultra-uncensored-heretic-GGUF:Q4_K_M")  # until the orchestrator says otherwise
        self.num_ctx = int(env("LLM_NUM_CTX", "12288"))
        self.warmup = env("WARMUP", "1") == "1"
        self.busy_file = Path(env("BUSY_FILE", "/run/ai-node/busy"))
        self.started = time.monotonic()
        self.inflight = 0
        self.models = []         # what Ollama has downloaded
        self.ollama_up = False
        self.model = None        # the chat model in use; stays the old one while a new one downloads
        self.switching_to = None
        self.pull_failed = {}    # model: when
        self.orchestrator_error = None
        self.http = None

    def busy(self):
        """Why the machine is taken, or None. See hosts/desktop/ai-node-busy.sh."""
        try:
            return self.busy_file.read_text().strip() or "busy"
        except (FileNotFoundError, NotADirectoryError):
            return None

    def status(self):
        busy = self.busy()
        available = not busy and self.ollama_up and self.model is not None
        return {
            "node": self.name,
            "available": available,
            "llm_available": available,
            "busy": busy,
            "ollama": self.ollama_up,
            "inflight": self.inflight,
            "model": self.model,
            "models": self.models,
            "switching_to": self.switching_to,
            "orchestrator_error": self.orchestrator_error,
            "uptime_s": round(time.monotonic() - self.started),
        }

    async def ask(self, path, body=None, timeout=30):
        """One JSON request to Ollama."""
        method = "GET" if body is None else "POST"
        limit = aiohttp.ClientTimeout(total=timeout)
        async with self.http.request(method, self.ollama + path, json=body, timeout=limit) as r:
            r.raise_for_status()
            return await r.json(content_type=None)

    async def load(self, model):
        await self.ask("/api/generate", {"model": model, "options": {"num_ctx": self.num_ctx}, "stream": False}, 600)
        log.info("%s is loaded", model)

    async def unload_all(self, reason):
        for running in (await self.ask("/api/ps"))["models"]:
            await self.ask("/api/generate", {"model": running["name"], "keep_alive": 0, "stream": False})
            log.info("%s unloaded: %s", running["name"], reason)

    async def pull(self, model):
        """Download a model. The error, if there is one, comes as a line in the stream."""
        log.info("Downloading %s", model)
        limit = aiohttp.ClientTimeout(total=None, sock_read=300)
        async with self.http.post(self.ollama + "/api/pull", json={"model": model}, timeout=limit) as r:
            last = {}
            async for line in r.content:
                if line.strip():
                    last = json.loads(line)
                    if "error" in last:
                        raise RuntimeError(last["error"])
            if last.get("status") != "success":
                raise RuntimeError(f"stopped at {last}")

    async def switch(self):
        """Move to the wanted model. The current one keeps answering until the new one is here."""
        wanted, self.switching_to = self.wanted, self.wanted
        try:
            if full_name(wanted) not in self.models:
                await self.pull(wanted)
            self.model = wanted
            if self.warmup and not self.busy():
                await self.load(wanted)
        except (aiohttp.ClientError, asyncio.TimeoutError, RuntimeError, ValueError) as e:
            self.pull_failed[wanted] = time.monotonic()
            log.error("Could not switch to %s: %s", wanted, e or type(e).__name__)
        finally:
            self.switching_to = None

    async def watch_ollama(self):
        was_busy, switching = None, None
        while True:
            busy = self.busy()
            try:
                self.models = [m["name"] for m in (await self.ask("/api/tags", timeout=5))["models"]]
                self.ollama_up = True
                retry = time.monotonic() - self.pull_failed.get(self.wanted, -1e9) > 600
                if self.model != self.wanted and retry and not (switching and not switching.done()):
                    switching = asyncio.create_task(self.switch())
                # Running answers finish first.
                if busy and not self.inflight:
                    await self.unload_all(busy)
                elif was_busy and not busy and self.warmup and self.model:
                    await self.load(self.model)
            except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as e:
                if self.ollama_up:
                    log.warning("Ollama doesn't answer: %s", e or type(e).__name__)
                self.ollama_up = False
            was_busy = busy
            await asyncio.sleep(3)

    async def watch_orchestrator(self):
        while self.orchestrator:
            try:
                async with self.http.get(self.orchestrator + "/orchestrator/config",
                                         timeout=aiohttp.ClientTimeout(total=5)) as r:
                    r.raise_for_status()
                    self.wanted = (await r.json())["llm_model"]
                self.orchestrator_error = None
            except (aiohttp.ClientError, asyncio.TimeoutError, KeyError, ValueError) as e:
                self.orchestrator_error = str(e) or type(e).__name__
            await asyncio.sleep(30)


NODE = web.AppKey("node", Node)


async def status(request):
    return web.json_response(request.app[NODE].status())


async def health(_):
    return web.json_response({"ok": True})


async def proxy(request):
    node = request.app[NODE]
    if request.path.startswith(MANAGEMENT):
        return web.json_response({"error": "Models are managed on the machine itself."}, status=403)
    busy = node.busy()
    if busy:
        return web.json_response({"error": f"This machine is busy: {busy}"}, status=503, headers={"X-Node-Busy": "1"})
    headers = {k: v for k, v in request.headers.items() if k.lower() not in HOP_HEADERS}
    node.inflight += 1
    try:
        async with node.http.request(
            request.method, node.ollama + request.path_qs, headers=headers, data=await request.read(),
            timeout=aiohttp.ClientTimeout(total=None, sock_connect=5),
        ) as upstream:
            kept = {k: v for k, v in upstream.headers.items() if k.lower() not in HOP_HEADERS}
            response = web.StreamResponse(status=upstream.status, headers=kept)
            await response.prepare(request)
            async for chunk in upstream.content.iter_any():
                await response.write(chunk)
            await response.write_eof()
            return response
    except aiohttp.ClientConnectorError as e:
        return web.json_response({"error": f"Ollama is not running on {node.name}: {e}"}, status=503,
                                 headers={"X-Node-Busy": "1"})
    finally:
        node.inflight -= 1


async def lifetime(app):
    node = app[NODE]
    async with aiohttp.ClientSession(headers={"Accept-Encoding": "identity"}) as node.http:
        tasks = [asyncio.create_task(node.watch_ollama()), asyncio.create_task(node.watch_orchestrator())]
        yield
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


def make_app(node=None):
    app = web.Application(client_max_size=64 * 1024 * 1024)
    app[NODE] = node or Node()
    app.cleanup_ctx.append(lifetime)
    app.router.add_get("/node/status", status)
    app.router.add_get("/health", health)
    for prefix in ("/api/", "/v1/"):
        app.router.add_route("*", prefix + "{rest:.*}", proxy)
    return app


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    # Cancelling the handler when the caller hangs up is what stops Ollama generating.
    web.run_app(make_app(), port=int(env("PORT", "8766")), access_log=None, handler_cancellation=True)
