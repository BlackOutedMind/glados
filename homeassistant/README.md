# Home Assistant

Makes her the voice assistant, and gives her the to-do lists, reminders, your calendar, music, the weather forecast, the receiver, shows on a Fire TV, power for computers and consoles, and requests for movies and shows. Tested with Home Assistant 2026.12.2.

## Voice and chat

1. Under Settings > Devices & services, add **Wyoming Protocol** twice: host `192.168.1.110` with port `10200` (speech) and with port `10300` (hearing). If they're already there with these ports, leave them.
2. Add **Ollama** with `http://192.168.1.110:11434`, then a conversation agent on it: model `glados:latest`, the text of [`prompt.md`](prompt.md) as instructions, "Assist" allowed to control Home Assistant, context window `8192`.
3. Under Settings > Voice assistants, add an assistant with that agent, `faster-whisper` and `glados`.

Her personality comes with the model. `prompt.md` only says what she can do here. The orchestrator uses the same context size for everyone, whatever is set here.

### Lights

- Put the lights and the phone or speaker she listens through in the same area. "Lights off" means the area she hears you in, and an area without lights fails.
- Avoid two areas with nearly the same name, and delete empty ones.
- Home Assistant only finds a light by its exact name or alias, so add what you call it as an alias.

## "Hey GLaDOS" on a phone

On a fast phone, the [GLaDOS app](../phone/app/README.md) does this and makes her voice too. On any other, or to try it first:

[Ava](https://github.com/brownard/Ava), an Android app, listens on the phone and sends sound to Home Assistant only after the wake word. Needs Android 8 or newer and a phone that stays plugged in.

1. Install Ava, allow the microphone, and set its battery use to unrestricted.
2. Copy the `wakeword` folder to the phone. In Ava's settings, choose it under **Custom wake words** and pick **Hey GLaDOS**. Then start the service.
3. In Ava's settings under **Sounds**, choose `listening.wav` from the same folder as the **Custom wake sound**, and turn on **Error sound**. Ava doesn't hear you until its wake sound has ended, and its own takes a second, so the start of a quick command gets lost. Without the error sound, a command she couldn't make out sounds like no reply at all.
4. Under Settings > Devices & services, add the discovered **ESPHome** device, or the phone's address with port 6053, and choose her assistant for it.

With two phones, `packages/glados_ears.yaml` keeps the second one muted and unmutes it after the first has been offline for 30 seconds. Check the entity ids in it, copy it to `packages`, and restart Home Assistant. Without it, both phones may answer you.

The wake word is by [Tater Totterson](https://github.com/TaterTotterson/Tater-Wake-Words) (MIT). With computer-made voices it woke for 99% of clear phrases, 95% of distant ones and 86% of noisy ones, and by mistake 5 times in 5.4 hours of recorded speech. For fewer mistakes, raise `probability_cutoff` in the `.json` to `0.98`. "Hey Carlos" also wakes her. Ava's port has no password, so use it only at home.

## Todo list

The lists are Home Assistant's own, one per category. Chat and Discord use the same ones through `todo/`.

1. Under Settings > Devices & services, add **Local To-do** once for each list: `Home`, `Work`, `Projects`, `Errands`. Then set up `todo/`.
2. Copy `packages/glados_todo.yaml` to the `packages` folder (steps 1 and 2 under Music).
3. In `secrets.yaml`, with the token from `todo/.env`:

   ```yaml
   glados_todo_auth: "Bearer <TODO_TOKEN>"
   ```

4. Check the configuration, and restart Home Assistant.
5. Under Settings > Voice assistants > Expose, expose the scripts **Add a task**, **Read the tasks**, **Finish a task** and **Delete a task**, and **stop exposing the to-do lists themselves**. With the lists exposed, she also gets Home Assistant's own to-do tools. In a test those left finished tasks open while she claimed they were done.

`prompt.md` tells her how to use the scripts. Leave its four to-do lines out if you don't set this up.

## Reminders and calendar

Needs `todo/`, see Reminders and Google Calendar in its README.

1. Copy `packages/glados_reminders.yaml` and `packages/glados_calendar.yaml` to the `packages` folder (steps 1 and 2 under Music). They use the same `glados_todo_auth` as the to-do list. Check the phones' entity ids at the end of the first one.
2. Check the configuration, and restart Home Assistant.
3. Under Settings > Voice assistants > Expose, expose the scripts **Set a reminder**, **Read the reminders**, **Cancel a reminder**, **Read the calendar**, **Add a calendar event**, **Change a calendar event** and **Delete a calendar event**. Don't expose **GLaDOS says a reminder**.

`prompt.md` has five lines about them. Leave them out if you don't set this up.

## Weather

The forecast comes from [Open-Meteo](https://open-meteo.com), which needs no account. Home Assistant asks it for the weather at your Home zone every 30 minutes.

1. Under Settings > Devices & services, add **Open-Meteo** and pick the zone **Home**.
2. Copy `packages/glados_weather.yaml` to the `packages` folder (steps 1 and 2 under Music).
3. Check the configuration, and restart Home Assistant.
4. Under Settings > Voice assistants > Expose, expose the script **Weather forecast**.

Home Assistant only shows her the current weather by itself, so the script reads the forecast: up to seven days, with the hours when it rains. Chat and Discord get the same text through `todo/`. It gives amounts of rain, not chances.

When you name another city, the script finds it and its forecast at Open-Meteo directly, in your home's units and the city's own time.

`prompt.md` has one line about the weather. Leave it out if you don't set this up.

## Receiver

For a receiver in the **Denon AVR Network Receivers** integration (Denon or Marantz). Without this she can play music on it, but not switch its input, and she can only turn it on or off by the name it has in Home Assistant.

1. Copy `packages/glados_receiver.yaml` to the `packages` folder (steps 1 and 2 under Music).
2. Copy `custom_sentences/en/glados_music.yaml` as well (see Music), check the configuration, then restart Home Assistant.
3. Under Settings > Voice assistants > Expose, expose the scripts **Receiver inputs**, **Switch the receiver input** and **Receiver power**, and **stop exposing the receiver's own media players**, the HEOS one too. The scripts do everything she needs with it. With the players exposed as well, she sees one receiver as two or three devices with different names, and doesn't know which of them "the AVR" is.

She finds an input by a few words: "steam" is `Steam Deck`, and "network" is `NET`. If two inputs fit, she asks which one. For your own words, rename the input on the receiver. If the receiver is off, she turns it on. Afterwards she reads the input back, because Home Assistant reports no error when the receiver refuses.

Chat and Discord use the same scripts through `todo/`. With more than one receiver, write yours in the file. `prompt.md` has four lines about the receiver. Leave them out if you don't set this up.

## Shows

Opens Jellyfin on a Fire TV and starts what you name, with the receiver on the right input. Needs the scripts under Receiver, and `todo/`. New Fire TV sticks with Vega OS don't work, because Home Assistant can't control them.

1. On the Fire TV, open Settings > My Fire TV > About and press the middle button seven times on its name. Then turn on **ADB debugging** under Developer Options. The address is under About > Network. Give it a fixed one in your router.
2. In Home Assistant, add **Android Debug Bridge** with that address. The Fire TV asks for permission: tick "Always allow from this computer" and accept.
3. Set up Shows in `todo/README.md`.
4. Copy `packages/glados_watch.yaml` to the `packages` folder (steps 1 and 2 under Music), check the configuration, and restart Home Assistant.
5. Under Settings > Voice assistants > Expose, expose the script **Watch a show**, and don't expose the Fire TV's media player.

`prompt.md` has one line about shows. Leave it out if you don't set this up.

## Servers

"How are my servers?" by voice. Needs the to-do list above and the overview in [`todo/`](../todo/README.md#server-overview).

1. Copy `packages/glados_servers.yaml` to the `packages` folder (steps 1 and 2 under Music).
2. Check the configuration, then reload **Scripts** under Developer tools > YAML.
3. Under Settings > Voice assistants > Expose, expose the script **Check the servers**.

`prompt.md` has one line about the servers. Leave it out if you don't set this up.

## Movies and shows

"Request Severance" searches Jellyseerr and requests it. Set up the requests in [`todo/`](../todo/README.md#movies-and-shows) first.

1. Copy `packages/glados_requests.yaml` to the `packages` folder (steps 1 and 2 under Music). It uses the same `glados_todo_auth` in `secrets.yaml` as the todo list.
2. Check the configuration, and restart Home Assistant.
3. Under Settings > Voice assistants > Expose, expose the script **Request a movie or show**.

`prompt.md` has one line about this. Leave it out if you don't set this up.

## Critical alerts

She says Grafana's critical alerts out loud between 9:00 and 22:00, on the first phone that is online. Set up the alerts in [`bot/`](../bot/README.md#grafana-alerts) first.

1. Copy `packages/glados_alerts.yaml` to the `packages` folder (steps 1 and 2 under Music). Check the entity ids and hours in it.
2. Make a long random text, such as with `openssl rand -hex 32`. Put it in `secrets.yaml`:

   ```yaml
   glados_alert_webhook: "<random text>"
   ```

   and in the bot's `.env`: `ALERT_SPEAK_URL=http://192.168.1.110:8123/api/webhook/<random text>`. Anyone on your network who knows it can make her talk.
3. Check the configuration, restart Home Assistant, and recreate the bot with `docker compose up -d`.

## Computers and consoles

She turns the desktop, a PlayStation 4 and a PS3 on and off, and says which are on. Before she shuts down the desktop or the PS3 she asks, and only a second request within two minutes does it. The question is kept in Home Assistant, not left to the model.

| | On | Off |
|---|---|---|
| Desktop | Wake on LAN, over the network cable | Shuts down over SSH, with a key that can do nothing else |
| PlayStation 4 | Only from rest mode | Goes to rest mode |
| PS3 with webMAN MOD | Only with PEX or DEX firmware, over Wake on LAN | Shuts down |
| PS3 without it | No | No |

**The desktop**

1. In its BIOS, turn on Wake on LAN (often "Power on by PCI-E"), and turn off "ErP" or "Deep Sleep".
2. In Home Assistant's config folder, make the key: `ssh-keygen -t ed25519 -N "" -C glados-power -f .ssh/glados_power` (create `.ssh` first, with `chmod 700`).
3. Add [`hosts/desktop/glados-power.nix`](../hosts/desktop/glados-power.nix) to NixOS, with the network interface and the text of `glados_power.pub`, and run `sudo nixos-rebuild switch`.
4. In `secrets.yaml`, with the address that `ip link` shows for that interface:

   ```yaml
   glados_desktop_mac: "<MAC address>"
   ```

**The PlayStation 4**

1. On the console, under Settings > Power Save Settings > Set Features Available in Rest Mode, turn on **Stay Connected to the Internet** and **Enable Turning On PS4 from Network**.
2. In Home Assistant, add **Sony PlayStation 4** and follow it. It needs the PS4 Second Screen app on a phone once, and the code under Settings > Mobile App Connection Settings > Add Device.

**The PS3**

This needs custom firmware or PS3HEN with webMAN MOD, and the [PlayStation 3 integration](https://github.com/SDR3078/ps3-home-assistant). Turning it off works with that alone. The wake signal needs PEX or DEX firmware (with any other, remove the PS3's `start` line from the package, and she says that she can't turn it on), where **Wake On LAN** is in the debug settings, and the console in standby (red light). Its fan may then keep running in standby. The integration's own setup can stay without a startup script: the package has one.

If it wakes after you turn it off with the controller, but not after she did, update webMAN MOD: older versions shut down in a way that loses the wake signal.

**Then**

1. Copy `packages/glados_power.yaml` to the `packages` folder (steps 1 and 2 under Music). Your devices and what you call them are in it. Remove what you don't have.
2. Check the configuration, and restart Home Assistant. It has to run with Docker's host network, or the wake signal doesn't leave the container.
3. Under Settings > Voice assistants > Expose, expose the scripts **Computer and console power** and **Computers and consoles**. Don't expose `switch.glados_desktop`, the PlayStations or **GLaDOS power signal** and **GLaDOS PS3 wake signal**, or she can skip the question.

`prompt.md` has two lines about this. Leave them out if you don't set this up. Chat and Discord use the same scripts through `todo/`. The servers aren't in the list, because she runs on them.

## Music

Needs `music/` running.

1. Copy `packages/glados.yaml` to a `packages` folder beside `configuration.yaml`, and `custom_sentences/en/glados_music.yaml` to `custom_sentences/en/` there.
2. In `configuration.yaml`:

   ```yaml
   homeassistant:
     packages: !include_dir_named packages
   ```

3. In `secrets.yaml`, with the token from `music/.env`:

   ```yaml
   glados_music_auth: "Bearer <MUSIC_TOKEN>"
   ```

4. Check the configuration under Developer tools, and restart Home Assistant.
5. Under Settings > Voice assistants > Expose, expose the scripts **Play music**, **Stop music**, **Skip the song**, **Clear the queue**, **What is playing** and **Receiver volume**. She can't use them before that.

Short sentences such as "stop the music", "skip", "clear the queue", "what's playing?", "set the volume to 30" and "turn off the AVR" are in `custom_sentences/` and skip the model, so they answer at once. They also replace Home Assistant's own commands for them, which know no limit for the volume and pause each of the receiver's players separately. This needs "Prefer handling commands locally" in the voice assistant's settings; without it, she uses the scripts herself.

The scripts return what happened, so automations can use them too.
