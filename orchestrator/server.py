#!/usr/bin/env python3
"""GLaDOS's front door, on the management server.

Sends chat to a GPU host that is free and speech to one that can talk, and gives
callers one address for both. It does no heavy work itself. Ports: 11434 (Ollama
and OpenAI APIs) and 8765 (the same), 10200 (Wyoming speech), 10300 (Wyoming
speech-to-text). Settings are environment variables, see README.md.
"""

import asyncio
import datetime
import json
import logging
import os
import time
from functools import partial
from pathlib import Path

import aiohttp
from aiohttp import web
from wyoming.server import AsyncServer

import care
import speech
import toolcalls
from habits import Habits
from persona import NAMES, Persona

log = logging.getLogger("glados-orchestrator")

CHAT_PATHS = {"/api/chat", "/api/generate", "/v1/chat/completions"}
# There is no login here, so models can't be changed from the network.
MANAGEMENT = ("/api/pull", "/api/push", "/api/create", "/api/copy", "/api/delete", "/api/blobs", "/node/")
HOP_HEADERS = {"host", "connection", "keep-alive", "transfer-encoding", "upgrade", "content-length", "content-encoding",
               "accept-encoding", "te", "trailer", "proxy-authorization", "proxy-authenticate"}
ROOM_TO_ANSWER = 1024       # tokens. Without them a tool call is cut off halfway, and nothing happens
LETTERS_PER_TOKEN = 3.5     # Gemma's are 3.9 to 4.1 in English. Less is on the safe side
GIVE_ARGUMENTS = "You only named that tool. Give the arguments that carry out my last request, as JSON."
SILENT_POLLS = 3            # a voice service that takes connections but doesn't answer this often counts as off
KEEP_LOADED = datetime.timedelta(minutes=15)   # renewed for as long as a usual hour lasts
WEB = Path(__file__).with_name("web")


def names(value):
    return [part.strip() for part in value.split(",") if part.strip()]


def forget(messages, tools, num_ctx):
    """The messages without the oldest turns, so that there is room to answer. What the person said last always stays."""
    def size(part):
        return len(json.dumps(part, ensure_ascii=False)) if part else 0

    def weight(message):
        return len(str(message.get("content") or "")) + size(message.get("tool_calls")) + 20

    room = (num_ctx - ROOM_TO_ANSWER) * LETTERS_PER_TOKEN - size(tools)
    starts = [i for i, m in enumerate(messages) if m.get("role") == "user"]
    for start in starts or [0]:
        kept = [m for i, m in enumerate(messages) if i >= start or m.get("role") == "system"]
        if sum(map(weight, kept)) <= room:
            break
    return kept if starts and start != starts[0] else messages


async def timed(lines, name):
    """The lines of an answer from Ollama. Notes in the log how long each part of it took."""
    async for line in lines:
        yield line
        if b'"done":true' in line:
            try:
                took = json.loads(line)
                log.info("Chat: %s loaded %.1f s, read %.1f s (%d tokens), wrote %.1f s (%d tokens)", name,
                         took.get("load_duration", 0) / 1e9, took.get("prompt_eval_duration", 0) / 1e9, took.get("prompt_eval_count", 0),
                         took.get("eval_duration", 0) / 1e9, took.get("eval_count", 0))
            except (ValueError, TypeError, AttributeError):
                pass


class Node:
    def __init__(self, name, host):
        self.name, self.host = name, host
        self.status = {}      # what its node service last said
        self.loaded = []      # the models in its GPU memory
        self.seen = None      # when it last answered
        self.up = self.tts = self.stt = False
        self.silent, self.answered = {}, set()   # voice ports: polls in a row without an answer, and which ones ever gave one

    @property
    def free(self):
        return self.up and bool(self.status.get("available"))

    @property
    def ready(self):
        """Whether the shared model can answer without being loaded first."""
        model = self.status.get("model")
        return self.free and model is not None and (model in self.loaded or f"{model}:latest" in self.loaded)


class Orchestrator:
    def __init__(self, env=os.environ):
        get = lambda name, default: env.get(name) or default  # noqa: E731
        self.nodes = {}
        for item in names(get("NODES", "tesla=192.168.1.140,desktop=192.168.1.90")):
            name, _, host = item.partition("=")
            self.nodes[name] = Node(name, host)
        self.llm_order = names(get("LLM_NODES", ",".join(self.nodes)))
        self.voice_order = names(get("VOICE_NODES", "desktop,tesla"))
        unknown = {*self.llm_order, *self.voice_order} - self.nodes.keys()
        if unknown:
            raise ValueError(f"Not in NODES: {', '.join(sorted(unknown))}")
        self.model = get("LLM_MODEL", "hf.co/llmfan46/gemma-4-E4B-it-ultra-uncensored-heretic-GGUF:Q4_K_M")
        self.exact = set(names(get("EXACT_MODELS", "k2-horizon:7b")))
        self.num_ctx = int(get("LLM_NUM_CTX", "12288"))
        self.exact_num_ctx = int(get("EXACT_NUM_CTX", "8192"))
        self.poll_seconds = float(get("POLL_SECONDS", "2"))
        self.http_port = int(get("NODE_HTTP_PORT", "8766"))
        self.tts_port = int(get("NODE_TTS_PORT", "10201"))
        self.stt_port = int(get("NODE_STT_PORT", "10301"))
        self.home_hearing = get("HOME_HEARING", "parakeet")
        self.persona = Persona(get("PERSONA_DIR", "/app/persona"), get("STYLE_FILE", None),
                               int(get("STYLE_MAX_LINES", "40")))
        self.preload = get("PRELOAD", "1") == "1"
        self.not_a_person = set(names(get("PRELOAD_IGNORE", "qwen3.5:9b")))
        self.habits = Habits(get("HABITS_FILE", "/data/habits.json"), int(get("PRELOAD_MINUTES", "10")))
        self.http = None

    # What is free

    async def poll(self, node):
        async def port_open(port):
            """Whether a voice service answers. Android freezes apps, and a frozen one still takes connections."""
            try:
                answers = await asyncio.wait_for(speech.answers((node.host, port)), 1.5)
            except asyncio.TimeoutError:   # before OSError, which it also is
                node.silent[port] = node.silent.get(port, 0) + 1
                return node.silent[port] < SILENT_POLLS and port in node.answered   # it may just be working hard
            except OSError:
                answers = False
            node.silent[port] = 0
            (node.answered.add if answers else node.answered.discard)(port)
            return answers

        async def node_status():
            try:
                async with self.http.get(f"http://{node.host}:{self.http_port}/node/status",
                                         timeout=aiohttp.ClientTimeout(total=1.5)) as r:
                    return await r.json() if r.status == 200 else None
            except (aiohttp.ClientError, asyncio.TimeoutError, ValueError):
                return None

        async def loaded_models():
            """Asking for this list neither loads a model nor keeps one loaded."""
            if not node.free:
                return []
            try:
                async with self.http.get(f"http://{node.host}:{self.http_port}/api/ps",
                                         timeout=aiohttp.ClientTimeout(total=1.5)) as r:
                    r.raise_for_status()
                    return [m["name"] for m in (await r.json(content_type=None)).get("models") or []]
            except (aiohttp.ClientError, asyncio.TimeoutError, ValueError, KeyError):
                return node.loaded   # a machine under load can be slow to say

        status, tts, stt = await asyncio.gather(node_status(), port_open(self.tts_port), port_open(self.stt_port))
        was = (node.up, node.status.get("busy"), node.tts, node.stt)
        node.up, node.status = status is not None, status or node.status
        busy = node.up and node.status.get("busy")
        node.tts, node.stt = tts and not busy, stt and not busy
        if node.up:
            node.seen = time.time()
        node.loaded = await loaded_models()
        now = (node.up, node.status.get("busy"), node.tts, node.stt)
        if now != was:
            log.info("%s: %s, voice %s, hearing %s", node.name,
                     "no node service" if not node.up else busy or "free", *("on" if x else "off" for x in now[2:]))

    async def watch(self):
        while True:
            results = await asyncio.gather(*map(self.poll, self.nodes.values()), return_exceptions=True)
            for e in results:
                if isinstance(e, Exception):
                    log.error("Polling failed: %r", e)
            await asyncio.sleep(self.poll_seconds)

    # Loading her before the hours she is usually needed

    async def preload_now(self, now):
        """Load the shared model if it's time, or keep it loaded. Returns whether it did anything.

        Only on the first chat machine: the other one keeps its GPU for the voice.
        """
        node = self.nodes[self.llm_order[0]]
        model = node.status.get("model")
        if not self.preload or not self.habits.due(now) or not node.free or node.status.get("switching_to") or node.status.get("inflight"):
            return False
        url, limit = f"http://{node.host}:{self.http_port}", aiohttp.ClientTimeout(total=600)
        async with self.http.get(url + "/api/ps", timeout=limit) as r:
            r.raise_for_status()
            loaded = {m["name"]: m.get("expires_at") for m in (await r.json(content_type=None)).get("models") or []}
        if loaded.keys() - {model}:
            return False   # someone is using another model
        if model in loaded:
            left = datetime.datetime.fromisoformat(loaded[model]) - datetime.datetime.now(datetime.timezone.utc)
            if left > KEEP_LOADED / 2:
                return False
        body = {"model": model, "options": {"num_ctx": self.num_ctx}, "stream": False,
                "keep_alive": f"{int(KEEP_LOADED.total_seconds())}s"}
        async with self.http.post(url + "/api/generate", json=body, timeout=limit) as r:
            r.raise_for_status()
        if model not in loaded:
            log.info("%s: loaded %s, she is usually needed about now", node.name, model)
        return True

    async def watch_habits(self):
        while True:
            await asyncio.sleep(60)
            try:
                await self.preload_now(datetime.datetime.now())
            except (aiohttp.ClientError, asyncio.TimeoutError, ValueError, KeyError, TypeError) as e:
                log.warning("Could not load her early: %s", e or type(e).__name__)

    def llm_nodes(self, exact_model=None):
        """Every LLM node, best first: free, then busy or loading, then silent ones."""
        def rank(node):
            has_it = not exact_model or exact_model in node.status.get("models", [])
            return (not has_it, 0 if node.free else 1 if node.up else 2)

        return sorted((self.nodes[name] for name in self.llm_order), key=rank)

    def tts_addresses(self):
        return [(n.host, self.tts_port) for n in map(self.nodes.get, self.voice_order) if n.tts]

    def stt_addresses(self):
        return [(n.host, self.stt_port) for n in map(self.nodes.get, self.voice_order) if n.stt]

    def status(self):
        order = self.llm_nodes()
        voice = [n.name for n in map(self.nodes.get, self.voice_order) if n.tts]
        return {
            "route_to": order[0].name if order and order[0].free else None,
            "order": [n.name for n in order],
            "llm_pool": self.llm_order,
            "llm_model": self.model,
            "llm_loaded": bool(order) and order[0].ready,
            "preload": {"on": self.preload, **self.habits.summary(datetime.datetime.now())},
            "voice": bool(voice),
            "voice_to": voice[0] if voice else None,
            "voice_pool": self.voice_order,
            "nodes": {
                n.name: {
                    "up": n.up,
                    "available": n.free,
                    "voice": n.tts,
                    "hearing": n.stt,
                    "busy": n.status.get("busy"),
                    "seen": n.seen,
                    "model": n.status.get("model"),
                    "loaded": n.loaded,
                    "switching_to": n.status.get("switching_to"),
                } for n in self.nodes.values()
            },
        }

    # Chat

    def request_for(self, node, path, body, exact):
        """The caller's request with the model and context size this node should use."""
        body = dict(body)
        # Home Assistant asks to keep the model loaded for good. Each node decides that itself.
        body.pop("keep_alive", None)
        if not exact:
            body["model"] = node.status.get("model") or self.model
        if path.startswith("/api/") and path in CHAT_PATHS:
            # Another size would make Ollama reload the model for each caller.
            num_ctx = self.exact_num_ctx if exact else self.num_ctx
            body["options"] = {**(body.get("options") or {}), "num_ctx": num_ctx}
            if path == "/api/chat" and all(isinstance(m, dict) for m in body.get("messages") or []):
                body["messages"] = forget(body.get("messages") or [], body.get("tools"), num_ctx)
        return json.dumps(body).encode()

    async def arguments(self, node, body, exact, name):
        """What she wanted from a tool that she only named. The answer has to fit the tool, so it can't turn into talk again."""
        tool = next(t["function"] for t in body["tools"] if t.get("function", {}).get("name") == name)
        schema = dict(tool.get("parameters") or {})
        # Asked this way she fills in every field she sees, and lights have no device class.
        schema["properties"] = {k: v for k, v in (schema.get("properties") or {}).items() if k != "device_class"}
        # Her last two turns are enough, and quicker to read than a long talk.
        messages = body["messages"]
        recent = [i for i, m in enumerate(messages) if m.get("role") == "user"][-2:][:1] or [0]
        messages = [m for i, m in enumerate(messages) if i >= recent[0] or m.get("role") == "system"]
        options = {**(body.get("options") or {}), "num_predict": 200}
        again = {**body, "stream": False, "format": schema, "options": options, "messages": [
            *messages, {"role": "assistant", "content": name}, {"role": "user", "content": GIVE_ARGUMENTS}]}
        try:
            async with self.http.post(f"http://{node.host}:{self.http_port}/api/chat",
                                      data=self.request_for(node, "/api/chat", again, exact),
                                      headers={"Content-Type": "application/json"}, timeout=aiohttp.ClientTimeout(total=60)) as r:
                r.raise_for_status()
                found = json.loads((await r.json(content_type=None))["message"]["content"])
        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError, KeyError, TypeError) as e:
            log.warning("Could not ask for the arguments of %s: %s", name, e or type(e).__name__)
            return None
        return {k: v for k, v in found.items() if v not in (None, "", [])} if isinstance(found, dict) else None

    async def forward(self, request):
        """Pass a request to the first node that takes it and stream the answer back."""
        path, raw, body, exact = request.path, await request.read(), None, None
        if raw:
            try:
                body = json.loads(raw)
            except ValueError:
                body = None
            body = body if isinstance(body, dict) and "model" in body else None
        if body:
            asked = str(body["model"])
            if asked.lower() in NAMES:
                if path in CHAT_PATHS:
                    body = self.persona.apply(path, body, voice_on=bool(self.tts_addresses()))
            elif asked in self.exact or request.headers.get("X-AI-Exact-Model") == "1" or "embed" in path:
                exact = asked
            sorting = path == "/api/chat" and body.get("format") and request.headers.get("X-GLaDOS-Sorting") == "1"
            if sorting and not exact and care.in_crisis(body):
                log.info("crisis: not sorted")
                return web.json_response({"error": "crisis"}, status=409)
            if path in CHAT_PATHS and not exact and not sorting:
                body, found = care.guard(path, body, self.persona.read)
                if found:
                    log.info("%s: answered without her personality", found)
            if self.preload and not exact and path in CHAT_PATHS and asked not in self.not_a_person \
                    and (body.get("messages") or body.get("prompt")):
                self.habits.record(datetime.datetime.now())

        headers = {k: v for k, v in request.headers.items() if k.lower() not in HOP_HEADERS}
        offer = toolcalls.Offer(body) if body and path == "/api/chat" and body.get("tools") else None
        if offer and (question := toolcalls.still_asked(body.get("messages") or [])):
            answer = {"model": body["model"], "created_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
                      "message": toolcalls.as_message([], question), "done": True, "done_reason": "stop"}
            return web.Response(text=json.dumps(answer) + "\n", content_type="application/x-ndjson" if body.get("stream", True) else "application/json")
        problems = []
        for node in self.llm_nodes(exact):
            data = self.request_for(node, path, body, exact) if body else raw
            if offer:
                offer.ask = partial(self.arguments, node, body, exact)
            url = f"http://{node.host}:{self.http_port}{path}" + (f"?{request.query_string}" if request.query_string else "")
            try:
                async with self.http.request(request.method, url, headers=headers, data=data) as upstream:
                    if upstream.status == 503 and "X-Node-Busy" in upstream.headers:
                        problems.append(f"{node.name}: {(await upstream.json())['error']}")
                        continue
                    kept = {k: v for k, v in upstream.headers.items() if k.lower() not in HOP_HEADERS}
                    kept["X-AI-Node"] = node.name
                    if offer and upstream.status == 200 and body.get("stream") is False:
                        kept.pop("Content-Type", None)
                        answer = await toolcalls.fix_whole(await upstream.json(content_type=None), offer)
                        return web.json_response(answer, headers=kept)
                    response = web.StreamResponse(status=upstream.status, headers=kept)
                    await response.prepare(request)
                    chunks = upstream.content.iter_any()
                    if offer and upstream.status == 200:
                        chunks = toolcalls.fix_stream(timed(upstream.content, node.name), offer)
                    try:
                        async for chunk in chunks:
                            await response.write(chunk)
                    except aiohttp.ClientError as e:
                        # Too late for another node. Cut the connection, so the caller sees it broke.
                        log.warning("%s stopped halfway: %s", node.name, e)
                        response.force_close()
                        if request.transport:
                            request.transport.close()
                        return response
                    await response.write_eof()
                    return response
            except (aiohttp.ClientError, asyncio.TimeoutError) as e:
                if request.transport is None or request.transport.is_closing():
                    raise  # the caller hung up, not the node
                problems.append(f"{node.name}: {e or type(e).__name__}")
                log.warning("Chat: skipping %s", problems[-1])
        return web.json_response({"error": "No machine can answer. " + "; ".join(problems)}, status=503)

    async def first_json(self, path):
        for node in self.llm_nodes():
            try:
                async with self.http.get(f"http://{node.host}:{self.http_port}{path}",
                                         timeout=aiohttp.ClientTimeout(total=5)) as r:
                    if r.status == 200:
                        return await r.json(content_type=None)
            except (aiohttp.ClientError, asyncio.TimeoutError, ValueError):
                continue
        return None


ORCHESTRATOR = web.AppKey("orchestrator", Orchestrator)


async def config(request):
    return web.json_response({"llm_model": request.app[ORCHESTRATOR].model})


async def status(request):
    return web.json_response(request.app[ORCHESTRATOR].status())


async def tags(request):
    """Ollama's model list, with "glados" in it so that callers can pick her."""
    o = request.app[ORCHESTRATOR]
    found = await o.first_json("/api/tags") or {"models": []}
    shared = next((m for m in found["models"] if m["name"] == o.model), {})
    found["models"] = [m for m in found["models"] if m["name"] not in NAMES]   # one from an earlier setup
    found["models"].insert(0, {**shared, "name": "glados:latest", "model": "glados:latest"})
    return web.json_response(found)


async def openai_models(request):
    found = await request.app[ORCHESTRATOR].first_json("/v1/models") or {"object": "list", "data": []}
    found["data"] = [{"id": "glados", "object": "model", "created": 0, "owned_by": "library"}, *(found.get("data") or [])]
    return web.json_response(found)


async def proxy(request):
    if request.path.startswith(MANAGEMENT):
        return web.json_response({"error": "Models are managed on the machine itself."}, status=403)
    return await request.app[ORCHESTRATOR].forward(request)


# A small web page to talk to her without Open WebUI

async def page(_):
    return web.FileResponse(WEB / "index.html")


async def personas(_):
    return web.json_response({"personas": [{"id": "glados", "name": "GLaDOS", "styles": speech.STYLES}]})


async def ui_chat(request):
    """One whole reply: {persona, messages} -> {reply, node}."""
    o = request.app[ORCHESTRATOR]
    try:
        messages = [{"role": m["role"], "content": str(m["content"])} for m in (await request.json())["messages"][-20:]]
    except (ValueError, KeyError, TypeError):
        return web.json_response({"error": "Send JSON with 'messages'."}, status=400)
    port = request.app[OWN_PORT]
    async with o.http.post(f"http://127.0.0.1:{port}/api/chat",
                           json={"model": "glados", "messages": messages, "stream": False}) as r:
        answer = await r.json(content_type=None)
        if r.status != 200:
            return web.json_response({"error": answer.get("error", "No answer.")}, status=503)
        return web.json_response({"reply": answer["message"]["content"], "node": r.headers.get("X-AI-Node")})


OWN_PORT = web.AppKey("own_port", int)


async def lifetime(app):
    o = app[ORCHESTRATOR]
    timeout = aiohttp.ClientTimeout(total=None, sock_connect=2)
    async with aiohttp.ClientSession(timeout=timeout, headers={"Accept-Encoding": "identity"}) as o.http:
        tasks = [asyncio.create_task(o.watch()), asyncio.create_task(o.watch_habits())]
        yield
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


def make_app(orchestrator, own_port=11434):
    app = web.Application(client_max_size=64 * 1024 * 1024)
    app[ORCHESTRATOR], app[OWN_PORT] = orchestrator, own_port
    app.cleanup_ctx.append(lifetime)
    app.router.add_get("/orchestrator/config", config)
    app.router.add_get("/orchestrator/status", status)
    app.router.add_get("/api/tags", tags)
    app.router.add_get("/v1/models", openai_models)
    speech.add_routes(app, orchestrator.tts_addresses, orchestrator.stt_addresses)
    app.router.add_get("/", page)
    app.router.add_get("/ui/personas", personas)
    app.router.add_post("/ui/chat", ui_chat)
    app.router.add_route("*", "/{path:(api|v1|node)/.*}", proxy)
    return app


async def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    o = Orchestrator()
    # Cancelling a handler when its caller hangs up is what stops the model generating.
    runner = web.AppRunner(make_app(o), access_log=None, handler_cancellation=True)
    await runner.setup()
    for port in (11434, 8765):
        await web.TCPSite(runner, port=port).start()
    tts, stt = AsyncServer.from_uri("tcp://0.0.0.0:10200"), AsyncServer.from_uri("tcp://0.0.0.0:10300")
    await tts.start(partial(speech.TtsServer, o.tts_addresses))
    await stt.start(partial(speech.SttServer, o.stt_addresses, o.home_hearing))
    log.info("Listening. Chat: %s. Voice: %s. Model: %s", ", ".join(o.llm_order), ", ".join(o.voice_order), o.model)
    await asyncio.Event().wait()


if __name__ == "__main__":
    asyncio.run(main())
