# Music

Runs on the Tesla P4 VM, where the music is. Port 8780.

| Asked from | Plays |
| --- | --- |
| Discord | the library, else a YouTube download, in the call |
| anywhere else, something named | the library, else Spotify, on the receiver |
| anywhere else, "Sirius XM" | that HEOS favorite, on the receiver |
| anywhere else, nothing named | what Spotify was last playing, else the radio favorite, else liked songs, on the receiver |

Naming another Spotify device ("on my laptop") plays there, from Spotify. "On Spotify" skips the library, "from my library" skips Spotify, and "on the AVR", "on the home theater" and the like are the usual place.

From Spotify's results she takes the one closest to the words, not the first: "Creep by Radiohead" isn't TLC's. Just a band's name plays its music, and a kind of music ("some jazz") plays a playlist.

**Volume** goes to a number, up, down or mute, on the receiver. Above `VOLUME_MAX` it is refused. A jump of more than `VOLUME_JUMP` has to be asked for twice, in case the number was misheard. This only covers requests through this service, so set the receiver's own volume limit as well if it has one.

**What's playing** comes from Spotify, HEOS or the receiver, whichever is on. For an input that gives no title, such as a game console, she names the input.

## Install

1. In this folder, create `.env`:

   ```bash
   MUSIC_TOKEN=<openssl rand -hex 24>
   MUSIC_FOLDER=/path/to/music        # the real folder, not a link to it from inside a share
   MUSIC_TEMP=/path/to/temp           # YouTube downloads, deleted after 7 days
   HA_URL=http://192.168.1.110:8123
   HA_TOKEN=<Home Assistant: your profile > Security > long-lived access token>
   AVR_ENTITY=media_player.<receiver, from the Denon AVR integration>
   HEOS_ENTITY=media_player.<receiver, from the HEOS integration>
   HEOS_DEFAULT_FAVORITE=<name or number of the HEOS favorite>
   SPOTIFY_AVR_DEVICE=<the receiver's name in Spotify>
   SPOTIFY_CLIENT_ID=
   SPOTIFY_CLIENT_SECRET=
   SPOTIFY_REFRESH_TOKEN=
   ```

2. Start it:

   ```bash
   chmod 600 .env && mkdir -p data
   docker compose up -d --build
   curl -s http://localhost:8780/status      # "tracks" should not be 0
   ```

3. For Open WebUI, run `openwebui/apply.py` with `MUSIC_TOKEN` set. For Home Assistant, see `homeassistant/README.md`. For Discord, put the token in `bot/.env`.

Without the Spotify or Home Assistant lines the rest still works, and she says what's missing.

**Spotify** needs Premium and an app from [developer.spotify.com](https://developer.spotify.com/dashboard). The refresh token needs the scopes `user-read-playback-state user-modify-playback-state user-library-read`.

A Spotify login [lasts 180 days](https://developer.spotify.com/documentation/web-api/tutorials/refreshing-tokens), however often it's used. After that she says that someone has to sign in again: get a new refresh token, put it in `.env` and run `docker compose up -d`. If Spotify replaces the token earlier, the new one is kept in `data/spotify.json`, so keep that folder private. A new sign-in in `.env` always goes first.

## API

`POST /play {query, source, requester, device, volume}`, `POST /stop`, `POST /stopped` (someone stopped the music in a Discord call: for 8 seconds nothing starts here unless it is named), `POST /skip {direction}`, `POST /clear` (forgets what comes next), `POST /volume {level, change}` and `POST /playing` answer `{ok, action, title, message}`, plus `url` for `source: "discord"`. They need `Authorization: Bearer <MUSIC_TOKEN>`. `POST /rescan` reads the library again; that also happens every 6 hours.

`POST /radio {query, avoid}` picks a random song from the library for a Discord call, of one artist or album if `query` names it. `avoid` lists the `id`s of the latest songs.

`POST /fetch {title, artist, kind}` starts getting a song or album for the library and answers `{ok, message, id}`. `POST /fetched {id}` says how it goes: `{state, message}`, with `working`, `done`, `failed` or, after a restart, `unknown`.

Links to files can't be guessed and stop working 12 hours after they were last used.

Other settings: `PUBLIC_URL` (`http://192.168.1.140:8780`), `LIBRARY_READ_TAGS`, `LIBRARY_RESCAN_HOURS`, `TEMP_MAX_DAYS`, `MUSIC_MAX_MINUTES` (15), `DOWNLOAD_SEARCH_SUFFIX`, `FILE_LINK_HOURS`, `PHONE_DEVICE_NAMES`, `PHONE_DEVICE_TYPES`, `PHONE_RESUME`, `AVR_WAKE_SECONDS` (25), `VOLUME_MAX` (60), `VOLUME_JUMP` (20), `VOLUME_STEP` (5), `MUSIC_UID` and `MUSIC_GID` (1000).

**Clearing the queue on Spotify:** its API can't do that. So the service starts the current song again from where it is, which drops the album or playlist around it, and skips songs that were queued by hand one by one. The receiver is muted for those few seconds.

## Downloads for the library

"Download Creep by Radiohead" or "get the album Discovery" puts it in the library for good, through [slskd](https://github.com/slskd/slskd). This is separate from the YouTube downloads for calls, which are deleted after a week. Add to `.env`, then `docker compose up -d --build`:

```bash
SLSKD_URL=http://<host>:5030
SLSKD_KEY=<an API key of slskd>
```

- Make the key in `slskd.yml`, under `web: authentication: api_keys:`, with a name of your choice, a `key` of at least 16 characters and `role: readwrite`, then restart slskd.
- slskd's folder for finished downloads has to be inside `MUSIC_FOLDER`, or the songs arrive where she doesn't look. This service never writes to the library itself.
- She takes FLAC or at least 256 kbit/s if there is any, and leaves live versions, covers and remixes alone unless you ask for one. If someone doesn't send, she tries up to three others.
- What is in the library already isn't downloaded again. She never downloads everything by an artist.
- A restart of this service forgets what it was waiting for. slskd still finishes it, and the next look through the library finds it.
