"""The morning digest: today's calendar and weather, and how the servers got through the last 24 hours.

server.py builds it here once a day and hands it to the Discord bot, which adds her line and sends it. Every part stands
alone: what can't be read is called unknown, never fine. Containers and system updates come from hosts/report/report.py on each machine,
the rest from Grafana's Prometheus, Jellyfin or Jellyseerr. Standard library only.
"""

import datetime
import json
import logging
import os
import statistics
import threading
import time
import urllib.request
from pathlib import Path

import gcal
import when
from overview import DISK, QUERIES, machine, several

log = logging.getLogger("glados-digest")

LATE = datetime.timedelta(hours=4)     # after that, the morning is over and the digest is dropped
AGAIN_SECONDS = 120
SILENT = 3600                          # seconds without a report after which a machine's is too old
STOPPED_DAYS = 7                       # a container that was stopped for longer is only counted
CRASHES, SHORT = 5, 900                # restarted this often, and up for less than these seconds: it is still crashing
CPU, CPU_JUMP = 80, 30                 # a spike is this full, and this many points above the usual
MEMORY, MEMORY_JUMP = 90, 10
MOST_MEDIA = 12
MOST_HOSTS = 30

STORAGE = 'max by (id) (pve_disk_{}_bytes{{id=~"storage/.*"}}{})'
CPU_OF = {"server": '100 * (1 - avg by (instance, server) (rate(node_cpu_seconds_total{mode="idle"}[5m])))',
          "guest": '100 * max by (id) (avg_over_time(pve_cpu_usage_ratio{id!~"node/.*"}[5m]))'}
MEMORY_OF = {"server": "100 * (1 - node_memory_MemAvailable_bytes / node_memory_MemTotal_bytes)",
             # Not of virtual machines (qemu): Proxmox counts their file cache too, so they always look full.
             "guest": '100 * max by (id) (pve_memory_usage_bytes{id=~"lxc/.*"} / (pve_memory_size_bytes{id=~"lxc/.*"} > 0))'}
HEALTH = ("passed", "self_test_passed", "temperature_celsius", "wear_ratio", "replaced_sectors", "pending_sectors", "uncorrected_errors")
COUNTED = {"replaced_sectors": "replaced sectors", "pending_sectors": "unreadable sectors", "uncorrected_errors": "uncorrected errors"}


def size(amount):
    """8.99 TB, 378 GB"""
    return f"{amount / 1e12:.2f} TB" if amount >= 1e12 else f"{amount / 1e9:.0f} GB" if amount >= 1e9 else f"{amount / 1e6:.0f} MB"


def count(number, one, more=None):
    return f"{number} {one if number == 1 else more or one + 's'}"


def ago(seconds):
    return count(round(seconds / 86400), "day") if seconds >= 86400 * 1.5 else count(max(round(seconds / 3600), 1), "hour")


class Reports:
    """What each machine last said about itself."""

    def __init__(self, path, now=time.time):
        self.path, self.now, self.lock = Path(path), now, threading.Lock()
        try:
            self.hosts = json.loads(self.path.read_text(encoding="utf-8"))
        except (FileNotFoundError, ValueError):
            self.hosts = {}

    def take(self, body):
        """Raises ValueError if it isn't a report."""
        host, containers, updates = str(body.get("host") or "").strip()[:60], body.get("containers"), body.get("updates")
        if not host or not isinstance(containers, (list, type(None))) or not isinstance(updates, (dict, type(None))):
            raise ValueError("not a report")
        try:
            if containers is not None:
                containers = [{"name": str(c["name"])[:80], "id": str(c["id"]), "state": str(c["state"])[:20], "health": str(c.get("health") or "")[:20],
                               "exit": int(c.get("exit") or 0), "oom": bool(c.get("oom")), "restarts": int(c.get("restarts") or 0),
                               "wanted": bool(c.get("wanted")), **{k: int(c.get(k) or 0) for k in ("started", "finished", "created")}} for c in containers]
            if updates is not None:
                updates = {"count": None if updates.get("count") is None else int(updates["count"]), "security": int(updates.get("security") or 0),
                           "names": [str(n)[:60] for n in updates.get("names") or []][:20], "checked": int(updates.get("checked") or 0),
                           "failed": [str(n)[:80] for n in updates.get("failed") or []][:5]}
        except (KeyError, TypeError, AttributeError) as e:
            raise ValueError("not a report") from e
        with self.lock:
            if host not in self.hosts and len(self.hosts) >= MOST_HOSTS:
                raise ValueError("too many machines")
            self.hosts[host] = {"at": self.now(), "containers": containers, "updates": updates, "reboot": bool(body.get("reboot"))}
            temporary = self.path.with_suffix(".tmp")
            temporary.write_text(json.dumps(self.hosts), encoding="utf-8")
            os.replace(temporary, self.path)

    def all(self):
        with self.lock:
            return sorted(self.hosts.items())


class Digest:
    def __init__(self, todos, reports, now, disks=(), jellyfin=None, jellyseerr=None):
        """now() is the time where the user is. disks: names of the storages to show, else the three biggest."""
        self.todos, self.reports, self.now, self.jellyfin, self.jellyseerr = todos, reports, now, jellyfin, jellyseerr
        self.disks = [d.strip() for d in disks if d.strip()]

    @property
    def servers(self):
        return self.todos.servers

    def build(self, restarts=None):
        """{"date", "sections": [{icon, title, lines}], "facts": for her line}. restarts: how often each container had restarted a day ago."""
        now = self.now()
        self.trouble = []    # what needs the user, one each
        prometheus = self.servers and self.servers.attempt(self.servers.prometheus)
        sections = [
            self.section("📅", "Today", self.agenda, "The calendar is unknown: Google does not answer.", now),
            self.section("🌤️", "Weather", self.weather, "The weather is unknown: Home Assistant does not answer."),
            self.section("🖥️", "Servers", self.services, "Unknown: Grafana does not answer."),
            self.section("💾", "Main disks", self.space, "Unknown: Prometheus does not answer.", prometheus),
            self.section("🩺", "Disk health", self.health, "Unknown: Prometheus does not answer.", prometheus),
            self.section("📈", "Spikes in the last 24 hours", self.spikes, "Unknown: Prometheus does not answer.", prometheus, now),
            self.section("📦", "Containers", self.containers, "Unknown.", restarts or {}),
            self.section("⬇️", "New media in the last 24 hours", self.media, "Unknown: the media server does not answer.", now),
            self.section("🔧", "System updates", self.updates, "Unknown."),
        ]
        # Only counts and the weather: names of events or containers could set off orchestrator/care.py, and are shown below her line anyway.
        weather = sections[1]["lines"]
        facts = [f"Events today: {'unknown' if self.events is None else self.events}.", "Weather: " + " ".join(weather),
                 f"Things on the servers that need attention: {len(self.trouble)}."]
        return {"date": now.date().isoformat(), "sections": sections, "facts": "\n".join(facts)}

    def section(self, icon, title, work, unknown, *arguments):
        try:
            lines = work(*arguments)
        except Exception as e:     # one broken part must not cost the whole morning
            log.warning("Digest, %s: %r", title, e)
            lines = [unknown]
            if title == "Today":
                self.events = None
        return {"icon": icon, "title": title, "lines": lines}

    def warn(self, line):
        self.trouble.append(line)
        return "⚠️ " + line

    def agenda(self, now):
        self.events = None
        if not self.todos.calendar:
            return ["Google Calendar isn't connected."]
        try:
            events = self.todos.calendar.today()
        except gcal.SignInNeeded:
            return [self.warn("The login for Google Calendar has expired. Run todo/google_login.py again.")]
        self.events = len(events)
        def time_of(event):
            if event["start"].date() < now.date() and not event["all_day"]:
                return f"until {when.say(event['end'], now).removeprefix('today at ')}"
            return self.todos.calendar.time_of(event)

        return [f"{time_of(e)}: {e['text']}" + (f", at {e['place']}" if e["place"] else "")
                + ("" if e["calendar"]["primary"] else f" ({e['calendar']['name']})") for e in events] or ["Nothing in the calendar."]

    def weather(self):
        # The first line is now, the second today. The others are later days, and how she should answer when asked.
        lines = self.todos.weather().strip().splitlines()
        today = [line.removeprefix("Rest of today, ").partition(": ")[2] for line in lines[1:] if line.startswith("Rest of today")]
        first = lines[0].partition("Now: ")
        return [f"Now: {first[2]}" if first[1] else lines[0], *(f"Today: {t}" for t in today)]

    def need_servers(self, prometheus=True):
        if not self.servers or not prometheus:
            raise OSError("Grafana isn't set up or doesn't answer")

    def services(self):
        self.need_servers()
        alerts, found = self.servers.gather()
        unknown = []

        def got(name, what):
            if found.get(name) is None and what not in unknown:
                unknown.append(what)
            return found.get(name) or []

        bad = ("Critical", "Other alerts", "Down", "Not answering", "ZFS")
        said = [*self.servers.about_alerts(alerts), *self.servers.about_services(found, got)]
        # The machines report their containers themselves.
        lines = [self.warn(s) if s.startswith(bad) else s for s in said if not s.startswith('The "docker" statistics')]
        memory = [f"{machine(labels)} {value:.0f}%" for labels, value in got("memory", "the memory")]
        if memory:
            lines.append(f"Memory in use now: {several(memory)}.")
        return lines + ([f"Unknown right now: {several(unknown)}."] if unknown else [])

    def ask(self, prometheus, query):
        return self.servers.ask(prometheus, query)

    def space(self, prometheus):
        self.need_servers(prometheus)

        def storages(what, before=""):
            return {labels["id"]: value for labels, value in self.ask(prometheus, STORAGE.format(what, before))}

        total, used, yesterday = storages("size"), storages("usage"), storages("usage", " offset 1d")
        kinds = {labels["id"]: labels.get("plugintype") for labels, _ in self.ask(prometheus, "max by (id, plugintype) (pve_storage_info)")}
        found = {}
        for one, amount in sorted(total.items()):     # a share is there once for every node
            if amount and one in used:
                found.setdefault(one.rpartition("/")[2], (one, amount))
        if self.disks:
            shown = [name for name in self.disks if name in found]
        else:   # folders are on a system disk, and backups on a disk of their own
            shown = sorted((n for n, (one, _) in found.items() if kinds.get(one) not in ("dir", "pbs")), key=lambda n: -found[n][1])[:3]
        lines = []
        for name in shown:
            one, amount = found[name]
            percent = 100 * used[one] / amount
            line = f"{name}: {percent:.0f}% full, {size(used[one])} of {size(amount)}, {size(amount - used[one])} free"
            if one in yesterday:
                change = used[one] - yesterday[one]
                line += f", {size(abs(change))} {'more' if change > 0 else 'less'} than yesterday" if abs(change) >= 5e8 else ", no change since yesterday"
            lines.append(self.warn(line) if percent >= DISK else line)
        lines += [self.warn(f"{name}: Prometheus has no such storage.") for name in self.disks if name not in found]
        # A container's disk can fill up while the pool below has room.
        names = self.servers.names({"names": self.ask(prometheus, "max by (id, name) (pve_guest_info)")})
        for labels, value in self.ask(prometheus, f'100 * (1 - node_filesystem_avail_bytes{{fstype="zfs"}} / (node_filesystem_size_bytes{{fstype="zfs"}} > 0)) >= {DISK}'):
            mount = labels.get("mountpoint", "?").rpartition("/")[2]
            number = mount.split("-")[1] if mount.startswith("subvol-") else ""
            owner = next((n for i, n in names.items() if number and i.endswith("/" + number)), "")
            lines.append(self.warn(f"Almost full: {mount}{f' of {owner}' if owner else ''}, {value:.0f}%"))
        for name, value in self.servers.disks(self.ask(prometheus, QUERIES["disks"]), [], [], {}):
            if value >= DISK:
                lines.append(self.warn(f"Almost full: {name}, {value:.0f}%"))
        return lines or ["Prometheus measures no storage."]

    def health(self, prometheus):
        self.need_servers(prometheus)
        disks, before, info = {}, {}, {}
        for labels, value in self.ask(prometheus, f'{{__name__=~"disk_health_({"|".join(HEALTH)})"}}'):
            disks.setdefault(labels.get("serial"), {"server": machine(labels)})[labels["__name__"].removeprefix("disk_health_")] = value
        if not disks:
            return ["Prometheus has no measurements of disk health."]
        for labels, value in self.ask(prometheus, f'{{__name__=~"disk_health_({"|".join(COUNTED)})"}} offset 1d'):
            before[labels.get("serial"), labels["__name__"].removeprefix("disk_health_")] = value
        for labels, _ in self.ask(prometheus, "disk_health_info"):
            info[labels.get("serial")] = f"{labels.get('model') or 'disk'} ({labels.get('disk') or '?'} on {machine(labels)})"
        # The user's own rule, if there is one: 0 is fine.
        judged = {labels.get("serial"): value for labels, value in self.ask(prometheus, "homelab:disk_state")}
        lines, fine = [], 0
        for serial, disk in sorted(disks.items(), key=lambda d: str(d[0])):
            wrong = [text for key, text in (("passed", "SMART says it is failing"), ("self_test_passed", "fails its self-test")) if disk.get(key) == 0]
            grown = []
            for key, text in COUNTED.items():
                if (more := disk.get(key, 0) - before.get((serial, key), disk.get(key, 0))) > 0:
                    grown.append(f"{more:.0f} new {text} since yesterday")
            if disk.get("pending_sectors"):
                wrong.append(f"{disk['pending_sectors']:.0f} unreadable sectors")
            if wrong or grown or judged.get(serial):
                if disk.get("replaced_sectors"):
                    wrong.append(f"{disk['replaced_sectors']:.0f} replaced sectors in total")
                lines.append(self.warn(f"{info.get(serial) or serial}: {', '.join([*wrong, *grown]) or 'rated as failing'}"))
            else:
                fine += 1
        heat = [d["temperature_celsius"] for d in disks.values() if d.get("temperature_celsius")]
        lines.append((f"{'The other ' if lines else 'All '}{fine} pass SMART" if fine else "No disk is free of problems")
                     + (f". Temperatures: {min(heat):.0f} to {max(heat):.0f} °C" if heat else "") + ".")
        age = [value for _, value in self.ask(prometheus, 'max(time() - node_textfile_mtime_seconds{file=~".*disk-health.*"})')]
        if age and age[0] > 2 * 86400:
            lines.append(self.warn(f"These values are old: the last check was {ago(age[0])} ago."))
        return lines

    def spikes(self, prometheus, now):
        self.need_servers(prometheus)
        names = self.servers.names({"names": self.ask(prometheus, "max by (id, name) (pve_guest_info)")})
        lines, highest = [], []
        for what, queries, limit, jump in (("CPU", CPU_OF, CPU, CPU_JUMP), ("memory", MEMORY_OF, MEMORY, MEMORY_JUMP)):
            top = None
            for kind, query in queries.items():
                for labels, values in self.servers.day(prometheus, query, now.timestamp()):
                    if not values:
                        continue
                    name = machine(labels) if kind == "server" else names.get(labels["id"], labels["id"])
                    if kind == "guest" and labels["id"] not in names:
                        continue     # a storage, or a template
                    usual = statistics.median(v for _, v in values)
                    moment, peak = max(values, key=lambda v: v[1])
                    at = datetime.datetime.fromtimestamp(moment, now.tzinfo)
                    if peak >= max(limit, usual + jump):
                        minutes = 5 * sum(1 for _, v in values if v >= max(limit, usual + jump))
                        lasted = f"{minutes} minutes" if minutes < 90 else f"{minutes / 60:.0f} hours"
                        lines.append(f"{name}: {what} at {peak:.0f}%, {when.say(at, now)}. High for {lasted} in all, usually {usual:.0f}%.")
                    if top is None or peak > top[0]:
                        top = peak, f"{what} {peak:.0f}% on {name}, {when.say(at, now)}"
            if top:
                highest.append(top[1])
        if not highest:
            return ["Prometheus has no measurements of CPU or memory."]
        return lines or [f"None. The highest: {'; '.join(highest)}."]

    def known(self, name):
        return not self.servers or self.servers.wanted(name)

    def fresh(self):
        """(reports that are recent, lines about those that aren't)"""
        now, recent, lines = self.reports.now(), [], []
        for host, report in self.reports.all():
            if now - report["at"] > SILENT:
                lines.append(self.warn(f"{host}: no report for {ago(now - report['at'])}, so its state is unknown."))
            else:
                recent.append((host, report))
        return recent, lines

    def containers(self, restarts):
        recent, lines = self.fresh()
        if not recent and not lines:
            return ["Unknown: no machine reports its containers yet. See hosts/report/ in the repository."]
        now = self.reports.now()
        for host, report in recent:
            if report["containers"] is None:
                continue
            groups, bad, new, earlier, stopped = {"healthy": [], "running": []}, [], [], [], 0
            for c in sorted(report["containers"], key=lambda c: c["name"].casefold()):
                if not self.known(c["name"]):
                    continue
                name, state = c["name"], c["state"]
                old = restarts.get(host, {}).get(c["id"], c["restarts"])
                again = c["restarts"] - old if c["restarts"] >= old else c["restarts"]
                since = c["finished"] or c["created"]
                known = c["id"] in restarts.get(host, {})
                # Between two crashes it runs for a moment.
                loops = state == "running" and now - c.get("started", 0) < SHORT and (again if known else c["restarts"]) >= CRASHES
                if state == "restarting" or loops:
                    bad.append(f"{name} keeps crashing and restarting" + (f", {again} times since yesterday" if again else ""))
                elif state == "running" and c["health"] == "unhealthy":
                    bad.append(f"{name} runs, but its health check fails")
                elif state == "running":
                    if again:
                        bad.append(f"{name} runs again, after {count(again, 'crash', 'crashes')} since yesterday")
                    else:
                        groups["healthy" if c["health"] == "healthy" else "running"].append(name)
                elif state == "created" and c["wanted"]:
                    bad.append(f"{name} was created but never started")
                elif now - since < STOPPED_DAYS * 86400:
                    # 137 and 143 only say that it was told to stop.
                    why = ", out of memory" if c["oom"] else f", exit code {c['exit']}" if c["exit"] not in (0, 137, 143) else ""
                    (new if now - since < 86400 else earlier).append(f"{name} ({ago(now - since)} ago{why})")
                else:
                    stopped += 1
            lines += [self.warn(f"{host}: {b}") for b in bad]
            if new:
                lines.append(self.warn(f"{host}, stopped since yesterday: {', '.join(new)}"))
            if earlier:
                lines.append(f"{host}, stopped earlier: {', '.join(earlier)}")
            fine = [f"{text}: {', '.join(groups[key])}" for key, text in (("healthy", "healthy"), ("running", "running, no health check")) if groups[key]]
            lines.append(f"{host}, {sum(map(len, groups.values()))} fine. " + "; ".join(fine)
                         + (f". {count(stopped, 'old one')} stopped for over a week" if stopped else "") + ".")
        return lines or ["No machine has containers."]

    def updates(self):
        recent, old = self.fresh_quietly()
        lines, none = [], []
        for host, report in recent:
            found, reboot = report["updates"], report["reboot"]
            if found is None and not reboot:
                continue
            said = []
            if found and found["count"]:
                names = several(found["names"], 5) if found["count"] <= 5 else ", ".join(found["names"][:5]) + f" and {found['count'] - 5} more"
                said.append(count(found["count"], "update") + (f", {found['security']} for security" if found["security"] else "") + f": {names}")
            elif found and found["count"] is None:
                said.append("updates unknown, the package lists can't be fetched")
            if found and found["checked"] and self.reports.now() - found["checked"] > 2 * 86400:
                said.append(f"checked {ago(self.reports.now() - found['checked'])} ago")
            if found and found.get("failed"):
                said.append(f"can't check the packages from {several(found['failed'])}")
            if reboot:
                said.append("needs a restart to finish earlier updates")
            if not said:
                none.append(host)
                continue
            line = f"{host}: {'. '.join(said)}."
            lines.append(self.warn(line) if reboot or found and found["security"] else line)
        if none:
            lines.append(f"Up to date: {several(none, 30)}.")
        if old:
            lines.append(f"Unknown: {several(old, 30)}.")
        return lines or ["Unknown: no machine reports its updates yet. See hosts/report/ in the repository."]

    def fresh_quietly(self):
        now = self.reports.now()
        everything = self.reports.all()
        return ([(h, r) for h, r in everything if now - r["at"] <= SILENT], [h for h, r in everything if now - r["at"] > SILENT])

    def media(self, now):
        since = now - datetime.timedelta(days=1)
        if self.jellyfin:
            found = self.from_jellyfin(since)
        elif self.jellyseerr:
            found = self.from_jellyseerr(since)
        else:
            return ["Unknown: neither JELLYFIN_KEY nor JELLYSEERR_KEY is set."]
        return found[:MOST_MEDIA] + ([f"And {len(found) - MOST_MEDIA} more."] if len(found) > MOST_MEDIA else []) or ["Nothing new."]

    def from_jellyfin(self, since):
        items = self.jellyfin.call("/Items", recursive="true", includeItemTypes="Movie,Episode,MusicAlbum", sortBy="DateCreated", sortOrder="Descending",
                                   limit=300, fields="DateCreated", isMissing="false", enableImages="false", enableUserData="false")["Items"]
        lines, shows = [], {}
        for item in items:
            if moment(item["DateCreated"]) < since:
                continue
            if item["Type"] == "Episode":
                shows.setdefault(item.get("SeriesName") or "Unknown show", []).append((item.get("ParentIndexNumber") or 0, item.get("IndexNumber") or 0))
            elif item["Type"] == "MusicAlbum":
                lines.append(f"Album: {item['Name']}" + (f" by {item['AlbumArtist']}" if item.get("AlbumArtist") else ""))
            else:
                lines.append(f"Movie: {item['Name']}" + (f" ({item['ProductionYear']})" if item.get("ProductionYear") else ""))
        for name, episodes in shows.items():
            episodes = sorted(set(episodes))
            which = ", ".join(f"S{s:02}E{e:02}" for s, e in episodes) if len(episodes) <= 4 else f"{len(episodes)} episodes"
            lines.append(f"Show: {name}, {which}")
        return lines

    def from_jellyseerr(self, since):
        """Without single episodes: it only notes when a movie, a show or a season arrived."""
        status, answer = self.jellyseerr.call("/media?take=50&filter=allavailable&sort=mediaAdded")
        if status != 200:
            raise OSError(f"Jellyseerr refused: {status}")
        lines = []
        for item in answer["results"]:
            if moment(item["mediaAddedAt"]) < since:
                continue
            movie = item["mediaType"] == "movie"
            status, details = self.jellyseerr.call(f"/{'movie' if movie else 'tv'}/{item['tmdbId']}")
            name = (details.get("title") or details.get("name")) if status == 200 else None
            year = (details.get("releaseDate") or details.get("firstAirDate") or "")[:4] if name else ""
            lines.append(f"{'Movie' if movie else 'Show'}: {name or 'title unknown'}" + (f" ({year})" if year else ""))
        return lines


def moment(text):
    """Jellyfin writes seven digits after the second, and sometimes no zone."""
    found = datetime.datetime.fromisoformat(text.split(".")[0].rstrip("Z"))
    return found if found.tzinfo else found.replace(tzinfo=datetime.timezone.utc)


class Morning:
    """Sends the digest once a day at `at` ("08:00"), and keeps trying for a few hours."""

    def __init__(self, path, digest, send, at="08:00"):
        self.path, self.digest, self.send = Path(path), digest, send
        self.at = datetime.time.fromisoformat(at.strip().zfill(5))
        try:
            self.data = json.loads(self.path.read_text(encoding="utf-8"))
        except (FileNotFoundError, ValueError):
            self.data = {}

    def due(self, now):
        start = datetime.datetime.combine(now.date(), self.at, now.tzinfo)
        return start <= now < start + LATE and self.data.get("sent") != now.date().isoformat()

    def tick(self):
        """Returns the seconds until there may be something to do."""
        if not self.due(self.digest.now()):
            return 30
        restarts = {host: {c["id"]: c["restarts"] for c in r["containers"] or []} for host, r in self.digest.reports.all()}
        body = self.digest.build(self.data.get("restarts"))
        if not self.send(body):
            log.warning("The digest wasn't delivered. Trying again.")
            return AGAIN_SECONDS
        self.data = {"sent": body["date"], "restarts": restarts}
        temporary = self.path.with_suffix(".tmp")
        temporary.write_text(json.dumps(self.data), encoding="utf-8")
        os.replace(temporary, self.path)
        return 30

    def run(self):
        while True:
            try:
                pause = self.tick()
            except Exception as e:
                log.warning("Digest: %r", e)
                pause = AGAIN_SECONDS
            time.sleep(pause)

    def start(self):
        threading.Thread(target=self.run, name="digest", daemon=True).start()


class Bot:
    """The Discord bot, which writes her line and sends all of it to the people in TODO_USERS."""

    def __init__(self, url, token):
        self.url, self.token = url.rstrip("/"), token

    def __call__(self, body):
        request = urllib.request.Request(f"{self.url}/digest", json.dumps(body).encode(),
                                         {"Authorization": f"Bearer {self.token}", "Content-Type": "application/json"})
        with urllib.request.urlopen(request, timeout=180) as response:     # her model may have to load first
            return bool(json.load(response)["sent"])


def as_text(body):
    return "\n\n".join("\n".join([f"{s['icon']} {s['title']}", *(f"- {line}" for line in s["lines"])]) for s in body["sections"])
