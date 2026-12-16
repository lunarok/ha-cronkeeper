# Changelog

Every release, in English and in French. / Chaque version, en anglais et en français.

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
