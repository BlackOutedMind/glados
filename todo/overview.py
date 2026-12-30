"""How the servers are doing, in a few sentences: Grafana's alerts, and numbers from the Prometheus behind it.

Asks Prometheus through Grafana, so one viewer's token is enough and Prometheus needs no open port. Uses the
metrics of node_exporter, blackbox_exporter and prometheus-pve-exporter, and leaves out what isn't measured.
"""

import json
import math
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor

DISK, MEMORY, HEAT = 85, 90, 80     # percent, percent and °C from which they are a problem
ANY_FS = 'fstype!~"tmpfs|ramfs|devtmpfs|overlay|squashfs|nfs.*|cifs|fuse.*|zfs|vfat"'
QUERIES = {
    "services": "probe_success",
    # Down now and all day, and already watched a day ago.
    "old": "max_over_time(probe_success[1d]) == 0 and probe_success offset 1d == 0",
    "targets": "up",
    # Every machine of a cluster reports all of it, so keep one of each. A guest counts as down only if it starts by itself.
    "guests": 'max by (id) (pve_up{id=~"node/.*"}) == 0 or (max by (id) (pve_up) == 0 and on (id) max by (id) (pve_onboot_status) == 1)',
    "names": "max by (id, name) (pve_guest_info)",
    "guest_disks": '100 * max by (id) (pve_disk_usage_bytes{id!~"node/.*"} / (pve_disk_size_bytes > 0))',
    "disks": f"100 * (1 - node_filesystem_avail_bytes{{{ANY_FS}}} / node_filesystem_size_bytes)",
    "storages": 'max by (id, plugintype) (pve_storage_info)',
    "memory": "100 * (1 - node_memory_MemAvailable_bytes / node_memory_MemTotal_bytes)",
    "heat": f"max by (instance, server) (node_hwmon_temp_celsius) >= {HEAT}",
    "pools": 'node_zfs_zpool_state{state!="online"} == 1',
}


def several(things, most=6):
    things = list(dict.fromkeys(things))
    more = len(things) - most
    things = things[:most] + ([f"{more} more"] if more > 0 else [])
    return " and ".join(filter(None, [", ".join(things[:-1]), things[-1]])) if things else ""


def machine(labels):
    return labels.get("server") or labels.get("nodename") or labels.get("instance", "?").rpartition(":")[0] or labels["instance"]


def service(labels):
    return labels.get("service") or labels.get("instance", "?")


def address(labels):
    """The machine behind a target: 10.0.0.5 for 10.0.0.5:9100 and for http://10.0.0.5:8080/health."""
    instance = labels.get("instance", "?")
    return urllib.parse.urlsplit(instance if "://" in instance else f"//{instance}").hostname or instance


def machines(targets, probes, expected=lambda service: True):
    """(down, may be down, {job: machines}): which machines are gone, and which only lack one exporter's answer.

    One silent exporter says little about its machine, so a machine is down only if nothing on it answers.
    A service that isn't expected to run says nothing when it doesn't.
    """
    probed = {(labels.get("job"), labels.get("instance")) for labels, _ in probes}
    names, answers, silent, works = {}, {}, {}, set()
    for labels, _ in [*targets, *probes]:
        host = address(labels)
        names[host] = labels.get("server") or names.get(host, host)
    for labels, value in probes:
        if value > 0 or expected(service(labels)):
            answers.setdefault(address(labels), []).append(value > 0)
    for labels, value in targets:
        host, job = address(labels), labels.get("job", "?")
        if (job, labels.get("instance")) in probed:   # up only says that the prober works
            continue
        answers.setdefault(host, []).append(value > 0)
        if value > 0:
            works.add(job)
        else:
            silent.setdefault(host, []).append(job)
    down, perhaps, exporters = [], [], {}
    everywhere = [job for jobs in silent.values() for job in jobs]
    for host, jobs in silent.items():
        if not any(answers[host]) and len(answers[host]) > 1:
            down.append(names[host])
        elif not any(answers[host]) and jobs[0] in works and everywhere.count(jobs[0]) == 1:
            perhaps.append(names[host])
        else:   # the machine answers elsewhere, or this exporter is silent on several at once
            for job in jobs:
                exporters.setdefault(job, []).append(names[host])
    return down, perhaps, exporters


class Servers:
    """Every failure is an OSError."""

    def __init__(self, url, token, ignore=()):
        self.url, self.token = url.rstrip("/"), token
        self.ignore = {name.strip().casefold() for name in ignore if name.strip()}

    def get(self, path, **parameters):
        request = urllib.request.Request(self.url + path + ("?" + urllib.parse.urlencode(parameters) if parameters else ""),
                                         headers={"Authorization": f"Bearer {self.token}"})
        try:
            with urllib.request.urlopen(request, timeout=15) as response:
                return json.load(response)
        except ValueError as e:
            raise OSError(f"{path}: not JSON: {e}") from e

    def prometheus(self):
        """The path of Prometheus behind Grafana: the default data source if it is one, else the first."""
        found = [s for s in self.get("/api/frontend/settings")["datasources"].values() if s.get("type") == "prometheus"]
        if not found:
            raise OSError("Grafana has no Prometheus data source that this token may use")
        return "/api/datasources/proxy/uid/" + next((s for s in found if s.get("isDefault")), found[0])["uid"]

    def ask(self, prometheus, query):
        """[(labels, value)]"""
        answer = self.get(prometheus + "/api/v1/query", query=query)
        found = [(r["metric"], float(r["value"][1])) for r in answer["data"]["result"]]
        return [(labels, value) for labels, value in found if math.isfinite(value)]

    def day(self, prometheus, query, end, step=300):
        """[(labels, [(unix time, value)])] over the 24 hours before `end`."""
        answer = self.get(prometheus + "/api/v1/query_range", query=query, start=end - 86400, end=end, step=step)
        found = [(r["metric"], [(float(t), float(v)) for t, v in r["values"]]) for r in answer["data"]["result"]]
        return [(labels, [(t, v) for t, v in values if math.isfinite(v)]) for labels, values in found]

    def alerts(self):
        """[(name, severity)] of what is firing."""
        found = self.get("/api/prometheus/grafana/api/v1/alerts")["data"]["alerts"] or []
        return [(a["labels"].get("rulename") or a["labels"].get("alertname", "?"), a["labels"].get("severity", ""))
                for a in found if a["state"].lower().startswith(("alerting", "firing"))]

    def wanted(self, name):
        return name.casefold() not in self.ignore

    @staticmethod
    def attempt(work, *arguments):
        """None if it fails."""
        try:
            return work(*arguments)
        except (OSError, KeyError, TypeError) as e:
            print(f"Overview: {e!r}", flush=True)
            return None

    def gather(self):
        """(alerts, {query name: answer}), None for what is unknown."""
        attempt = self.attempt
        with ThreadPoolExecutor(8) as pool:
            alerts = pool.submit(attempt, self.alerts)
            prometheus = attempt(self.prometheus)
            asked = {name: pool.submit(attempt, self.ask, prometheus, query) for name, query in QUERIES.items()} if prometheus else {}
            alerts, found = alerts.result(), {name: answer.result() for name, answer in asked.items()}
        if alerts is None and not any(v is not None for v in found.values()):
            raise OSError("neither Grafana's alerts nor Prometheus answered")
        return alerts, found

    def overview(self):
        alerts, found = self.gather()
        return " ".join([*self.about_alerts(alerts), *self.about_health(found)])

    @staticmethod
    def about_alerts(alerts):
        if alerts is None:
            return ["Whether an alert is firing is unknown."]
        if not alerts:
            return ["No alert is firing."]
        critical = [name for name, severity in alerts if severity.lower() == "critical"]
        other = [name for name, severity in alerts if severity.lower() != "critical"]
        return ([f"Critical alerts: {several(critical)}."] if critical else []) + ([f"Other alerts: {several(other)}."] if other else [])

    @staticmethod
    def names(found):
        return {labels["id"]: labels.get("name") or labels["id"] for labels, _ in found.get("names") or []}

    def about_services(self, found, got):
        """What is down: services, machines, guests and pools. `got` gives an answer and notes what is unknown."""
        said, names = [], self.names(found)
        got("names", "the virtual machines")
        probes = got("services", "the services")
        services = {service(labels): value for labels, value in probes if self.wanted(service(labels))}
        old = {service(labels) for labels, _ in found.get("old") or []}
        down = [name for name, value in services.items() if value == 0 and name not in old]
        gone, perhaps, exporters = machines(got("targets", "the machines"), probes, self.wanted)
        down += [name for name in gone if self.wanted(name)]
        guests = [names.get(labels["id"]) or labels["id"].partition("/")[2] for labels, _ in got("guests", "the virtual machines")]
        down += [name for name in guests if self.wanted(name)]
        if down:
            said.append(f"Down: {several(down)}.")
        if long := [name for name, value in services.items() if value == 0 and name in old]:
            said.append(f"Down for more than a day: {several(long)}.")
        if perhaps := [name for name in perhaps if self.wanted(name)]:
            said.append(f"Not answering, so perhaps down: {several(perhaps)}.")
        for job, hosts in exporters.items():
            if hosts := [name for name in hosts if self.wanted(name)]:
                said.append(f'The "{job}" statistics of {several(hosts)} are missing. That does not mean they are down.')
        if services and not any(value == 0 and name not in old for name, value in services.items()):
            up = sum(1 for value in services.values() if value)
            said.append(f"The other {up} services answer." if long else f"All {up} services answer.")
        if pools := got("pools", "the ZFS pools"):
            said.append("ZFS pools in trouble: " + several(f"{p.get('zpool')} is {p.get('state')}" for p, _ in pools) + ".")
        return said

    def about_health(self, found):
        unknown = []

        def got(name, what):
            if found.get(name) is None and what not in unknown:
                unknown.append(what)
            return found.get(name) or []

        said = self.about_services(found, got)
        names = self.names(found)
        disks = self.disks(got("disks", "the disks"), got("guest_disks", "the disks"), found.get("storages") or [], names)
        if full := [f"{name} {value:.0f}%" for name, value in disks if value >= DISK]:
            said.append(f"Almost full: {several(full)}.")
        elif disks:
            said.append(f"No disk is almost full. The fullest: {several(f'{name} {value:.0f}%' for name, value in disks[:3])}.")
        memory = [(machine(labels), value) for labels, value in got("memory", "the memory")]
        if short := [f"{name} {value:.0f}%" for name, value in memory if value >= MEMORY]:
            said.append(f"Memory is short: {several(short)} used.")
        elif memory:
            said.append(f"Memory in use: {several(f'{name} {value:.0f}%' for name, value in memory)}.")
        if hot := [f"{machine(labels)} {value:.0f} °C" for labels, value in got("heat", "the temperatures")]:
            said.append(f"Hot: {several(hot)}.")
        if not (found.get("services") or disks or memory or unknown):
            said.append("Prometheus has no measurements of services, disks or memory, so their state is unknown.")
        if unknown:
            said.append(f"Unknown right now: {several(unknown)}.")
        return said

    def disks(self, filesystems, guest_disks, storages, names):
        """[(name, percent used)], the fullest first."""
        found = {}
        for labels, value in filesystems:
            mount = labels.get("mountpoint", "/")
            name = "system disk" if mount == "/" else mount.rstrip("/").rpartition("/")[2]
            found[f"{name} on {machine(labels)}"] = value
        # A folder or a network share is on one of the disks above.
        shares = {labels["id"] for labels, _ in storages if labels.get("plugintype") in ("dir", "nfs", "cifs", "pbs")} if filesystems else ()
        for labels, value in guest_disks:
            kind, _, rest = labels["id"].partition("/")
            if labels["id"] in shares:
                continue
            if kind == "storage":
                node, _, storage = rest.partition("/")
                found[f"{storage} on {node}"] = value
            else:
                found[f"the disk of {names.get(labels['id'], rest)}"] = value
        return sorted(((n, v) for n, v in found.items() if self.wanted(n)), key=lambda d: -d[1])
