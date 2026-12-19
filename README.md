# Cronkeeper

*[Version française](README.fr.md)*

Health of your scheduled jobs and services, inside Home Assistant, with no
external service to run.

- **Scheduled scripts**: each script declares when it runs in a small header,
  and reports its start, end and result to Home Assistant. Cronkeeper knows
  when every script is due and flags a script that is late, failed, too long
  or gone.
- **Sensors from the reports**: the JSON report of a script becomes sensors and
  binary sensors declared in the same header (nested values, device classes,
  units, conditions), with no template sensor on the side.
- **Services**: websites, APIs, certificates, ports, pings and DNS names
  checked by Home Assistant itself at a regular interval (active probes).
- **One alert per silent host** instead of one per script, and an optional
  **outgoing heartbeat** so that an outside service tells you when Home
  Assistant itself is down.

**Documentation: [user guide](docs/en/guide.md)** (header format, call
libraries for bash and Python, active probes, entities, actions, notifications,
troubleshooting).

## Installation (HACS)

1. HACS > Integrations > ⋮ > Custom repositories: add this repository as an
   *Integration*.
2. Install **Cronkeeper**, restart Home Assistant.
3. Settings > Devices & services > Add integration > **Cronkeeper**.
4. On the integration page, add a **folder of scripts** (inside the
   configuration folder).

## License

GPL-3.0
