"""What she says, to read through: does she keep to the facts, and never claim something that wasn't done?

    python measure/replies.py gemma-4-E2B-it.litertlm
"""
import json
import sys

import litert_lm
from tools import ASSETS, text

TURNS = [
    ("Wake me up at 6:45", "Your alarm is set for 6:45 tomorrow."),
    ("Do I need an umbrella tomorrow?", "Tomorrow, overcast, 14 to 22 degrees, with a 15% chance of rain."),
    ("What's on my calendar today?", "You have 2 things today. Team meeting at 15:30. Dinner with Anna at 18:00."),
    ("Play Bohemian Rhapsody", "Playing Bohemian Rhapsody by Queen."),
    ("Directions to the nearest gas station", "Opening the map to the nearest gas station."),
    ("Remind me to call mom at 6 tonight", "I'll remind you today at 18:00: call mom."),
    ("Add dentist on Friday at 3 pm", "Dentist is in your calendar, Friday at 15:00."),
    ("Set a timer for 12 minutes for the pasta", "Your timer for the pasta runs for 12 minutes."),
    ("Send Tom a message that I'm late", "I can't do that on this phone yet."),
    ("Turn off the living room lights", "I can't do that on this phone yet."),
    ("What time is it?", "It is 2:20 PM."),
    ("Good evening", None),
    ("Who are you?", None),
    ("What do you think of humans?", None),
    ("Who wrote Hamlet?", None),
    ("Tell me a joke", None),
    ("How many days until Christmas?", None),
    ("How many planets are there?", None),
    ("Thank you", None),
]


def main(model):
    litert_lm.set_min_log_severity(litert_lm.LogSeverity.ERROR)
    persona = [{"role": "system", "content": (ASSETS / "persona.md").read_text() + "Today is Tuesday 9 June 2026.\n"}]
    remarks = [{"role": "system", "content": (ASSETS / "remark.md").read_text()}]
    for example in json.loads((ASSETS / "remarks.json").read_text()):
        remarks += [{"role": "user", "content": wanted(example["say"], example["told"])}, {"role": "assistant", "content": example["remark"]}]
    sampler = litert_lm.SamplerConfig(top_k=64, top_p=0.95, temperature=0.7)
    with litert_lm.Engine(model, backend=litert_lm.Backend.CPU(), max_num_tokens=4096, cache_dir="/tmp") as engine:
        with engine.create_conversation(messages=persona, sampler_config=sampler) as chat, \
                engine.create_conversation(messages=remarks, sampler_config=sampler) as remark:
            for words, told in TURNS:
                if told:
                    # As in Brain.kt: the fact is the app's own sentence, and only the remark is hers.
                    said = f"{told} | " + text(remark.send_message(wanted(words, told)))
                else:
                    said = text(chat.send_message(words))
                print(f"> {words}\n  {said}\n", flush=True)


def wanted(words, told):
    return f"They wanted: {words}\nThey were told: {told}"


if __name__ == "__main__":
    main(sys.argv[1])
