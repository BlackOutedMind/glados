# GLaDOS todo list

One markdown file, `/srv/glados/todo/TODO.md` on the Tesla P4, whichever machine runs the model. `server.py` is a small service next to it. Open WebUI calls the service when she wants to add, read, finish or remove a task, so the machine running the model never touches the file.

You can edit the file by hand at any time. Headings (`## Home`) are categories, a new category is made when you name one, and finished tasks move to `## Done`.

## Install

1. On the Tesla P4 VM, in this folder:

   ```bash
   sudo install -d -o "$(id -u)" -g "$(id -g)" /srv/glados/todo
   printf 'TODO_TOKEN=%s\nTODO_UID=%s\nTODO_GID=%s\n' "$(openssl rand -hex 24)" "$(id -u)" "$(id -g)" > .env
   docker compose up -d --build
   ```

   The first change creates the file from `TODO.md`. To use a list you already have, copy it there first.

2. Give her the tools, using the token from `.env`:

   ```bash
   TODO_TOKEN=<token> OPENWEBUI_URL=http://192.168.1.140:6700 OPENWEBUI_API_KEY=<key> python3 openwebui/apply.py
   ```

   Set `TODO_TOKEN` every time you run `apply.py`, and `MUSIC_TOKEN` if you use the music; a tool without its token is switched off again.

3. In a GLaDOS chat: "Add laundry to my todo list, under home."

If the Tesla P4 is off, the list is unavailable and she says so.

## Good to know

- Only Open WebUI admins can use the list until you give others access to the "GLaDOS todo list" connection in the admin settings.
- Open WebUI offers the tools only in its own chats, Call Mode included. The Discord bot and Home Assistant don't have the todo list.
- Gemma sometimes writes the call out as text (`add_todo{...}`) and claims it's done. The orchestrator turns that into a real call, so connect Open WebUI through it. Keep `temperature` low in `openwebui/chat.toml` too: at 1.0 she skipped half the calls.
- Settings in `.env`: `TODO_DIR`, `TODO_PORT` (8771), `TODO_UID` and `TODO_GID`. If you change the port, change `url` in `openwebui/chat.toml` too.
