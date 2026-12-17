# Cronkeeper user guide

*[Version française](../fr/guide.md)*

Cronkeeper watches your scheduled scripts from Home Assistant, with no other
service to run. Each script says when it runs in a small header and reports its
runs to Home Assistant. Cronkeeper knows when every script is due and tells you
when one is late, failed, too long or gone. It also checks your services
itself (websites, certificates, ports, pings, DNS names) with active probes.

## How it works

1. Your scripts live in a folder that Home Assistant can read (inside its
   configuration folder), kept up to date as you like: `git pull`, rsync, a
   network share.
2. Each script starts with a **Cronkeeper header**: its id, its title, and the
   crontab line that runs it.
3. When it runs, the script calls its **webhook**: start, then ok or fail, with
   an optional result. The call libraries do it in one line.
4. Cronkeeper computes the next due time of each script from its cron line and
   shows statuses, entities, repairs and notifications.

## Installation

1. HACS > Integrations > ⋮ > Custom repositories: add
   `https://github.com/lunarok/ha-cronkeeper` as an *Integration*.
2. Install **Cronkeeper** and restart Home Assistant.
3. Settings > Devices & services > Add integration > **Cronkeeper**.
4. On the integration page, **Add a folder of scripts**:

| Setting | Meaning |
|---|---|
| Folder | Relative to the configuration folder (`scripts/cron`) or absolute inside it |
| Files to read | Patterns, default `*.sh, *.py`; subfolders are read, hidden ones skipped |
| Read the folder every | Default 60 min; the action `cronkeeper.reload_repository` reads now |
| Webhook secret | Generated; scripts send it, keep it out of the scripts themselves |
| Local network only | Default on: signals from outside the local network are refused |

## The script header

The header is a block of comments in the first 50 lines. Any comment prefix
works (`#`, `//`, `--`, `;`, `REM`): it is taken from the opening line.

```bash
#!/usr/bin/env bash
# --- cronkeeper ---
# id: nightly-backup
# title: Nightly backup
# title.fr: Sauvegarde nocturne
# cron: 0 3 * * * root /opt/scripts/nightly-backup.sh >> /var/log/cron-jobs.log 2>&1
# host: backup-host
# grace: 30m
# max_duration: 2h
# result: json
# result.fields: status(enum: ok|partial|failure), size(number, GB), failed(list)
# severity: critical
# --- end ---
```

| Field | Required | Meaning |
|---|---|---|
| `id` | yes | Lowercase letters, digits, dashes; unique; used in the webhook URL |
| `title`, `title.fr` | yes (`title`) | Name shown; `.fr` (or any language) when Home Assistant uses it |
| `description`, `expected` (`.fr`) | no | What it does, what a good run looks like |
| `cron` | yes, unless `schedule` | The full crontab line, user included (`/etc/crontab` format); `@daily`, `@hourly`, `@reboot` accepted; repeat for several schedules |
| `schedule` | no | Instead of `cron`: `every 10m` (systemd timer…) or `manual` |
| `host` | no | Host it runs on: one device per host |
| `timezone` | no | Time zone of the cron line; default: Home Assistant's |
| `grace` | no | Delay before "late"; default 10 % of the period, between 2 min and 1 h |
| `max_duration` | no | Longer than this: "too long" |
| `expect_success_within` | no | A success is expected at least this often (`7d`), even if most runs have nothing to do |
| `result` | no | `none`, `json` or `text` |
| `result.fields` | no | Fields of the JSON result shown as sensors: `name(type[: options][, unit])`; types `number`, `integer`, `string`, `boolean`, `enum`, `list`, `timestamp` |
| `severity` | no | `critical`, `warning` (default) or `info` (never notified) |
| `tags`, `owner`, `docs` | no | Grouping, owner, link to a procedure |

A `status` field of type `enum` decides the outcome of a run: `ok`, `partial`,
`failure`, and `skipped` for a run that had nothing to do. Other values are
mapped with `=`: `status(enum: ok|failure|no_disk=skipped)`.

Templates for bash, Python and PowerShell are in
[`templates/`](../../templates). An invalid header creates a **repair** naming
the file and the line; the other scripts keep working.

### Check headers before committing

`header.py` runs on its own (Python 3.13+, no Home Assistant):

```bash
python header.py check *.sh *.py
python header.py check --crontab /etc/crontab *.sh
crontab -l | python header.py check --crontab - --crontab-user root *.sh
```

With `--crontab`, every `cron` line of a header must exist as such in the real
crontab: a moved schedule or a missing line is an error. It fits a pre-commit
hook of the scripts repository.

## Reporting runs from a script

Write `/etc/cronkeeper.conf` on the host (readable only by the users that run
the scripts):

```ini
CRONKEEPER_URL=http://192.0.2.10:8123
CRONKEEPER_TOKEN=the-webhook-secret-of-the-folder
```

**bash**: copy [`client/cronkeeper.sh`](../../client/cronkeeper.sh) to the host.

```bash
. /usr/local/lib/cronkeeper.sh
ck_start
ck_trap                      # ok or fail from the exit code, automatically
ck_log "dump done"
# or explicitly: ck_ok "3 copies" '{"status": "ok", "size": 12.5}'
#                ck_fail "disk full" 1
```

**Python**: copy [`client/cronkeeper.py`](../../client/cronkeeper.py) next to the scripts.

```python
import cronkeeper

with cronkeeper.run() as job:  # fail is reported if an exception escapes
    job.log("dump done")
    job.result = {"status": "ok", "size": 12.5}
```

Calls last 5 s at most, are retried twice and never stop the script.

**Raw webhook**: `POST /api/webhook/cronkeeper_<id>` with the header
`X-Cronkeeper-Token: <secret>` (or `?token=<secret>`). The event is `?event=`
or the `event` field: `start`, `ok` (default), `fail`, `log`. Optional fields:
`exit_code`, `duration` (s), `message`, `run_id`, `result`. Any other JSON key
is taken as part of the result: a script that already posts its own JSON report
works by changing its URL only.

## Statuses

| Status | When |
|---|---|
| OK | Last run succeeded (or had nothing to do) |
| Running | Started, not finished yet |
| Late | No signal after a due time plus the grace, or no success within `expect_success_within` |
| Failed | `fail`, a non-zero exit code or a `failure` status, until the next success |
| Partial | `partial` status |
| Too long | Running, or ran, longer than `max_duration` |
| Paused | Monitoring paused |
| Removed | No longer in its folder: confirm in the repair to delete its entities |
| Never seen | No signal yet, and no run missed since it is watched |

A restart of Home Assistant creates no false alarm: states are saved, and only
times are compared.

### Silent hosts

When at least two scripts of the same `host` missed a run, and no script of
that host sent anything since the first of these runs was due, the host itself
(or its network) is likely down. Cronkeeper then sends **one** message for the
host instead of one per script, turns on the host's **silent** binary sensor,
and says so again when a script of the host reports. A single late script on a
host stays a script problem.

## Active probes

Probes are checked by Home Assistant itself, at an interval. Add one from the
integration page (**Add a probe**), or list them in a `cronkeeper.yaml` file at
the root of a folder of scripts (read with the folder; see
`templates/cronkeeper.yaml`). For the same `id`, the probe added from the
integration page wins over the file.

| Type | Checks | Measures |
|---|---|---|
| `http` | Status code (`expected_status`, default `200-399`), `keyword` present, `keyword_absent` absent, `json_path` equal to `json_value`, `max_response_time` | Response time |
| `tls` | Certificate valid, for this name, not expiring within `days` (default 14) | Days left |
| `tcp` | The `port` accepts connections | Connection time |
| `icmp` | The host answers pings (`count`, default 3) | Round trip, packet loss |
| `dns` | The name resolves (`record_type`, default `A`), to `expected` if given, through `nameserver` if given | Resolution time |

Each probe has an `id` (lowercase letters, digits, dashes), a `type`, a
`target` (the URL for `http`, else a host name or address) and an optional
`title` (`title.fr`…). HTTP probes also take `method` (`GET` or `HEAD`),
`follow_redirects` and `verify_ssl` (both on by default).

Settings common to every type:

| Setting | Meaning |
|---|---|
| `interval` | Seconds between checks, default 300, 30 at least; checks are spread over time |
| `timeout` | Seconds, default 10 |
| `failures` | Failed checks in a row before the probe is down, default 2 |
| `successes` | Good checks in a row before it is up again, default 1 |
| `severity` | `critical`, `warning` (default) or `info` (no notification) |
| `group` | Device of the probe; the name of a script `host` puts it with its scripts. Default: the host checked |
| `tags`, `docs` | For `get_report` and `check_now`; a link sent with notifications |
| `maintenance` | Daily window such as `02:00-03:00` (Home Assistant time) with no check |
| `headers` | HTTP only, `Name: value`; masked in diagnostics (prefer the integration page for secrets) |

```yaml
probes:
  - id: website
    type: http
    target: https://example.com/
    title: Website
    title.fr: Site web
    keyword: Welcome
    severity: critical
  - id: website-certificate
    type: tls
    target: example.com
    days: 21
  - id: backup-host-ping
    type: icmp
    target: 192.0.2.10
    group: backup-host
```

An invalid probe in the file creates a repair and keeps its former settings;
an unreadable file keeps every probe as it was. A probe removed from the file
is removed with its entities.

## Entities, actions and events

Per script, on the device of its host (or of its folder): **status** (with
reason, cron line, last message, log, next run… as attributes), **problem**,
**last run**, **last success**, **next run**, **duration**, one sensor per
field of `result.fields`, and a **monitoring** switch. On the Cronkeeper
device: **problems** (count, list as attribute), **late scripts**,
**probes down**, **all good**, the **notifications** switch and, when set, the
**heartbeat**. Per host: a **silent** binary sensor.

Per probe, on the device of its group: **status** (ok, down, paused, never
checked; with reason, detail of the last check, last success… as attributes),
**problem**, **response time** (or **certificate days left** for `tls`),
**packet loss** for `icmp`, a **monitoring** switch and a **check now**
button.

| Action | What it does |
|---|---|
| `cronkeeper.get_report` | Returns the state of everything (or of a `tag` / `host`) and a `text` ready for a summary |
| `cronkeeper.pause` | Pauses scripts and probes (target: any of their entities, or a device: a whole host), with an optional `duration` |
| `cronkeeper.resume` | Resumes them; runs missed during the pause are not held against them |
| `cronkeeper.acknowledge` | Marks the current problem as seen: no more reminders until back to normal |
| `cronkeeper.check_now` | Checks probes now: the targeted ones, else those with the `tag`, else all |
| `cronkeeper.reload_repository` | Reads the folders now |

```yaml
- action: cronkeeper.get_report
  data:
    tag: backup
  response_variable: report
- action: notify.mobile_app_phone
  data:
    message: "{{ report.text }}"
```

Events: `cronkeeper_status_changed` (`id`, `kind` `script` or `probe`,
`old_status`, `new_status`, `reason`, `severity`, `host`),
`cronkeeper_run_finished` (`id`, `outcome`, `duration`, `exit_code`,
`message`, `result`) and `cronkeeper_host_status_changed` (`host`, `silent`,
`late`).

## Notifications

Integration page > **Configure**: choose **your own script** (recommended: it
can send to Telegram, the mobile app…) or a `notify` action. The script is
called with the fields `title`, `message`, `tag`, `link`, `clear` and
`actions`; rename them in the options if your script uses other names.

- One message when scripts or probes enter a problem (grouped within 30 s),
  one when they are back to normal (optional). A silent host gets one message
  for all its late scripts.
- Optional reminder every N hours while a problem is not acknowledged.
- Nothing for `severity: info`, paused or removed scripts, nor while the
  **Notifications** switch is off (handy while running side by side with an
  older setup).
- Problem messages carry an **Acknowledge** button (mobile app action
  `CRONKEEPER_ACK_<id>`, `CRONKEEPER_ACK_probe:<id>` for a probe,
  `CRONKEEPER_ACK_host:<host>` for a silent host).

## Watching the watcher

Everything runs in Home Assistant: if Home Assistant or its host is down,
nobody is told. For that, create a check on a free external heartbeat service
(for example healthchecks.io), then paste its ping URL in the integration
options (**Heartbeat URL**, sent every 5 minutes by default). When the calls
stop, that service alerts you. The **heartbeat** binary sensor shows whether
the calls get through; the URL is kept secret (not shown in entities nor
diagnostics).

## Moving from hand-written automations

1. Add the header to each script and check it with `header.py check --crontab`.
2. Add `ck_start` / `ck_trap` (or keep your JSON report and point it at the
   Cronkeeper webhook as well).
3. Turn the **Notifications** switch off and let both setups run side by side
   for one or two weeks; compare statuses with your current automations.
4. Configure notifications, turn the switch on, then remove the old "report
   missing" and relay automations; use `cronkeeper.get_report` in your
   summaries.

## Troubleshooting

- **A script stays "Never seen"**: check the token (Home Assistant logs
  "Refused a signal"), the URL, and that the host is on the local network (or
  turn "Local network only" off for that folder).
- **"Late" right after a change of schedule**: the folder is read every hour;
  run `cronkeeper.reload_repository`.
- **No entity for a script**: look at Settings > Repairs for a header problem.
- **A ping probe says "Pings not allowed on this system"**: Home Assistant may
  not send ICMP without privileges there; use a `tcp` probe instead.
- **Diagnostics**: integration page > ⋮ > Download diagnostics (secrets
  masked).
