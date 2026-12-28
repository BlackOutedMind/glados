# GLaDOS as an Android app

One app instead of [Ava](../../homeassistant/README.md) and the voice service in [Termux](../README.md). It listens for "Hey GLaDOS", talks to Home Assistant, makes her voice for the whole home, and shows her on the screen: hanging from the ceiling, looking at whoever talks to her, with what she heard and what she says. Android 9 or newer, 64-bit ARM, about 1.2 GB of free memory for the voice.

Tried on a simulated phone only, not yet on a real one.

## Install it

1. Stop the two old programs, which use the same ports. In Ava, stop the service and turn off **Autostart service**. In Termux:

   ```bash
   rm ~/.termux/boot/glados-voice ~/.termux/boot/open-ava   # only links, so that they don't start with the phone
   pkill -f start.sh; pkill -f server.py
   ```

   Leave both installed until you trust the new one.
2. Copy `glados.apk` to the phone and open it. Android asks once whether your file manager may install apps, and may warn that it doesn't know the developer.
3. Open GLaDOS. Allow the microphone, notifications, and running in the background. The first start unpacks her voice, which takes a while. She says so on the screen.
4. Open the settings with the button at the bottom:
   - **MAC address**: enter the one that Home Assistant shows on Ava's device page (Settings > Devices & services > ESPHome). Home Assistant then takes the app for the same phone, and automations keep working. Without Ava before, leave it.
   - **Name**: the name Ava had.
   - **Start with the phone**: allow GLaDOS to display over other apps. Android lets no app open itself without that.
   - **Phone's settings for GLaDOS**: on a OnePlus, under Battery usage, allow background activity and auto launch. Also lock the app with the padlock in the recent apps.
   - **Restart her**.
5. If Home Assistant didn't know the phone, add the discovered **ESPHome** device, or the phone's address with port 6053, and choose her assistant for it.

The orchestrator needs no change: her voice answers on port 10201, as in Termux. Neither port has a password, so keep the phone on your home network.

To go back, uninstall the app, start Ava's service, and in Termux:

```bash
ln -s ~/glados-phone/start.sh ~/.termux/boot/glados-voice
ln -s ~/glados-phone/open-ava.sh ~/.termux/boot/open-ava
sh ~/glados-phone/start.sh &
```

## Use it

- "Hey GLaDOS", or a tap on the screen. You can talk on right after the wake word.
- "Stop", or a tap, while she talks or a timer rings.
- The microphone button makes her deaf, as does the switch in Home Assistant.
- Leave her on the screen. The phone closes background apps, but not the one it shows. When nothing happens the picture gets dark and moves a little. If she does get closed, she opens again within about ten minutes.

When something fails, she shows and sounds it, instead of staying silent. **Share the log** in the settings has the times of every step and the exact error. It also has what you said.

## How it differs from Ava and Termux

- Her replies go straight from text to speech in the phone. She starts to speak while the rest of the sentence is still being made. If the voice isn't loaded, she plays the sound from Home Assistant.
- If the orchestrator streams her voice, she plays the stream, and falls back to the voice in the phone.
- Ava hears nothing during its wake sound. This keeps what you say from the wake word on.
- An old connection that died can't keep Home Assistant out, and every step has a time limit.
- The language model that guides her tone has 4-bit weights in part, so that everything fits in one file. That moves her melody about 40 times less than her own randomness does between two readings.

## What leaves your home

Nothing that this app sends. [ONNX Runtime](https://github.com/microsoft/onnxruntime/blob/main/docs/Privacy.md), which runs her voice, reports device details and usage to Microsoft by default. That is off since version 1.2: the part that sends is left out, and the library is told not to. Check it again when you update the library.

## Build it

Needs the Android SDK, with the versions in `build.gradle.kts`, and Java 17 or newer. First make the voice (step 1 in [`../README.md`](../README.md), but with `python phone/convert.py --app`). Then:

```bash
export GLADOS_KEYSTORE=/path/to/glados.jks GLADOS_KEYSTORE_PASSWORD=...
./gradlew assembleRelease        # build/outputs/apk/release/
```

Android only updates an app when the new one has the same key, so keep the key, and never in this repository. `-Pabi=x86_64` builds for an emulator, `-Pvoice=no` without her voice.

`./gradlew testDebugUnitTest` checks conversations, failures and her voice. `./gradlew connectedDebugAndroidTest -Pabi=x86_64 -Pvoice=no` checks the wake word on an emulator.

### Check it against the original

`Frontend.kt` has to turn text into exactly what `voice/` gives the voice model. After a change to it or to `voice/speech_text.py`, make the folder for Termux too and compare, with any text files:

```bash
python src/test/readings.py /path/to/glados-phone some.txt > /tmp/readings.tsv
GLADOS_READINGS=/tmp/readings.tsv ./gradlew testDebugUnitTest --tests '*ReadingTest*'
```

The last time, 3,633 texts gave the same.

## Credits

- [Ava](https://github.com/brownard/Ava) (Apache 2.0, `LICENSE-APACHE.txt`): the connection to Home Assistant, the wake word and the sound features are adapted from it.
- [TensorFlow](https://github.com/tensorflow/tensorflow) (Apache 2.0) and [KISS FFT](https://github.com/mborgerding/kissfft) (BSD-3-Clause): the C code in `src/main/cpp`.
- [ESPHome](https://github.com/esphome/esphome) (MIT for these parts): `esphome.proto`.
- [Style-Bert-VITS2](https://github.com/litagin02/Style-Bert-VITS2) (AGPL-3.0): how text becomes sounds follows it.
- [microWakeWord](https://github.com/kahrendt/microWakeWord) by Kevin Ahrendt (Apache 2.0): the "stop" model. "Hey GLaDOS" is by Tater Totterson (MIT).
