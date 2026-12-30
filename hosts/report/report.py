#!/usr/bin/env python3
"""Tells GLaDOS how this machine's containers are and which system updates wait, for her morning digest.

  report.py install   ask for the address and the token, then report every 15 minutes through cron
  report.py           report once
  report.py --print   show what would be sent, send nothing
  report.py remove    stop reporting

Needs no root: only `docker ps` rights, and Debian's or Ubuntu's apt for the updates. It keeps its own copy of the
package lists in ~/.cache/glados-report, so the system's are not touched, and installs nothing.
"""

import datetime
import fcntl
import getpass
import json
import os
import re
import shlex
import shutil
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

CONFIG = Path.home() / ".config" / "glados-report.json"
CACHE = Path.home() / ".cache" / "glados-report"
REFRESH = 12 * 3600     # seconds the package lists are used before they are fetched again
MARK = "# glados-report"


def run(*command, timeout=60):
    return subprocess.run(command, capture_output=True, text=True, timeout=timeout, env={**os.environ, "LC_ALL": "C"})


def seconds(moment):
    """Docker's 2026-12-29T13:48:00.123456789Z as unix time, or None for its year 1."""
    found = re.match(r"(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)", moment or "")
    if not found or found[1].startswith("0001"):
        return None
    return int(datetime.datetime.fromisoformat(found[1] + "+00:00").timestamp())


def container(found):
    state, policy = found["State"], (found.get("HostConfig") or {}).get("RestartPolicy") or {}
    return {
        "name": found["Name"].lstrip("/"), "id": found["Id"][:12], "state": state["Status"],
        "health": (state.get("Health") or {}).get("Status") or "", "exit": state.get("ExitCode") or 0,
        "oom": bool(state.get("OOMKilled")), "restarts": found.get("RestartCount") or 0,
        "started": seconds(state.get("StartedAt")), "finished": seconds(state.get("FinishedAt")),
        "created": seconds(found.get("Created")), "wanted": (policy.get("Name") or "no") != "no",
    }


def containers():
    """Every container, stopped ones too. None if there is no Docker here or it doesn't answer."""
    if not shutil.which("docker"):
        return None
    listed = run("docker", "ps", "-aq")
    if listed.returncode:
        print(f"docker ps: {listed.stderr.strip()[:300]}", file=sys.stderr)
        return None
    if not listed.stdout.split():
        return []
    # One that is gone in between only makes the exit code 1.
    return [container(c) for c in json.loads(run("docker", "inspect", *listed.stdout.split()).stdout or "[]")]


def sources(said):
    """(whether any package source answered, the hosts of those that failed) from what apt-get update printed."""
    failed = re.findall(r"^Err:\d+ (\S+)", said, re.M)
    return bool(re.search(r"^(?:Get|Hit):\d+ ", said, re.M)), sorted({re.sub(r"^\w+:/*", "", url).split("/")[0] for url in failed})


def updates():
    """{count, security, names, checked, failed}, or None without apt."""
    if not shutil.which("apt-get"):
        return None
    lists, done = CACHE / "lists", CACHE / "refreshed"
    (lists / "partial").mkdir(parents=True, exist_ok=True)
    (CACHE / "archives" / "partial").mkdir(parents=True, exist_ok=True)
    own = ["-o", f"Dir::State::lists={lists}", "-o", f"Dir::Cache={CACHE}", "-o", "Debug::NoLocking=1", "-o", "APT::Update::Error-Mode=any"]
    if not done.exists() or time.time() - done.stat().st_mtime > REFRESH:
        try:
            fetched = run("apt-get", *own, "-q", "update", timeout=300)
            answered, failed = sources(fetched.stdout)
            if fetched.returncode:
                print(f"apt-get update: {fetched.stderr.strip()[:300]}", file=sys.stderr)
            if not fetched.returncode or answered and failed:   # one broken source must not hide the updates of the others
                done.write_text("\n".join(failed))
        except subprocess.TimeoutExpired:
            print("apt-get update took too long", file=sys.stderr)
    if not done.exists():
        return {"count": None, "security": 0, "names": [], "checked": None}
    planned = run("apt-get", *own, "-s", "dist-upgrade", timeout=120)
    found = [] if planned.returncode else re.findall(r"^Inst (\S+) (.*)$", planned.stdout, re.M)
    security = [name for name, about in found if re.search(r"security", about, re.I)]
    names = security + [name for name, _ in found if name not in security]
    return {"count": None if planned.returncode else len(found), "security": len(security), "names": names[:20],
            "checked": int(done.stat().st_mtime), "failed": done.read_text().split()}


def report():
    return {"host": socket.gethostname().split(".")[0], "containers": containers(), "updates": updates(),
            "reboot": Path("/var/run/reboot-required").exists(), "up": int(float(Path("/proc/uptime").read_text().split()[0]))}


def send(config, body):
    request = urllib.request.Request(f"{config['url'].rstrip('/')}/report", json.dumps(body).encode(),
                                     {"Authorization": f"Bearer {config['token']}", "Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=30) as answer:
        answer.read()


def crontab(line=None):
    """Put `line` in this user's crontab in place of ours, or take ours out. The other lines stay."""
    now = run("crontab", "-l")
    if now.returncode and "no crontab" not in now.stderr:
        sys.exit(f"crontab: {now.stderr.strip()}")
    kept = [one for one in now.stdout.splitlines() if MARK not in one] if not now.returncode else []
    text = "".join(one + "\n" for one in kept + ([line] if line else []))
    subprocess.run(["crontab", "-"], input=text, text=True, check=True)


def install():
    url = input("Address of todo/ [http://192.168.1.140:8771]: ").strip() or "http://192.168.1.140:8771"
    config = {"url": url, "token": getpass.getpass("REPORT_TOKEN from todo/.env: ").strip()}
    send(config, report())   # a wrong token or address ends it here
    CONFIG.parent.mkdir(parents=True, exist_ok=True)
    CONFIG.touch(mode=0o600)
    CONFIG.chmod(0o600)
    CONFIG.write_text(json.dumps(config))
    command = f"{shlex.quote(sys.executable)} {shlex.quote(str(Path(__file__).resolve()))}".replace("%", r"\%")
    crontab(f"*/15 * * * * {command} >/dev/null 2>&1 {MARK}")
    print("The first report was sent. The next ones go every 15 minutes.")


def main():
    asked = sys.argv[1:]
    if asked == ["install"]:
        return install()
    if asked == ["remove"]:
        crontab()
        CONFIG.unlink(missing_ok=True)
        return print("This machine doesn't report any more.")
    if asked not in ([], ["--print"]):
        sys.exit(__doc__)
    CACHE.mkdir(parents=True, exist_ok=True)
    with open(CACHE / "lock", "w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return   # the one before is still busy
        if asked:
            return print(json.dumps(report(), indent=1))
        if not CONFIG.exists():
            sys.exit("Run report.py install first.")
        send(json.loads(CONFIG.read_text()), report())


if __name__ == "__main__":
    main()
