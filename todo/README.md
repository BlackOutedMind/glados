# GLaDOS todo list

Also her reminders, your Google Calendar, and more, see below. Your tasks are in Home Assistant's to-do lists, one list per category: Home, Work, Projects, Errands. You can edit them in its app and dashboards, and by voice (`homeassistant/README.md`). `server.py` is a small service that lets Open WebUI and the Discord bot use the same lists.

If you don't name a category, her model picks the list that fits: one you have, or Home, Work, Shopping, Errands, Health or Projects, which is made when it is first needed. If the model can't be reached (`ORCHESTRATOR_URL`), the task goes to Home. If you name a category that doesn't exist, she makes a new list for it. Finished tasks stay in their list, ticked off.

## Install

1. Create the lists in Home Assistant, as in `homeassistant/README.md`.
2. In Home Assistant, open your profile > Security and create a **long-lived access token**. It has to belong to an administrator if she should be able to make new lists.
3. On the Tesla P4 VM, in this folder, create `.env`:

   ```bash
   TODO_TOKEN=<openssl rand -hex 24>
   HA_TOKEN=<the token from step 2>
   HA_URL=http://192.168.1.110:8123
   ```

   The token can control all of Home Assistant, so keep the file private: `chmod 600 .env`. Then:

   ```bash
   docker compose up -d --build
   ```

4. Give her the tools in Open WebUI, using `TODO_TOKEN` from `.env`:

   ```bash
   TODO_TOKEN=<token> OPENWEBUI_URL=http://192.168.1.140:6700 OPENWEBUI_API_KEY=<key> python3 openwebui/apply.py
   ```

   Set `TODO_TOKEN` every time you run `apply.py`, and `MUSIC_TOKEN` if you use the music; a tool without its token is switched off again.

5. For Discord, set `TODO_URL`, `TODO_TOKEN` and `TODO_USERS` as in `bot/README.md`.
6. In a GLaDOS chat: "Add laundry to my todo list, under home."

### Moving from a TODO.md

Earlier versions kept a markdown file. Copy its open tasks into the lists, with the folder it is in:

```bash
docker compose run --rm -v /srv/glados/todo:/old:ro todo python server.py import /old/TODO.md
```

This doesn't change the file, so keep it as a backup. Finished tasks aren't copied. Running it twice adds nothing twice, except tasks you finished in between.

## Useful info

"Save this: the air filter is size 20x25" keeps it in the list **Useful info** in Home Assistant, with the full text as the item's description. "What size is the air filter?" finds it again. It isn't read out with your tasks. Delete an item in Home Assistant, or with "remove the air filter from Useful info".

## Shows on the Fire TV

"I want to watch a show" turns on the receiver and the Fire TV, switches to it and opens Jellyfin. With a title, the show starts: the next episode, from where you stopped, or the season and episode you name. Films work too. Set up Shows in `homeassistant/README.md` first, then:

1. In Jellyfin, open Dashboard > API Keys and create one for GLaDOS. It has full access to Jellyfin, so keep it only in `.env`:

   ```bash
   JELLYFIN_KEY=<the key>
   ```

2. `docker compose up -d --build`

On the Fire TV, Jellyfin has to be the official app, signed in, with a user it opens with by itself. "Next episode" is that user's. Without the key she can still open Jellyfin, but not pick a show.

More settings in `.env`, if she needs them: `JELLYFIN_URL` (http://192.168.1.140:8096), `FIRE_TV_INPUT`, the receiver's input (Fire TV; `FireTV` fits too), and `FIRE_TV`, the entity id in Home Assistant if it has more than one Fire TV.

If more than one TV has ever used your Jellyfin server, at a friend's home too, she starts nothing until `JELLYFIN_DEVICE` says which one is yours. It takes the device's name, or its id if two have the same name. This lists them, with the user and when each was last used:

```bash
curl -s -H "Authorization: MediaBrowser Token=$JELLYFIN_KEY" http://192.168.1.140:8096/Devices | python3 -c '
import json, sys
for d in json.load(sys.stdin)["Items"]:
    if "Android TV" in (d.get("AppName") or ""): print(d["Id"], d["Name"], d["LastUserName"], d["DateLastActivity"][:16])'
```

## Server overview

"How are my servers?" gives a few sentences: the alerts that are firing, what is down, the fullest disks and the memory in use. It reads Grafana, and Prometheus through it, so Prometheus needs no open port.

Run `grafana/apply.py`, which prints the line `GRAFANA_TOKEN=...` for `.env`, then `docker compose up -d --build`. The token can only look. Set `GRAFANA_URL` if it isn't `http://192.168.1.110:3000`, and `IGNORE_SERVICES` to the names of services that may be down. For voice, see Servers in `homeassistant/README.md`.

### Movies and shows

She can request a movie or show for Jellyfin in Jellyseerr (or Seerr, its new name). Add to `.env`, then `docker compose up -d --build`:

```bash
JELLYSEERR_URL=http://<host>:5055
JELLYSEERR_KEY=<the API key from Jellyseerr's Settings > General>
JELLYSEERR_USER=<optional, the number of a Jellyseerr user>
```

- The key has full control of Jellyseerr. Without `JELLYSEERR_USER`, requests are the first administrator's, so they are **approved at once** and start downloading. With the number of a user who has no auto-approve, they wait for your approval. The number is at the end of the address of that user's page in Jellyseerr.
- If several titles fit, such as Dune (1984) and Dune (2021), she asks which one. If one is far better known than the others, she takes it, and says its title and year.
- A show means all its seasons that are still missing, without the specials. For more than 5, she asks first. "Season 2", "seasons 1 to 3" and "the latest season" work too.
- If it's already in the library or already requested, she says so, and requests nothing. She never requests 4K.
- She can't cancel a request. Do that in Jellyseerr.

## Reminders

"Remind me to call mom at 5", "in 20 minutes", "every Monday at 8". When it is time, she says it on the first phone at home that is online, and sends it as a Discord message.

- For the voice, set up Reminders in `homeassistant/README.md`. For Discord, the bot needs `TODO_TOKEN` and `TODO_USERS`, and this service reaches it at `BOT_URL` (`http://192.168.1.110:8772`). Set `BOT_URL=` in `.env` to leave Discord out.
- A reminder is said at the time you chose, at night too. If neither way works, she tries again every minute: out loud for 15 minutes, on Discord for a day. After a restart, what was missed comes late, and she says so.
- A day without a time means 9:00. "At 5" is the next likely 5 o'clock, and she says which time she took. "Remind me again in 10 minutes" is about the last one.
- Repeats go by days, weeks, months and years, not by hours. To change a reminder, cancel it and set a new one.
- The time zone is the one in Home Assistant. The reminders are in the Docker volume `glados-todo_data`, so `docker compose down -v` deletes them.

## Google Calendar

She reads your calendar, adds events and people's dates ("add Leo's birthday on March 3" comes back every year), moves, changes and deletes. She reads every calendar that is ticked in Google Calendar, shared ones too, and writes to your own unless you name another. She never sends invitations or notices to guests. Deleted events stay in Google Calendar's trash for 30 days.

This needs your own access at Google. It is free, and works only for the account you create it with.

1. Open [Google's page for personal apps](https://console.cloud.google.com/auth/overview/personal) with the account that has your calendar. Choose **Desktop app**, tick **Use this client for an AI-powered agent**, accept the terms, press **Continue**, then **Download JSON**.
2. Switch on the [Google Calendar API](https://console.cloud.google.com/apis/library/calendar-json.googleapis.com) for the new project (`personal-mode-app` unless you renamed it).
3. On the computer with your browser, in this folder: `python3 google_login.py`. It takes the file from your downloads, opens Google's page, and shows three lines after you allow both permissions.
4. Put the lines in `.env` here, then `docker compose up -d --build`. With them, anyone can change your calendar, so delete the downloaded file and keep `.env` private.

An app in this personal mode needs no review by Google, and its login [doesn't end after 7 days](https://support.google.com/cloud/answer/15549945) as it does for apps in testing. It does end if she doesn't use it for six months or you withdraw it in [your Google account](https://myaccount.google.com/connections). Then she says so: run step 3 again.

- She tells you what she did with the day and time, since a small model or a microphone can get words wrong. "Dinner at 8" is in the evening, "at 5" is in the afternoon, and for the rest say AM or PM.
- An event without an end lasts an hour. Moving a repeating event moves only that one. Deleting can be for all of them.
- 3/4 can be March or April, so she asks. Say the month's name.

## Morning digest

At 8:00 she sends the people in `TODO_USERS` a direct message on Discord: her line, then

- today's events with their names, and the weather
- alerts and what is down, the three main disks with how much they grew, and the health of every disk
- CPU and memory spikes of the last 24 hours, with the time and how long they lasted
- every container on every machine, by name
- new movies, shows and albums, and the system updates that wait

⚠️ marks what needs you. What can't be read is called unknown. If the bot is off, she tries again until noon.

- `DIGEST_AT` in `.env` is the time, `08:00` in Home Assistant's time zone. Empty means no digest. Started between then and noon, this service sends the one of that day at once.
- `DIGEST_DISKS` names the main disks as Proxmox calls its storages, separated by commas. Without it, they are the three biggest that aren't folders or backups.
- It uses what you have set up above: Google Calendar, the server overview, Jellyfin and Jellyseerr. With `JELLYFIN_KEY` the new media has single episodes and albums, with only Jellyseerr just movies, shows and seasons.
- Disk health comes from the metrics `disk_health_*` in Prometheus.
- What is in `IGNORE_SERVICES` is left out, containers too.
- See it now: `docker compose exec todo python server.py digest`. Add `send` to also get it on Discord.

Containers and updates need a small script on each machine, since Prometheus doesn't know them:

1. Put `REPORT_TOKEN=<openssl rand -hex 24>` in `.env`, then `docker compose up -d --build`. The token can only hand in reports.
2. On each machine, as a user who may run `docker ps`, put `hosts/report/report.py` in a folder where it can stay, and run `python3 report.py install`. It asks for the token and reports every 15 minutes through that user's cron.

It needs no root, changes nothing on the system and installs no updates. For the updates it keeps its own copy of apt's package lists, so they are right even where nobody runs `apt update`. It works on a machine without Docker too, such as Proxmox itself. `report.py --print` shows what it sends, `report.py remove` ends it.

## Good to know

- `list_inputs`, `switch_receiver` and `receiver_power` use the scripts under Receiver in `homeassistant/README.md`. Without them she says that the inputs are unknown.
- `watch_show` starts shows, see above.
- `device_power` and `device_status` use the scripts under Computers and consoles there.
- The service also has `get_weather`, which reads the forecast from the script under Weather in `homeassistant/README.md`. Without that script she says the weather is unknown.
- If Home Assistant or this service is off, she says that the list can't be reached.
- Every to-do list in Home Assistant is a category here, a shopping list too.
- Only Open WebUI admins can use the lists until you give others access to the "GLaDOS todo list" connection in the admin settings.
- Gemma sometimes writes the call out as text (`add_todo{...}`) and claims it's done. The orchestrator turns that into a real call, so connect Open WebUI through it. Keep `temperature` low in `openwebui/chat.toml` too: at 1.0 she skipped half the calls.
- `request_media` only needs Jellyseerr, not Home Assistant. Without its settings she says that requests aren't set up.
- `control_home` is for the lights and every other device without a tool of its own, in Open WebUI and in direct messages on Discord. It passes a request to her voice assistant in Home Assistant, which can use everything you exposed to Assist. If you have several assistants and none, or more than one, has GLaDOS in its name, set `HA_AGENT` to the right one, such as `conversation.glados`.
- Other settings in `.env`: `TODO_PORT` (8771), `TODO_DEFAULT_CATEGORY` (Home) and `HA_AGENT`. If you change the port, change `url` in `openwebui/chat.toml` too.
