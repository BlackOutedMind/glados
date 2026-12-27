"""Does the model on the phone pick the right tool? Runs the same model file, persona and tools on this computer.

    pip install litert-lm-api
    python measure/tools.py gemma-4-E2B-it.litertlm [seen|unseen] [1/2]
"""
import json, sys, time
from pathlib import Path

import litert_lm
from cases import CASES, MORE, NOW, UNSEEN, problems

ASSETS = Path(__file__).parent.parent / "src/main/assets"


class Tool(litert_lm.Tool):
    def __init__(self, spec):
        self.spec = spec

    def get_tool_description(self):
        return {"type": "function", "function": self.spec}

    def execute(self, param):
        raise NotImplementedError


def examples():
    """Earlier messages that never happened, to show how it is done."""
    for example in json.loads((ASSETS / "examples.json").read_text()):
        yield {"role": "user", "content": f"[{NOW}] {example['say']}"}
        if "answer" in example:
            yield {"role": "assistant", "content": example["answer"]}
        else:
            yield {"role": "assistant", "tool_calls": [{"type": "function", "function": {"name": example["tool"], "arguments": example["arguments"]}}]}
            yield {"role": "tool", "content": [{"type": "tool_response", "name": example["tool"], "response": "done"}]}
            yield {"role": "assistant", "content": "DONE"}


def text(message):
    return "".join(part.get("text", "") for part in message.get("content") or [] if part.get("type") == "text").strip()


def main(model, which="seen", part="1/1"):
    litert_lm.set_min_log_severity(litert_lm.LogSeverity.ERROR)
    tools = [Tool(spec) for spec in json.loads((ASSETS / "tools.json").read_text())]
    system = [{"role": "system", "content": (ASSETS / "choose.md").read_text()}, *examples()]
    mine, parts = map(int, part.split("/"))
    cases = {"seen": CASES + MORE, "unseen": UNSEEN}[which][mine - 1::parts]
    good = 0
    took = []
    with litert_lm.Engine(model, backend=litert_lm.Backend.CPU(thread_count=4 // parts), max_num_tokens=4096, cache_dir="/tmp") as engine:
        # It reads the instructions once, and every request goes to a copy, as in the app.
        ready = engine.create_conversation(messages=system, tools=tools, automatic_tool_calling=False,
                                           sampler_config=litert_lm.SamplerConfig(top_k=1))
        ready.send_message("Hello")   # only then does it read them
        for words, tool, expected in cases:
            with ready.clone() as chat:
                start = time.time()
                answer = chat.send_message(f"[{NOW}] {words}")
                took.append(time.time() - start)
            calls = [(c["function"]["name"], c["function"].get("arguments") or {}) for c in answer.get("tool_calls") or []]
            wrong = problems(tool, expected, calls, text(answer))
            good += not wrong
            if wrong:
                print(f"WRONG  {words}: {wrong}", flush=True)
        ready.close()
    print(f"{Path(model).name}, {which} {part}: {good} of {len(cases)} right, {sum(took) / len(took):.1f} s each on this computer")


if __name__ == "__main__":
    main(*sys.argv[1:])
