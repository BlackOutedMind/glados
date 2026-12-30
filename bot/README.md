# Discord bot

She answers when mentioned, replied to, or called with `!glados`. She joins calls and answers when she hears her name, plays music and memes, and organises game nights. `!help` lists the commands; most have a Portuguese name too.

## Install

Needs a Discord application with the **Message Content** intent switched on. An existing one can be reused. Stop its old bot first: two at once would both answer.

1. In this folder on the management server, create `.env` with at least:

   ```bash
   DISCORD_TOKEN=<token>
   GUILD_ID=<your server's id>
   MUSIC_URL=http://192.168.1.140:8780
   MUSIC_TOKEN=<from music/.env>
   ```

2. To keep polls and settings from an earlier version, copy its `state.json` (and `memes.json` and `memes/`, if any) into `data/`. Then:

   ```bash
   mkdir -p data && chmod 600 .env
   docker compose up -d --build
   docker compose logs -f      # wait for "Signed in"
   ```

3. `!status` in Discord, and `!setup` for the weekly poll. `!invite` gives a link for other servers.

If your user id isn't 1000, set `BOT_UID` and `BOT_GID`.

## Good to know

- **She acts with the rights of whoever asks.** No one can make her create an event, or read or write in a channel, that they couldn't themselves. She never pings anyone.
- **Online or away:** she shows as online while her model is loaded, and as away (Discord's yellow moon) while it isn't, or when no machine is free. She still answers then, but the first answer takes longer. The status follows within about 10 seconds, and checking never loads the model. It needs the current `orchestrator/`; with an older one she is always online.
- **Music:** a song that's asked for while another plays goes in the queue. `!repeat` is for one song, `!loop` for the whole queue, and `!shuffle` mixes what's waiting. `!radio` plays random songs from the library, and requests go before them; it needs the current `music/`, so update that first. Skipping a repeated song ends the repeat, and `!stop` ends everything. `!queue` shows what's next. All of it also works by asking her. A meme pauses the song.
- **Your todo list** is only for the Discord user ids in `TODO_USERS`. For everyone else she has no such tool. The same people can ask for the weather at your home (everyone can ask about other cities), switch the receiver's input, and turn computers and consoles on and off. In a **direct message** they can also ask for the lights and everything else exposed to Assist ("lights off" without a room is the whole house), request movies and shows in Jellyseerr ("request Severance", see `todo/README.md`), and music plays on the receiver at home instead of in a call. What she reads out is posted where you ask, so ask in private if others shouldn't see it. When you update, load the new `glados_weather` script in Home Assistant and rebuild `todo/` before the bot: older versions don't know that others may not hear about your home.
- **Calls:** her voice only knows English, so she answers in English there. Hearing is set to English; for Portuguese, set `STT_LANGUAGE=pt` and use a Whisper model whose name doesn't end in `.en`. You can pause after her name: she waits five seconds for the rest. What she hears and says is also posted in the channel she was called from: `VOICE_POST_TRANSCRIPTS=0` stops that.
- **Language:** in text she answers in English, and in Portuguese only to a message in Portuguese.
- **Encrypted calls:** Discord encrypts every call end to end, and discord.py can't receive sound. `hearing.py` does that itself. `davey` stays at 0.1.7: discord.py 2.7.1 doesn't work properly with 0.2. If she can't decrypt a call for a while, she leaves and rejoins.
- **Links** for `!learn` must be from YouTube, and downloads never fetch other addresses, so nobody can point her at your home network.

## The inbox

Choose a channel with `!setup inbox #channel`. Whatever the people in `TODO_USERS` write there gets a tag and is filed, without mentioning her. One message can hold several things.

| Tag | What happens |
| --- | --- |
| 📝 to-do | goes on your Home Assistant lists; she picks the list |
| 🎬 movie, 📺 show | requested in Jellyseerr. If several fit, she asks which: reply to her message with the answer |
| 🎵 music | downloaded to the library through slskd. She sends you a direct message when it is there, or if nobody had it |
| 📌 useful-info | kept in the list Useful info, with the whole message and a link to it |

- Small talk and questions in the channel get no tag and no answer. Mention her to talk there. Other people's messages are left alone.
- Anywhere else, `!sort <text>` does the same, and `!sort` as a reply files someone else's message, such as a friend's film tip.
- `!setup inbox off` stops it. The answer shows what the services said, not what she thinks she did.
- Rebuild `music/`, `todo/` and `orchestrator/` first. Movies and shows need Jellyseerr (`todo/README.md`), and music needs slskd (`music/README.md`).

## Grafana alerts

She sends you a direct message when a critical alert starts and when it's over: a line of hers, with Grafana's own facts under it. If her model is slow or down, you get the facts with a stock line. With `homeassistant/packages/glados_alerts.yaml` she also says new ones out loud between 9:00 and 22:00.

1. In `.env`, set `ALERT_TOKEN` to a long random text, such as from `openssl rand -hex 32`. Alerts go to the people in `TODO_USERS`, unless you set `ALERT_USERS`. Each must share a server with her and accept direct messages from its members. Then `docker compose up -d --build`.
2. Set up Grafana's side with [`grafana/`](../grafana/README.md). It has a starter set of critical alerts too.

   Or by hand: under Alerting > Contact points, add a **Webhook** with the URL `http://192.168.1.110:8772/alerts`, the authorization header scheme `Bearer` and the token as credentials. Then add a notification policy for `severity = critical` that goes there, with **Continue matching** on, and give the rules that matter the label `severity` = `critical` and a summary in plain words.
3. Press **Test** at the contact point: she should write to you.

Alerts with another severity are ignored, and ones without any are passed on, since you sent them here. Grafana repeats alerts that go on; she repeats them at most every 12 hours. She can't warn you when Grafana, the bot or their machine is down, so keep a second contact point for that.

## Reminders and calendar

The people in `TODO_USERS` can say "remind me to call mom at 5" anywhere. When it is time, `todo/` hands the reminder to port 8772 here, with `TODO_TOKEN` as the password, and she sends it to them in a direct message. Reading and cancelling reminders, and your Google Calendar, only work in **direct messages**. Rebuild `todo/` first.

The **morning digest** comes the same way, to `/digest` on that port: the day, the weather and the servers, at 8:00. See `todo/README.md`.

## Settings

All optional.

| Variable | Default | |
| --- | --- | --- |
| `ORCHESTRATOR_URL` | `http://192.168.1.110:11434` | |
| `BOT_NAME`, `BOT_AVATAR`, `BOT_RESET_NICKNAMES` | | Name, picture file, `1` to drop per-server nicknames |
| `BOT_TIMEZONE`, `BOT_TIMEZONE_LABEL` | `America/Sao_Paulo`, `Brasília time` | |
| `GLADOS_PROMPT_FILE` | `persona.md` | Her prompt on Discord |
| `GLADOS_HISTORY`, `GLADOS_TIMEOUT`, `GLADOS_THINK` | `12`, `180`, `0` | Messages remembered per channel, seconds, reasoning |
| `BARE_HOURS_PM` | `1` | "às 9" means 21:00 |
| `STT_LANGUAGE`, `TTS_VOICE` | `en`, `glados` | |
| `VOICE_LISTEN`, `VOICE_SPEAK_TEXT_REPLIES` | `1`, `1` | |
| `VOICE_WAKE_WORDS` | | More ways her name is misheard, comma-separated |
| `VOICE_RULES` | in `bot.py` | Extra prompt for calls |
| `VOICE_FOLLOW_UP_SECONDS` | `0` | Answer without her name for this long after she spoke |
| `VOICE_SILENCE_SECONDS`, `VOICE_MIN_SPEECH_SECONDS`, `VOICE_MAX_UTTERANCE_SECONDS` | `0.9`, `0.5`, `20` | |
| `VOICE_RMS_THRESHOLD` | `150` | Quieter than this is silence |
| `VOICE_IDLE_LEAVE_SECONDS` | `60` | |
| `MUSIC_VOLUME`, `MUSIC_DUCK`, `MUSIC_MAX_MINUTES` | `0.5`, `0.3`, `20` | The last one only without the music service |
| `MEME_PERMISSION` | `everyone` | Or `manage_messages`, for `!meme` |
| `MEME_MAX_SECONDS`, `MEME_MAX_COUNT`, `MEME_COOLDOWN_SECONDS` | `30`, `200`, `60` | |
| `BRAT_FONT`, `BRAT_BLUR`, `BRAT_SOFTNESS` | | |
| `TODO_URL`, `TODO_TOKEN`, `TODO_USERS` | | `http://192.168.1.140:8771`, the token from `todo/.env`, and your Discord user id (comma-separated for more people). Without all three she has no todo list, no reminders, no calendar, no weather, no receiver, no computers and consoles, and no home control. Music at home also needs `MUSIC_URL` and `MUSIC_TOKEN` |
| `REACTOR_URL`, `REACTOR_TOKEN`, `MINECRAFT_GUILDS` | | The Minecraft service, and the server ids it's linked to |
| `ALERT_TOKEN`, `ALERT_USERS` | | For Grafana's alerts, see above. Discord user ids, comma-separated |
| `ALERT_SEVERITIES`, `ALERT_REPEAT_HOURS`, `ALERT_PORT` | `critical`, `12`, `8772` | Severities to pass on, comma-separated, or `*` for all |
| `ALERT_SPEAK_URL` | | Home Assistant's webhook for saying alerts out loud: `http://192.168.1.110:8123/api/webhook/<secret>` |
| `MINECRAFT_LANGUAGE`, `MINECRAFT_BATCH_SECONDS` | `Brazilian Portuguese`, `5` | |
