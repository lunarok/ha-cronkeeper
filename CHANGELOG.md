# Changelog

Every release, in English and in French. / Chaque version, en anglais et en français.

## 0.2.0

### English

Active probes, silent hosts, outgoing heartbeat.

- Active probes checked by Home Assistant itself: HTTP(S) (status, text
  present or absent, JSON value, response time), TLS certificate (validity,
  name, days left), TCP port, ping (ICMP) and DNS name. Added from the
  integration page, or listed in a `cronkeeper.yaml` file in a folder of
  scripts (template in `templates/`); the integration page wins for the same
  id.
- Per probe: status, problem, response time (days left for certificates,
  packet loss for pings), monitoring switch and "check now" button; a "probes
  down" total. Checks spread over time, down after N failures in a row, back
  after M successes, daily maintenance window.
- Probes share the notifications, acknowledgements, reminders and report of
  the scripts; new action `cronkeeper.check_now`.
- Silent host: when several scripts of a host stop reporting, one message for
  the host instead of one per script, a "silent" binary sensor per host, and
  the event `cronkeeper_host_status_changed`.
- `pause`, `resume` and `acknowledge` also take a device: pause a whole host
  during maintenance.
- Outgoing heartbeat: Home Assistant calls a URL (for example a healthchecks.io
  check) at an interval, so that an outside service warns you when Home
  Assistant is down; a "heartbeat" binary sensor shows whether it gets through.
- `cronkeeper_status_changed` events carry `kind` (`script` or `probe`); the
  report lists probes and silent hosts.

### Français

Sondes actives, hôtes muets, signal de vie sortant.

- Sondes actives vérifiées par Home Assistant lui-même : HTTP(S) (statut,
  texte présent ou absent, valeur JSON, temps de réponse), certificat TLS
  (validité, nom, jours restants), port TCP, ping (ICMP) et nom DNS. Ajoutées
  depuis la page de l'intégration, ou listées dans un fichier `cronkeeper.yaml`
  dans un dossier de scripts (modèle dans `templates/`) ; la page de
  l'intégration l'emporte pour un même identifiant.
- Par sonde : état, problème, temps de réponse (jours restants pour les
  certificats, pertes pour les pings), interrupteur de surveillance et bouton
  « vérifier » ; un total « sondes en panne ». Vérifications étalées dans le
  temps, panne après N échecs d'affilée, retour après M succès, fenêtre de
  maintenance quotidienne.
- Les sondes partagent les notifications, accusés de réception, rappels et
  rapport des scripts ; nouvelle action `cronkeeper.check_now`.
- Hôte muet : quand plusieurs scripts d'un hôte ne se signalent plus, un seul
  message pour l'hôte au lieu d'un par script, un capteur binaire « muet » par
  hôte et l'événement `cronkeeper_host_status_changed`.
- `pause`, `resume` et `acknowledge` acceptent aussi un appareil : mettre en
  pause tout un hôte pendant une maintenance.
- Signal de vie sortant : Home Assistant appelle une URL (par exemple un
  contrôle healthchecks.io) à intervalle régulier, pour qu'un service extérieur
  vous prévienne quand Home Assistant est arrêté ; un capteur binaire « signal
  de vie » montre si les appels passent.
- Les événements `cronkeeper_status_changed` portent `kind` (`script` ou
  `probe`) ; le rapport liste les sondes et les hôtes muets.

## 0.1.0

### English

First release: scheduled scripts.

- Folders of scripts (inside the configuration folder) read at an interval;
  scripts declare their schedule in a header (cron lines, `every`, `manual`,
  grace, maximum duration, `expect_success_within`, result fields, severity).
- One webhook per script, protected by a secret, local network only by
  default; call libraries for bash and Python; compatible with scripts that
  already post their own JSON report.
- Statuses (ok, running, late, failed, partial, too long, paused, removed,
  never seen), saved across restarts, with entities per script and totals.
- Repairs for invalid headers, unreadable folders, duplicate ids and removed
  scripts.
- Notifications through your own script or a `notify` action: grouped,
  back-to-normal message, reminders, acknowledge button, global switch.
- Actions `get_report`, `pause`, `resume`, `acknowledge`, `reload_repository`;
  events `cronkeeper_status_changed`, `cronkeeper_run_finished`.
- Command line header validator, with comparison against the real crontab.
- User guide in English and French.

### Français

Première version : scripts planifiés.

- Dossiers de scripts (dans le dossier de configuration) relus à intervalle ;
  les scripts déclarent leur planification dans un en-tête (lignes cron,
  `every`, `manual`, délai de grâce, durée maximale, `expect_success_within`,
  champs de résultat, sévérité).
- Un webhook par script, protégé par un secret, réseau local uniquement par
  défaut ; bibliothèques d'appel bash et Python ; compatible avec les scripts
  qui envoient déjà leur propre rapport JSON.
- États (OK, en cours, en retard, en échec, partiel, trop long, en pause,
  retiré, jamais vu), conservés au redémarrage, avec entités par script et
  totaux.
- Réparations pour les en-têtes invalides, les dossiers illisibles, les
  identifiants en double et les scripts retirés.
- Notifications par votre propre script ou une action `notify` : regroupées,
  message de retour à la normale, rappels, bouton d'accusé de réception,
  interrupteur général.
- Actions `get_report`, `pause`, `resume`, `acknowledge`, `reload_repository` ;
  événements `cronkeeper_status_changed`, `cronkeeper_run_finished`.
- Validateur d'en-têtes en ligne de commande, avec comparaison à la vraie
  crontab.
- Guide d'utilisation en anglais et en français.
