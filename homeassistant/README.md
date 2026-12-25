# Home Assistant

Makes her the voice assistant, and lets her play music. Tested with Home Assistant 2026.12.2. There is no "Hey GLaDOS" wake word yet.

## Voice and chat

1. Under Settings > Devices & services, add **Wyoming Protocol** twice: host `192.168.1.110` with port `10200` (speech) and with port `10300` (hearing). If they're already there with these ports, leave them.
2. Add **Ollama** with `http://192.168.1.110:11434`, then a conversation agent on it: model `glados:latest`, the text of [`prompt.md`](prompt.md) as instructions, "Assist" allowed to control Home Assistant, context window `8192`.
3. Under Settings > Voice assistants, add an assistant with that agent, `faster-whisper` and `glados`.

Her personality comes with the model. `prompt.md` only says what she can do here. The orchestrator uses the same context size for everyone, whatever is set here.

## Music

Needs `music/` running.

1. Copy `packages/glados.yaml` to a `packages` folder beside `configuration.yaml`.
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
5. Under Settings > Voice assistants > Expose, expose the scripts **Play music** and **Stop music**. She can't use them before that.

The scripts return what happened, so automations can use them too.
