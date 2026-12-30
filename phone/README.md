# GLaDOS's voice on a phone

**New:** [`app/`](app/README.md) is an Android app that does this and listens for "Hey GLaDOS" too, instead of Termux and Ava. What follows is for Termux.

The same voice as `voice/`, for a spare Android phone that stays plugged in. It runs in [Termux](https://f-droid.org/packages/com.termux/), without root, and uses about 1.2 GB of memory. English only, and only speech: hearing stays on the GPU machines.

Measured with the screen on, in seconds of work per second of speech. Under 1 keeps up with her talking:

| | Normal | After 3 minutes non-stop |
| --- | --- | --- |
| OnePlus 12 (Snapdragon 8 Gen 3) | 0.41 | 0.48 |
| Pixel 3 XL (Snapdragon 845) | 1.62 | 1.84 |

## 1. Make the folder for the phone

On a computer with Python 3.12 and about 5 GB of free disk. It downloads the models, converts them and writes the folder (650 MB) in a few minutes:

```bash
python3.12 -m venv /tmp/convert && . /tmp/convert/bin/activate
pip install torch==2.13.0 --index-url https://download.pytorch.org/whl/cpu
pip install -r voice/requirements.txt onnx==1.24.0 onnxruntime==1.32.0 onnx-ir
python -m nltk.downloader cmudict averaged_perceptron_tagger averaged_perceptron_tagger_eng
export ORT_DISABLE_TELEMETRY=1   # ONNX Runtime reports to Microsoft by default
python phone/convert.py glados-phone
```

## 2. Install it

Copy the folder to the phone. Then, in Termux:

```bash
termux-setup-storage                          # tap Allow
cp -r ~/storage/downloads/glados-phone ~/     # or wherever you copied it
sh ~/glados-phone/install.sh
sh ~/glados-phone/start.sh &
tail -f ~/glados-phone/voice.log              # wait for "Ready", then Ctrl+C
```

So that Android leaves it alone:

- In the phone's settings, set the battery use of Termux to unrestricted.
- On a OnePlus, also allow background activity and auto launch for Termux, lock it with the padlock in the recent apps, and don't use "Close all". OxygenOS closed Termux twice within an hour in the first test, wake lock or not; `adb shell dumpsys activity exit-info com.termux` showed `OTHER KILLS BY SYSTEM` with `o-kill`. The orchestrator then uses the next machine.
- To start by itself after a reboot, install [Termux:Boot](https://f-droid.org/packages/com.termux.boot/) from F-Droid, like Termux itself, and open it once. She starts after the phone is first unlocked.
- Give the phone a fixed address in your router.

## 3. Tell the orchestrator

In `orchestrator/.env` on the management server, with the phone's address:

```
NODES=tesla=192.168.1.140,desktop=192.168.1.90,oneplus=<phone address>
LLM_NODES=tesla,desktop
VOICE_NODES=oneplus,desktop,tesla
```

Then `docker compose up -d` there. If the phone is off, speech goes to the next machine within seconds. For the desktop first, put it first in `VOICE_NODES`.

## Check the speed with the screen off

Android may give an app slower cores once the screen is off. Turn it off, wait a few minutes, have her say something long, and look at the log. Each sentence has a line such as `6.0 s of speech in 2.5 s`. If that got much worse, keep the screen on and dim.

## Ava on the same phone

[Ava](../homeassistant/README.md) listens for "Hey GLaDOS" but doesn't start with the phone. `open-ava.sh` opens it after a reboot, once the phone is unlocked. For that, turn on **Autostart service** in Ava's settings, and allow Termux to **display over other apps** in the phone's settings, or Android blocks it. Not tried on a real phone yet. Ava needs the same battery settings as Termux.

A phone that only listens needs Termux, Termux:Boot and a copy of `open-ava.sh` in `~/.termux/boot/`.

## Settings

In a `.env` file in the folder on the phone:

| Variable | Default | Meaning |
| --- | --- | --- |
| `TTS_STYLE` | `Neutral` | As in `voice/` |
| `TTS_LENGTH` | `1` | Higher is slower speech |
| `THREADS` | all but the slowest cores | Processor cores to use |
| `TTS_PORT` | `10201` | The orchestrator expects 10201 everywhere |

The port has no login. Keep the phone on your home network.

## How it differs from `voice/`

- The voice model is converted to ONNX. The language model that guides her tone has 8-bit weights, with an output 99.95% the same. A speech-to-text check understood every word.
- `frontend.py` replaces two Python packages that don't install on a phone. On 2,708 test sentences it gave the voice model exactly the same input as `voice/`.
- After a change to `SAY` in `voice/speech_text.py`, copy that file to the phone too.
