# Where this stands

Written on 27 December 2026 for whoever continues this in the "Potato GLaDOS" project. [README.md](README.md) says what the app does, how it works and how to build it. This says what was asked, what was tried, and what is left.

## What was asked

"Can this be refactored into a new project, where she is a full blown AI running on my phone to do things on it locally? Like playing music on the phone (Spotify/local app), check the weather, set reminders and alarms, set directions, calendar activities?" The phone is a Galaxy Z Fold 7. Read as: a separate app, used when called on (no wake word), with hearing, thinking and voice on the phone.

## Files that are not in the repository

| File | Where it was | What for |
| --- | --- | --- |
| `GLaDOS-assistant.apk` | project files, `assistant/` | The installer. Also the easiest source of her voice, see below |
| `glados.jks`, `glados.pass` | project files, `phone/signing/` | The signing key (alias `glados`) and its password. Without the same key, the app has to be removed before a new version installs. The repository is public: **never put them in it** |
| Gemma 4 E2B | downloaded by the app | Address and hash are in `build.gradle.kts` and `BrainFile.kt` |

Her voice files (`src/voice/`, ignored by git) come out of the installer:

```bash
unzip GLaDOS-assistant.apk 'assets/voice/*' -d /tmp/voice && mkdir -p src/voice && cp -r /tmp/voice/assets/voice src/voice/
```

`phone/convert.py`, which made them, is in pull request 3 of the glados repository.

## What was measured

All on a computer's processor with Gemma 4 E2B, none of it on the phone.

- **Picking the tool:** 45 of 46 and 33 of 34 on the requests used for tuning, 24 of 26 on requests never tuned on. The two misses: "In 45 minutes tell me to leave" became a timer instead of a reminder, and "July 1st" became 7 July.
- **Hearing:** 20 of 23 requests written down exactly, spoken by computer voices with a little noise. This was not measured with real voices.
- **The larger Gemma (E4B):** better with the first instructions (43 against 36 of 46). With the final kind its run was stopped unfinished, with at least 5 misses in 34, and it was clearly slower. There is no full comparison.
- **Speed:** Google publishes 52 tokens a second and 0.3 s to the first one for E2B on a Galaxy S26 Ultra's graphics chip. Nobody has measured the Fold 7 for this app.
- **Talk:** the remarks are good and leave the facts alone. In free conversation she gets facts wrong (planets, days until Christmas).

## On the Galaxy Z Fold 7

On 27 December 2026 the owner wrote: "She works great on the ZFold." That is all that is known from a real phone. They didn't say which version they used, what they asked her, how fast she was or whether she ran on the graphics chip. Her log (settings, "Share the log") has the times and the chip.

## On an emulated Android 14 phone

Works, in the release build: installing, updating over an older version, her face, the settings, waiting for Wi-Fi and starting the download, the assistant intent (she then asks for the microphone), and loading Gemma's library. With a damaged brain file she tries the graphics chip, then the processor, and says that it didn't load.

The emulator had no hardware acceleration and was far too slow for the real Gemma, so no request was answered there. Her actions, voice and hearing were tested as parts, with unit tests on a computer. The voice was never unpacked to the end on the emulator.

Two faults turned up there and were fixed:

- onnxruntime's Android library reports usage to Microsoft. The manifest removes the part that sends it, `GladosApp` sets `ORT_DISABLE_TELEMETRY` before the library loads, and `Onnx.kt` calls `setTelemetry(false)`, which alone can let a first report through. Check this again when updating the library.
- Any failure to load turned the graphics chip off for good. Now only when the processor does work.

## Not confirmed

- Speed, heat, memory use and the graphics chip on the Fold 7, and which of her actions were used there.
- Whether Spotify starts playing or only shows the search. Old forum posts say it may only search.
- Whether Samsung's side button offers her as the assistant.
- Google Maps, Samsung's clock app and a calendar synced with Google.

## Ideas that failed

- Persona and tools in one prompt: she claimed in character to have done things (18 of 46).
- Describing calls as text in the prompt: Gemma copies the text instead of calling the tool. Real example messages (`examples.json`) work.
- Silence: Gemma repeats her instructions as if you had said them. `Brain.hear` returns nothing then.

## Building in a cloud container

- If Maven Central refuses with 429, use Google's mirror in a Gradle init script outside the repository.
- The emulator needs `ANDROID_I_WANT_MY_TCG=yes` and `-accel off` without KVM, and is then very slow. Use `-gpu guest`: with `swiftshader_indirect` the emulator itself crashes after about a minute of her animated face. Push the APK with `adb push`, then `pm install`: `adb install` runs into time limits. For a release build with a local model: `-Pabi=x86_64 -Pbrain=http://10.0.2.2:8000/<file>`.
- Project files stop at 500 MB. The installer has 494.
