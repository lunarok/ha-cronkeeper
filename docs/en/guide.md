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
| `max_duration` | no | Longer than this: "too long". Until then, a run going on is "running", even when its next scheduled times pass (see `overlap`) |
| `overlap` | no | Overlapping runs: `allow` (default) or `late`. With `allow` and a `max_duration`, the times due while a run goes on are not counted as missed (their runs usually stop on its lock); the first time due after its end is expected as usual. `late`: behaviour of 0.3, a missed time makes the script late |
| `entity_names` | no | Entity names: `full` (default) or `short`, without the script title (the device, the host, is still shown by Home Assistant) |
| `expect_success_within` | no | A success is expected at least this often (`7d`), even if most runs have nothing to do |
| `result` | no | `none`, `json` or `text` |
| `result.fields` | no | Fields of the JSON result shown as sensors: `name(type[: options][, unit][; option: value…])`; types `number`, `integer`, `string`, `boolean`, `enum`, `list`, `timestamp`; repeat the line for more fields |
| `result.binary` | no | Binary sensors computed from the JSON result: `name(class; path: … or when: …)`; see below |
| `severity` | no | `critical`, `warning` (default) or `info` (never notified) |
| `tags`, `owner`, `docs` | no | Grouping, owner, link to a procedure |

A `status` field of type `enum` decides the outcome of a run: `ok`, `partial`,
`failure`, and `skipped` for a run that had nothing to do. Other values are
mapped with `=`: `status(enum: ok|failure|no_disk=skipped)`.

Templates for bash, Python and PowerShell are in
[`templates/`](../../templates). An invalid header creates a **repair** naming
the file and the line; the other scripts keep working.

### Rich result fields

`result.fields` and `result.binary` may be repeated, one line per field, to
keep headers readable. Options follow the type and unit, after `;`:

```bash
# result: json
# result.fields: nvme_temp(number, °C; path: disks.nvme0.temp; class: temperature; precision: 0)
# result.fields: nvme_wear(number, %; path: disks.nvme0.used; icon: mdi:harddisk; attrs: disks.nvme0)
# result.fields: nvme_hours(number, h; path: disks.nvme0.hours; class: duration; state: total_increasing)
# result.fields: last_success(timestamp; from: received_at; only_if: status == "ok")
# result.binary: nvme_problem(problem; when: disks.nvme0.passed != true or disks.nvme0.errors > 0)
# result.binary: reboot_required(update; path: reboot_required)
```

| Option | Example | Effect |
|---|---|---|
| `path` | `disks.nvme0.temp`, `items[0].name` | Where the value is in the report; default: the field name |
| `missing` | `keep`, `unknown`, `default` | Value absent (or `null`) from a report: keep the last one (default), unknown, or `default` |
| `default` | `0` | Value used when absent (implies `missing: default`) |
| `class` | `temperature`, `data_size`, `duration`, `timestamp`, `date` | Device class of Home Assistant; the unit must suit it |
| `state` | `measurement`, `total`, `total_increasing`, `none` | State class; numbers default to `measurement` |
| `precision` | `1` | Suggested display precision |
| `scale` | `0.001` | Multiplier applied first (Wh to kWh, bytes to MB) |
| `icon` | `mdi:harddisk` | Icon |
| `attrs` | `disks.nvme0, model=info.model` | Attributes read from the report (objects too, 4 KB each at most); `name=path` to name one |
| `object_id` | `nvme_temperature` | Entity id suggested when the entity is created |
| `only_if` | `status == "ok"` | Only the reports where the condition is true update the field |
| `from` | `received_at` | The value is the time the report was received (`timestamp` field) |
| `on` | `run`, `data`, `both` | Reports that update the field (default `both`) |
| `when` | `a.passed != true or a.errors > 0` | `result.binary` only: on when the condition is true |
| `name`, `name.fr` | `NVMe temperature` | Displayed entity name; `name.<language>` when Home Assistant uses that language. Without it: the field id, `_` as spaces. No `,` `;` `(` `)` in it |

A name changed in Home Assistant (entity settings) always wins over `name`.
`python header.py check` warns when two fields of a script would get the same
name.

A `timestamp` field takes an ISO 8601 time (without time zone: Home
Assistant's), or Unix seconds as a number or as text (`date +%s`;
above 10¹¹, milliseconds: `date +%s%3N`). `0`, `null` and an empty text mean
"no value" and follow `missing`.

`result.binary` creates **binary sensors**. The part before the first `;` is
the device class (`problem`, `connectivity`, `update`… or nothing). The value
is a boolean read with `path` (`true`, `1`, `"on"`, `"yes"`), or a condition
`when`. Conditions are a small, safe language without Jinja: paths,
comparisons `== != > >= < <=`, `and`, `or`, `not`, numbers, strings in
quotes, `true`, `false`, `null`; `and` binds tighter than `or`. A path absent
from the report is `null`; when no path of the condition is in the report, the
binary sensor follows `missing`.

Every field keeps its last value and the time it was received (attribute
**received at**) across restarts. A value that cannot be read (text in a
`number`) makes the sensor unknown and opens one repair for the field, which
goes away with the next valid value.

### Check headers before committing

`header.py` runs on its own (Python 3.13+, no Home Assistant):

```bash
python header.py check *.sh *.py
python header.py check --crontab /etc/crontab *.sh
crontab -l | python header.py check --crontab - --crontab-user root *.sh
python header.py check --sample report.json disk-health.sh
```

With `--crontab`, every `cron` line of a header must exist as such in the real
crontab: a moved schedule or a missing line is an error. It fits a pre-commit
hook of the scripts repository. With `--sample`, the result fields are read
from an example report and their values printed (`--event data` for a data
report): a header can be tested without Home Assistant. Classes and units,
conditions, paths, and `object_id` unique among the files are checked too.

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
ck_data '{"disks": {"sda": {"temp": 38}}}'   # fields only, at any time
```

**Python**: copy [`client/cronkeeper.py`](../../client/cronkeeper.py) next to the scripts.

```python
import cronkeeper

with cronkeeper.run() as job:  # fail is reported if an exception escapes
    job.log("dump done")
    job.data({"disks": {"sda": {"temp": 38}}})  # fields only, at any time
    job.result = {"status": "ok", "size": 12.5}
```

Calls last 5 s at most, are retried twice and never stop the script.

**Raw webhook**: `POST /api/webhook/cronkeeper_<id>` with the header
`X-Cronkeeper-Token: <secret>` (or `?token=<secret>`). The event is `?event=`
or the `event` field: `start`, `ok` (default), `fail`, `log`, `data`. Optional fields:
`exit_code`, `duration` (s), `message`, `run_id`, `result`. Any other JSON key
is taken as part of the result: a script that already posts its own JSON report
works by changing its URL only.

A `data` report updates the result fields and binary sensors only: no start,
no end, and it neither causes nor clears lateness. It suits a script that
publishes a measure more often than it really runs, or a second family of
measures of the same script.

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

### Host restart

When the host of the scripts restarts, the runs due while it was down, and just
after it started, cannot happen: cron is not running yet. Cronkeeper excuses
them: they are neither late nor missed in the statistics. Each script is then
expected again from its first run due after the **delay after the host starts**
(`startup_grace`, integration page > **Configure**, 10 min by default, 0 to
60). A script that does not resume is reported then.

Cronkeeper knows that a host restarted:

- best, from the start time sent by one of its scripts in a field of class
  `uptime`, for example a script run by `@reboot`:

```bash
#!/usr/bin/env bash
# --- cronkeeper ---
# id: backup-host-boot
# title: Start of backup-host
# title.fr: Démarrage de backup-host
# cron: @reboot root /opt/scripts/boot.sh
# host: backup-host
# result: json
# result.fields: boot(timestamp; class: uptime)
# --- end ---
. /usr/local/lib/cronkeeper.sh
sleep 60   # the network, and Home Assistant if it runs on the same host
ck_ok "" "{\"boot\": $(awk '/^btime/ {print $2}' /proc/stat)}"
```

- otherwise, from the first signal after a complete silence: no script of the
  host reported for about twice the shortest period of its scripts, and at
  least two of them missed a run. With a single script, a restart cannot be
  told from a script that stopped: only the start time excuses a long stop.

The host is the `host` of the header; the scripts without `host` count as one
host.

While no script of a host reports, nobody knows yet whether it is restarting.
Lateness is then held for the same delay, counted from the first missed run,
before the scripts are judged one by one. So a script that is the only one to
run often on its host is reported late up to `startup_grace` later than without
this option. With `startup_grace` at 0, nothing is excused and nothing is held.

While a run is excused, the status sensor of the script has the attributes
`excused_until` and `excused_reason` (`host_down` or `host_startup`). Each
restart is one line of the logbook and one event `cronkeeper_host_restarted`.
The diagnostics list the known restarts of each host, with their source
(`uptime` or `silence`).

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
**last run**, **last success**, **next run**, **duration**, **success
rate**, **average duration** (see [Statistics](#statistics)), one sensor per
field of `result.fields`, one binary sensor per field of `result.binary`, and a
**monitoring** switch. On the Cronkeeper
device: **problems** (count, list as attribute), **late scripts**,
**probes down**, **all good**, the **notifications** switch and, when set, the
**heartbeat**. Per host: a **silent** binary sensor.

Per probe, on the device of its group: **status** (ok, down, paused, never
checked; with reason, detail of the last check, last success… as attributes),
**problem**, **availability**, **response time** and **average response
time** (or **certificate days left** for `tls`),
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
| `cronkeeper.get_crontab` | Returns the cron lines of a `folder` (or of all), grouped by host, in the `system` or `user` `layout` (see [Crontab of a folder](#crontab-of-a-folder)) |
| `cronkeeper.adopt_entity` | Gives a Cronkeeper entity (`target`) the entity id of a removed entity (`source`), to keep its history and statistics |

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
`message`, `result`), `cronkeeper_host_status_changed` (`host`, `silent`,
`late`) and `cronkeeper_host_restarted` (`host`, `started`, `down_since`,
`excused_until`, `source` `uptime` or `silence`).

## Statistics

Cronkeeper keeps the runs of each script and the checks of each probe, and
sums them up per day for 90 days. Four sensors show the figures of the last
30 days (the last 7 days are in their attributes):

| Sensor | For | Meaning |
|---|---|---|
| Success rate (%) | scripts | Successful runs among the runs that count: successful, partial, failed and **missed** runs |
| Average duration (s) | scripts | Average duration of the runs, with the longest one as attribute |
| Availability (%) | probes | Good checks among all checks |
| Average response time (ms) | probes | Average response time of the checks (not for `tls`) |

- A **missed run** is a due time with no signal at all. While a script is
  late, each due time that passes counts as one missed run, and the count
  stops when it reports again. Runs whose `status` means "nothing to do"
  (`skipped`, the absent USB disk) count neither for nor against it, nor do the
  runs excused by a [host restart](#host-restart).
- The days are those of the time zone of Home Assistant. Statistics start with
  version 1.0: the first days rest on few runs (attribute `since`).
- These sensors have a state class: Home Assistant keeps their long-term
  statistics, for a statistics graph card over months.
- Late periods and periods down are kept 7 days, for the card.

## Dashboard card

The integration brings its own card, loaded on every dashboard: no resource to
add. Edit a dashboard > **Add card** > **Cronkeeper**; the visual editor sets
every option.

![The Cronkeeper card](../images/card-en.png)

```yaml
type: custom:cronkeeper-card
title: Scheduled jobs
group_by: host
period: 24h
problems_only: false
```

| Option | Default | Meaning |
|---|---|---|
| `title` | "Scheduled jobs" | Title of the card (empty: no title) |
| `entry` | the only one | Cronkeeper entry to show |
| `group_by` | `host` | `host`, `tag`, `folder` or `none` |
| `period` | `24h` | Timeline over `24h` or `7d` (also switchable on the card) |
| `problems_only` | `false` | Start with only the problems shown (switchable on the card) |
| `show_probes` | `true` | Show the active probes too |
| `show_timeline` | `true` | Show the timeline of each script and probe |
| `show_stats` | `true` | Show the success rate, average duration and missed runs |

- One line per script or probe: status dot and badge, last run, next one,
  statistics. Problems come first in each group. A click opens the details of
  its status sensor (attributes, history, monitoring switch).
- The **timeline** shows each run as a bar as long as the run, green for a
  success, orange for a partial run, red for a failure, grey for "nothing to
  do", blue for a run going on. Late periods are hatched orange, periods down
  of a probe hatched red. Hovering a bar shows its time and duration;
  hovering a title shows the description and the expected result.
- The card follows the theme of Home Assistant (light and dark) and its
  language (English or French). It asks Home Assistant for its data again
  when a status changes, and at least every 5 minutes.

### Crontab of a folder

Each script declares its own cron lines; the **Crontab** button of the card
gathers those of a folder in one text, grouped by host, ready to compare with
`crontab -l` or to paste on the host. With `group_by: folder`, each folder has
its own button.

![The crontab of a folder](../images/crontab-en.png)

- **System** layout: the format of `/etc/crontab` and `/etc/cron.d`, with the
  user column, exactly as in the headers.
- **User** layout: the format of `crontab -e`, without the user column, one
  block per user.
- Scripts without a cron line (`schedule: every …` or `manual`) are listed as
  comments. **Copy** puts the text in the clipboard (Home Assistant must be
  served over HTTPS for that; otherwise the text is selected).

The same text comes from the action `cronkeeper.get_crontab`, for instance to
write it to a file or to compare it in an automation:

```yaml
- action: cronkeeper.get_crontab
  data:
    folder: scripts
    layout: system
  response_variable: crontab
- action: notify.mobile_app_phone
  data:
    message: "{{ crontab.text }}"
```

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

### Keeping the history of a template sensor

A template sensor fed by a webhook is replaced by a result field. History and
statistics follow the entity id, so the new sensor can take over the id of
the old one:

1. Remove the template sensor from the YAML configuration and reload the
   templates.
2. Call `cronkeeper.adopt_entity` with `source` (the old entity id) and
   `target` (the Cronkeeper sensor). It checks that the old entity is no longer
   provided, and that its unit and statistic type match; then it removes the
   old entity from the registry and renames the Cronkeeper sensor.

```yaml
action: cronkeeper.adopt_entity
data:
  source: sensor.nvme_temperature
  target: sensor.backup_host_disk_health_nvme_temp
```

Several at once, in one pass, with the detail of each pair in the response
(`ok`, or `refused` with the reason); a refused pair does not stop the others:

```yaml
action: cronkeeper.adopt_entity
data:
  pairs:
    - source: sensor.nvme_temperature
      target: sensor.backup_host_disk_health_nvme_temp
    - source: sensor.backup_size
      target: sensor.backup_host_nightly_backup_size
response_variable: adopted
```

By hand, it is the same: remove the old entity (**Settings > Entities**), then
give its entity id to the Cronkeeper sensor. A template sensor without
`unique_id` is not in the registry: removing it from YAML is enough, and
`object_id: nvme_temperature` in the header gives the new sensor its id at
creation.

## Troubleshooting

- **A script stays "Never seen"**: check the token (Home Assistant logs
  "Refused a signal"), the URL, and that the host is on the local network (or
  turn "Local network only" off for that folder).
- **"Late" right after a change of schedule**: the folder is read every hour;
  run `cronkeeper.reload_repository`.
- **No entity for a script**: look at Settings > Repairs for a header problem.
- **A ping probe says "Pings not allowed on this system"**: Home Assistant may
  not send ICMP without privileges there; use a `tcp` probe instead.
- **The card is missing from the card picker**: reload the page without the
  browser cache (Ctrl+Shift+R, or clear the cache of the mobile app).
- **Diagnostics**: integration page > ⋮ > Download diagnostics (secrets
  masked).
