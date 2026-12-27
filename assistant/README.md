# GLaDOS as an assistant on a phone

An Android app in which all of her runs on the phone: hearing, thinking and talking. Hold the assistant button or tap her, say what you want, and she does it on the phone. She needs neither the homelab nor an account. Android 12 or newer, a fast 64-bit ARM phone, about 6 GB of free storage, and preferably 12 GB of memory.

This is a project of its own. It shares no code with the rest of the repository, so the folder can move to another one as it is. The glados repository has another app, `phone/app`, which gives Home Assistant ears and a voice.

Her owner reports that she works great on a Galaxy Z Fold 7. How fast she is there has not been measured. [HANDOVER.md](HANDOVER.md) lists what was tested, and how.

| You say | What happens |
| --- | --- |
| "Play Bohemian Rhapsody" | Plays it from the music files on the phone. If it isn't there, she asks Spotify |
| "Pause", "skip this", "louder" | Works with whatever app is playing |
| "Do I need an umbrella tomorrow?" | Forecast for where you are or for a city, up to 16 days |
| "Wake me up at 6:45", "12 minutes for the pasta" | Set in the phone's clock app |
| "Remind me every day at 9 pm to take my pills" | Her own notifications, which survive a restart |
| "Take me home", "walk to Central Park" | Starts Google Maps, once she has finished talking |
| "What does my week look like?", "dentist on Friday at 3 pm" | Reads and adds to the phone's calendar, including Google's if the phone syncs it |
| Anything else | A conversation. She is a small model, so don't trust her with facts |

She can't change or delete events, and turning an alarm off opens the clock app's list instead.

## Install it

1. Copy the APK to the phone and open it. Android asks once whether that app may install others.
2. Open GLaDOS and tap her. She downloads her brain (Gemma 4 E2B, 2.5 GB) over Wi-Fi. That happens once, and goes on when you close the app.
3. In her settings, at the bottom right:
   - **The phone's assistant**: choose GLaDOS as the digital assistant app. On a Samsung, also set Settings > Advanced features > Side button > Long press to the digital assistant.
   - **Home address** and **Work address**, for "take me home".
4. She asks for the microphone, the location, the calendar, notifications and music when she first needs each of them.

What leaves the phone: the place, rounded to about a kilometre, or the name of a city goes to [Open-Meteo](https://open-meteo.com) for the weather. What you ask Spotify or Maps for goes to those apps. Nothing else does.

## How she works

`Glados.kt` goes through one request at a time:

1. `voice/Ears.kt` records until you have stopped talking (Silero VAD).
2. Gemma writes down what you said.
3. Gemma picks a tool from `assets/tools.json`, or says that it is only talk, or that there is no tool for it.
4. `phone/Tools.kt` does it, and words what was done.
5. She says that sentence, and Gemma adds a remark.

The model gets one job at a time because it is small. Asked to be GLaDOS and use tools at once, it got 18 of 46 requests right. Mostly it said, in character, that it had set the alarm, and set none. Choosing on its own, with examples, it gets 45 of 46. That is also why every fact comes from the app and never from the model, and why it copies "next friday" while `phone/When.kt` works out the date.

It runs on the graphics chip. She checks at the start that it gives a right answer there, and uses the processor if not. Five minutes after you leave her, she gives the memory back.

### Changing what she can do

Add a tool to `assets/tools.json` and to `phone/Tools.kt`, add requests to `measure/cases.py`, and measure:

```bash
pip install litert-lm-api
python measure/tools.py gemma-4-E2B-it.litertlm seen      # 1/2 and 2/2 at the end split it over two processes
python measure/tools.py gemma-4-E2B-it.litertlm unseen
python measure/replies.py gemma-4-E2B-it.litertlm         # what she says, to read
```

"Unseen" are requests that the instructions were never tuned on, which is the honest number: 24 of 26. Write new ones when you have used them up.

## Build it

Needs the Android SDK, with the versions in `build.gradle.kts`, and Java 21. Her voice files go in `src/voice/voice/`. [HANDOVER.md](HANDOVER.md) says how to take them out of an existing installer. `-Pvoice=no` builds without them. Then:

```bash
export GLADOS_KEYSTORE=/path/to/glados.jks GLADOS_KEYSTORE_PASSWORD=...
./gradlew assembleRelease        # build/outputs/apk/release/
```

Android only updates an app when the new one has the same key, so keep the key, and never in this repository. `-Pabi=x86_64` builds for an emulator.

`./gradlew testDebugUnitTest` checks what she does for each tool, days and times, and when a request ends. With the real Gemma, which needs Java 25 for the tests:

```bash
GLADOS_BRAIN=/path/to/gemma-4-E2B-it.litertlm ./gradlew testDebugUnitTest -PtestJava=/path/to/jdk-25/bin/java --tests '*BrainTest*'
```

With `GLADOS_SAID` set to a folder in which `0.wav` says "Play Bohemian Rhapsody" (16 kHz, one channel), it also checks her hearing.

## Credits

- [Gemma 4](https://huggingface.co/litert-community/gemma-4-E2B-it-litert-lm) and [LiteRT-LM](https://github.com/google-ai-edge/LiteRT-LM) by Google (Apache 2.0).
- [Silero VAD](https://github.com/snakers4/silero-vad) (MIT): `assets/silero_vad.onnx`.
- [Open-Meteo](https://open-meteo.com) (CC BY 4.0): the weather.
- [Ava](https://github.com/brownard/Ava) (Apache 2.0, `LICENSE-APACHE.txt`): parts of the sound code are adapted from it.
- [Style-Bert-VITS2](https://github.com/litagin02/Style-Bert-VITS2) (AGPL-3.0): how text becomes sounds follows it.
