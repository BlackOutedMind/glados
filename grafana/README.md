# Grafana

Connects Grafana to her, in both directions:

- **Critical alerts** go to the Discord bot, which writes to you and says them at home. See Grafana alerts in [`bot/`](../bot/README.md#grafana-alerts).
- **"How are my servers?"** needs a token that can only look. See Server overview in [`todo/`](../todo/README.md#server-overview).

[`alerts.toml`](alerts.toml) is a starter set of critical alerts: a machine, service or virtual machine is down, a disk, container or pool is almost full, a ZFS pool is in trouble, a disk became read-only, memory runs out or has errors, something is too hot, or the monitoring itself is down. Look through it and change the limits first.

## Install

Set `ALERT_TOKEN` in `bot/.env` first. Then, with Python 3.11 or newer on any machine at home:

```bash
python3 grafana/apply.py --print     # what the rules look like, changes nothing
GRAFANA_URL=http://192.168.1.110:3000 ALERT_TOKEN=<from bot/.env> \
  IGNORE_SERVICES="Minecraft,Test website" python3 grafana/apply.py
```

It asks for a Grafana administrator's login and doesn't store it, lists the alert rules you already have, and changes nothing until you say yes. If one of yours does the same as one of these, delete that `[[rule]]` from `alerts.toml` first. `IGNORE_SERVICES` lists services that may be down, by their `service` label. At the end it prints the token for `todo/.env`.

Everything goes into the folder **GLaDOS** and a contact point and policy of that name. Your other rules, contact points and policies stay, and critical alerts still reach whoever got them before. Running it again puts its own rules back as they are in `alerts.toml`. To undo it, delete the policy, the contact point, the folder and the service account `glados-overview`.

Tested with Grafana 13.4.1 and Prometheus 3.5.
