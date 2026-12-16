# Cronkeeper

*[Version française](README.fr.md)*

Health of your scheduled jobs and services, inside Home Assistant, with no
external service to run.

- **Scheduled scripts**: each script declares when it runs in a small header,
  and reports its start, end and result to Home Assistant. Cronkeeper knows
  when every script is due and flags a script that is late, failed, too long
  or gone.
- **Services** (planned for 0.2): websites, APIs, ports and certificates
  checked at a regular interval.

**Documentation: [user guide](docs/en/guide.md)** (header format, call
libraries for bash and Python, entities, actions, notifications,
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
