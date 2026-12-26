#!/usr/bin/env python3
"""Connect Grafana to GLaDOS: critical alerts to her, and a read-only token for "how are my servers?".

  apply.py            connect the two, or bring the connection up to date
  apply.py --rules    also add the critical alerts of alerts.toml
  apply.py --print    show those alerts, contact nothing

Needs GRAFANA_URL and ALERT_TOKEN (from bot/.env), and asks for an administrator's login, which isn't stored.
Optional: IGNORE_SERVICES, names of services that may be down, separated by commas. ALERTS_URL, if the bot is elsewhere.

Everything it makes is in the folder "GLaDOS" or named after her. Other rules, contact points and
notification policies stay as they are. Python 3.11+, standard library only.
"""

import argparse
import base64
import getpass
import json
import os
import re
import sys
import tomllib
import urllib.error
import urllib.request
from pathlib import Path

FOLDER, NAME = "glados", "GLaDOS"
READER = "glados-overview"
MATCH = [["severity", "=", "critical"]]
EVERY = 60   # seconds between checks


def build_rule(rule, datasource, ignore=()):
    """A rule as Grafana's provisioning API wants it: A asks Prometheus, C compares with the limit."""
    side, limit = ("gt", rule["above"]) if "above" in rule else ("lt", rule["below"])
    # Escaped twice: once for the regular expression, once for the string it is in.
    names = "|".join(re.sub(r"([\\.+*?()|\[\]{}^$])", r"\\\\\1", n).replace('"', '\\"') for n in ignore)
    step = {"relativeTimeRange": {"from": 600, "to": 0}}
    return {
        "uid": f"glados-{rule['id']}", "title": rule["title"], "folderUID": FOLDER, "ruleGroup": NAME, "orgID": 1,
        "condition": "C", "for": rule["for"],
        "noDataState": "Alerting" if rule.get("unanswered") else "OK",
        "execErrState": "Alerting" if rule.get("unanswered") else "OK",
        "labels": {"severity": "critical"}, "annotations": {"summary": rule["summary"]},
        "data": [
            {**step, "refId": "A", "datasourceUid": datasource,
             "model": {"refId": "A", "expr": rule["expr"].replace("{ignore}", names), "instant": True, "range": False}},
            {**step, "refId": "C", "datasourceUid": "__expr__",
             "model": {"refId": "C", "type": "threshold", "expression": "A",
                       "conditions": [{"evaluator": {"type": side, "params": [limit]}}]}},
        ],
    }


def with_route(tree):
    """The notification policies with hers first. "continue" lets the alerts go on to whoever got them before."""
    others = [r for r in tree.get("routes") or [] if r.get("receiver") != NAME]
    return {**tree, "routes": [{"receiver": NAME, "object_matchers": MATCH, "continue": True,
                                "group_by": ["grafana_folder"],   # one message when much fails at once
                                "group_wait": "30s", "group_interval": "5m", "repeat_interval": "4h"}, *others]}


class Grafana:
    def __init__(self, url, user, password):
        self.url = url.rstrip("/")
        self.login = "Basic " + base64.b64encode(f"{user}:{password}".encode()).decode()

    def call(self, method, path, body=None, missing=None):
        """missing: what to return when there is no such thing."""
        request = urllib.request.Request(
            self.url + path, None if body is None else json.dumps(body).encode(), method=method,
            headers={"Authorization": self.login, "Content-Type": "application/json",
                     "X-Disable-Provenance": "true"})   # so it can still be edited on Grafana's pages
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                return json.loads(response.read() or b"null")
        except urllib.error.HTTPError as e:
            if e.code == 404 and missing is not None:
                return missing
            if e.code == 401:
                sys.exit("Grafana refused that login.")
            sys.exit(f"{method} {path} failed: {e.code} {e.read().decode(errors='replace')[:500]}")
        except urllib.error.URLError as e:
            sys.exit(f"Cannot reach {self.url}: {e.reason}")


def apply_rules(grafana, rules, ignore):
    """Returns the name of the Prometheus they ask."""
    sources = [s for s in grafana.call("GET", "/api/datasources") if s["type"] == "prometheus"]
    if not sources:
        sys.exit("Grafana has no Prometheus data source.")
    source = next((s for s in sources if s.get("isDefault")), sources[0])

    if not grafana.call("GET", f"/api/folders/{FOLDER}", missing={}):
        grafana.call("POST", "/api/folders", {"uid": FOLDER, "title": NAME})
    built = [build_rule(r, source["uid"], ignore) for r in rules]
    grafana.call("PUT", f"/api/v1/provisioning/folder/{FOLDER}/rule-groups/{NAME}",
                 {"title": NAME, "folderUid": FOLDER, "interval": EVERY, "rules": built})
    return source["name"]


def connect(grafana, alerts_url, token):
    """Every critical alert goes to her, whoever made it."""
    point = {"uid": "glados", "name": NAME, "type": "webhook", "disableResolveMessage": False,
             "settings": {"url": alerts_url, "httpMethod": "POST", "authorization_scheme": "Bearer",
                          "authorization_credentials": token}}
    ours = [p for p in grafana.call("GET", "/api/v1/provisioning/contact-points") if p["name"] == NAME]
    if ours:
        grafana.call("PUT", f"/api/v1/provisioning/contact-points/{ours[0]['uid']}", {**point, "uid": ours[0]["uid"]})
    else:
        grafana.call("POST", "/api/v1/provisioning/contact-points", point)
    # The endpoint replaces all policies, so send back the others too.
    grafana.call("PUT", "/api/v1/provisioning/policies", with_route(grafana.call("GET", "/api/v1/provisioning/policies")))


def other_rules(grafana):
    """[(title, severity)] of the rules that aren't from here."""
    return [(r["title"], (r.get("labels") or {}).get("severity") or "none")
            for r in grafana.call("GET", "/api/v1/provisioning/alert-rules") if r["folderUID"] != FOLDER]


def reader_token(grafana):
    """A new token that can only look, or None if there is one already. Grafana shows a token only once."""
    found = grafana.call("GET", f"/api/serviceaccounts/search?query={READER}")["serviceAccounts"]
    account = next((a for a in found if a["name"] == READER), None)
    account = account or grafana.call("POST", "/api/serviceaccounts", {"name": READER, "role": "Viewer"})
    if grafana.call("GET", f"/api/serviceaccounts/{account['id']}/tokens"):
        return None
    return grafana.call("POST", f"/api/serviceaccounts/{account['id']}/tokens", {"name": "todo"})["key"]


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--print", action="store_true", dest="show", help="show the rules and exit")
    parser.add_argument("--rules", action="store_true", help="also add the alerts of alerts.toml")
    args = parser.parse_args()
    with open(Path(__file__).with_name("alerts.toml"), "rb") as f:
        rules = tomllib.load(f)["rule"]
    ignore = [n.strip() for n in os.environ.get("IGNORE_SERVICES", "").split(",") if n.strip()]
    if args.show:
        print(json.dumps([build_rule(r, "prometheus", ignore) for r in rules], indent=2, ensure_ascii=False))
        return
    url, token = os.environ.get("GRAFANA_URL"), os.environ.get("ALERT_TOKEN")
    if not url or not token:
        sys.exit("Set GRAFANA_URL and ALERT_TOKEN.")
    user = os.environ.get("GRAFANA_USER") or input("Grafana administrator [admin]: ").strip() or "admin"
    grafana = Grafana(url, user, os.environ.get("GRAFANA_PASSWORD") or getpass.getpass("Password: "))

    if others := other_rules(grafana):
        print("Grafana already has these alert rules. They stay, and the critical ones will go to her:")
        print("\n".join(f"  {title} (severity: {severity})" for title, severity in others))
    print("These will be added or updated:\n" + "\n".join(f"  {r['title']}" for r in rules)
          if args.rules else "No alert rules will be added.")
    if input("Go on? [y/N] ").strip().lower() not in ("y", "yes"):
        sys.exit("Nothing was changed.")

    connect(grafana, os.environ.get("ALERTS_URL") or "http://192.168.1.110:8772/alerts", token)
    print("Critical alerts go to her now.")
    if args.rules:
        source = apply_rules(grafana, rules, ignore)
        print(f'{len(rules)} critical alerts are in the folder "{NAME}", measured by {source}.')
    key = reader_token(grafana)
    if key:
        print(f"For the server overview, add this line to todo/.env and recreate that container:\nGRAFANA_TOKEN={key}")
    else:
        print(f'The token for the server overview exists already. To make a new one, delete it under Service accounts > {READER} first.')


if __name__ == "__main__":
    main()
