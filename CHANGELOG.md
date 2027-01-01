# Changelog

Every release, in English and in French. / Chaque version, en anglais et en français.

## 1.1.0

### English

Restarting the scripts' host no longer raises late alerts: runs due while it
was down and within a delay after it starts (10 min by default) are excused.

**New**

- Option **Delay after the host starts** (`startup_grace`, 0 to 60 min): runs
  due while the host was down and within this delay are neither late nor
  missed in the statistics. A script that does not resume is reported after it.
- The restart is known from a result field of class `uptime` (for example sent
  by an `@reboot` script), or else guessed from a complete silence of the host
  during which at least two of its scripts missed a run.
- Attributes `excused_until` and `excused_reason` on the status sensor, one
  logbook line and one event `cronkeeper_host_restarted` per restart, known
  restarts in the diagnostics.

**Changes**

- While no script of a host reports, lateness is held for the same delay. A
  script that is the only one to run often on its host is therefore reported
  late up to 10 minutes later than before. Set the option to 0 to get the
  behaviour of 1.0 back.

### Français

Un redémarrage de l'hôte des scripts ne déclenche plus d'alertes de retard :
les exécutions prévues pendant l'arrêt et dans le délai qui suit le démarrage
(10 min par défaut) sont excusées.

**Nouveautés**

- Option **Délai après le démarrage de l'hôte** (`startup_grace`, de 0 à
  60 min) : les exécutions prévues pendant l'arrêt de l'hôte et dans ce délai
  ne sont ni en retard, ni manquées dans les statistiques. Un script qui ne
  reprend pas est signalé ensuite.
- Le redémarrage est connu par un champ de résultat de classe `uptime` (envoyé
  par exemple par un script `@reboot`), à défaut déduit d'un silence complet de
  l'hôte pendant lequel au moins deux de ses scripts ont manqué une exécution.
- Attributs `excused_until` et `excused_reason` sur le capteur d'état, une ligne
  de journal et un événement `cronkeeper_host_restarted` par redémarrage,
  redémarrages connus dans les diagnostics.

**Changements**

- Tant qu'aucun script d'un hôte ne se signale, les retards sont retenus
  pendant ce même délai. Un script qui est le seul à tourner souvent sur son
  hôte est donc signalé en retard jusqu'à 10 minutes plus tard qu'avant. Mettre
  l'option à 0 pour retrouver le comportement de la 1.0.

## 1.0.0

### English

Version 1.0: the dashboard card, long statistics and the crontab of each
folder.

**New**

- **Dashboard card** `custom:cronkeeper-card`, loaded on every dashboard
  (no resource to add), with a visual editor: scripts and probes grouped by
  host, tag or folder, status, last and next run, statistics, and a
  **timeline over 24 hours or 7 days** (one bar per run, coloured by result;
  late periods and periods down hatched). "Problems only" filter, a click
  opens the details of the status sensor; description and expected result on
  hover. Follows the theme (light and dark) and the language (English,
  French).
- **Crontab of a folder**: the cron lines of all the scripts of a folder,
  taken from their headers and grouped by host, in one text to compare with
  `crontab -l` or to paste. Shown by the card (button **Crontab**, with a
  **Copy** button), in the system layout (`/etc/crontab`, with the user) or
  the user layout (`crontab -e`, one block per user). Also from the new action
  `cronkeeper.get_crontab`.
- **Long statistics**: new sensors **success rate** and **average duration**
  per script, **availability** and **average response time** per probe, over
  30 days (7 days in attributes), with long-term statistics in Home
  Assistant. A missed run counts as a failed one; a run with nothing to do
  (`skipped`) does not count. Runs, late periods and daily counts are kept
  (7 days of runs, 90 days of counts) and survive restarts.
- Guide: new chapters *Statistics*, *Dashboard card* and *Crontab of a
  folder*, with screenshots, in English and French.

**Changes**

- Statistics start with this version: the first days rest on few runs.
- The integration now depends on `http` and `websocket_api` (part of every
  Home Assistant installation) and is set up after `frontend`.

### Français

Version 1.0 : la carte du tableau de bord, les statistiques longues et la
crontab de chaque dossier.

**Nouveautés**

- **Carte du tableau de bord** `custom:cronkeeper-card`, chargée sur tous les
  tableaux de bord (aucune ressource à ajouter), avec un éditeur visuel :
  scripts et sondes groupés par hôte, étiquette ou dossier, état, dernière et
  prochaine exécution, statistiques, et une **frise sur 24 heures ou
  7 jours** (une barre par exécution, colorée selon le résultat ; retards et
  pannes hachurés). Filtre « Problèmes seulement », un clic ouvre le détail
  du capteur d'état ; description et résultat attendu au survol. Suit le
  thème (clair et sombre) et la langue (anglais, français).
- **Crontab d'un dossier** : les lignes cron de tous les scripts d'un
  dossier, tirées de leurs en-têtes et groupées par hôte, en un seul texte à
  comparer avec `crontab -l` ou à coller. Affichée par la carte (bouton
  **Crontab**, avec un bouton **Copier**), en présentation système
  (`/etc/crontab`, avec l'utilisateur) ou utilisateur (`crontab -e`, un bloc
  par utilisateur). Aussi par la nouvelle action `cronkeeper.get_crontab`.
- **Statistiques longues** : nouveaux capteurs **taux de réussite** et
  **durée moyenne** par script, **disponibilité** et **temps de réponse
  moyen** par sonde, sur 30 jours (7 jours en attributs), avec statistiques
  longues dans Home Assistant. Une exécution manquée compte comme un échec ;
  une exécution sans rien à faire (`skipped`) ne compte pas. Les exécutions,
  les retards et les cumuls par jour sont gardés (7 jours d'exécutions,
  90 jours de cumuls) et survivent aux redémarrages.
- Guide : nouveaux chapitres *Statistiques*, *Carte du tableau de bord* et
  *Crontab d'un dossier*, avec captures, en anglais et en français.

**Changements**

- Les statistiques commencent avec cette version : les premiers jours
  reposent sur peu d'exécutions.
- L'intégration dépend désormais de `http` et `websocket_api` (présents dans
  toute installation de Home Assistant) et démarre après `frontend`.

## 0.4.0

### English

Corrections after real use of 0.3.

- HTTP probes: the answer is read in full, up to 1 MB. Before, a keyword or
  a JSON value beyond the first chunk received was not found (long, chunked
  or compressed answers).
- A long run within its `max_duration` is no longer counted late for the
  scheduled times that fall while it runs: the script stays "running". The
  first time due after its end is expected as usual. New header option
  `overlap: late` to keep the previous behaviour.
- `cronkeeper.adopt_entity` takes a list of `pairs` (source, target) and
  adopts them in one pass; the response details each pair (`ok`, or
  `refused` with the reason) and a refused pair does not stop the others.
  The statistics of all sources are read at once, from the recorder's cache
  first. Renaming entities never reloads the integration (now covered by a
  test).
- Forms of changes (probes, folders, options): tests now check that every
  field shows its current value and that saving without touching anything
  keeps the configuration.
- `timestamp` fields accept Unix seconds (number or text, `date +%s`),
  milliseconds above 10¹¹, and ISO times without time zone (Home Assistant's).
  `0`, `null` and an empty text mean "no value" and follow `missing`.
- Field option `name` (and `name.fr`, `name.en`…) for the displayed entity
  name, and header option `entity_names: short` for names without the script
  title. A name given in Home Assistant always wins. `header.py check` warns
  when two fields of a script get the same name.
- **Change**: with a `max_duration`, overlapping runs are now allowed by
  default (see above). Add `overlap: late` to a header for the 0.3 behaviour.

### Français

Corrections après une utilisation réelle de la 0.3.

- Sondes HTTP : la réponse est lue en entier, jusqu'à 1 Mo. Avant, un mot ou
  une valeur JSON situés au-delà du premier morceau reçu n'étaient pas
  trouvés (réponses longues, envoyées par morceaux ou compressées).
- Une exécution longue, dans sa durée maximale (`max_duration`), n'est plus
  comptée en retard pour les passages prévus qui tombent pendant qu'elle
  tourne : le script reste « en cours ». Le premier passage prévu après sa
  fin est attendu normalement. Nouvelle option d'en-tête `overlap: late` pour
  garder l'ancien comportement.
- `cronkeeper.adopt_entity` accepte une liste de paires `pairs` (source,
  cible) et les reprend en une passe ; la réponse détaille chaque paire
  (`ok`, ou `refused` avec la raison) et une paire refusée ne bloque pas les
  autres. Les statistiques de toutes les sources sont lues d'un coup, d'abord
  dans le cache de l'enregistreur. Renommer des entités ne recharge jamais
  l'intégration (désormais couvert par un test).
- Formulaires de modification (sondes, dossiers, options) : des tests
  vérifient que chaque champ affiche sa valeur actuelle et qu'enregistrer
  sans rien toucher garde la configuration.
- Les champs `timestamp` acceptent les secondes Unix (nombre ou texte,
  `date +%s`), les millisecondes au-delà de 10¹¹, et les heures ISO sans
  fuseau (celui de Home Assistant). `0`, `null` et un texte vide valent « pas
  de valeur » et suivent `missing`.
- Option de champ `name` (et `name.fr`, `name.en`…) pour le nom affiché de
  l'entité, et option d'en-tête `entity_names: short` pour des noms sans le
  titre du script. Un nom donné dans Home Assistant l'emporte toujours.
  `header.py check` avertit quand deux champs d'un script ont le même nom.
- **Changement** : avec un `max_duration`, les exécutions qui se chevauchent
  sont désormais autorisées par défaut (voir plus haut). Ajouter
  `overlap: late` à un en-tête pour le comportement de la 0.3.

## 0.3.0

### English

Rich result fields: a script calls only the Cronkeeper webhook, and every
sensor that depends on its report is declared in its header.

- `result.fields` may be repeated (one line per field) and takes options
  after `;`: `path` (nested value, `disks.nvme0.temp`, `items[0]`), `missing`
  (`keep`, `unknown`, `default`), `class`, `state`, `precision`, `scale`,
  `icon`, `attrs` (attributes read from the report, objects too), `object_id`
  (suggested entity id), `only_if` (condition), `from: received_at`, `on`
  (`run`, `data`, `both`).
- New `result.binary` header field: binary sensors (problem, connectivity,
  update…) read from a boolean or computed by a small, safe condition
  language (`when: disk.passed != true or disk.errors > 0`), without Jinja.
- New `data` webhook event (`ck_data` in bash, `job.data()` in Python): updates
  the fields only, without starting or ending a run, and without causing or
  clearing lateness.
- Every field keeps its last value and the time it was received (attribute
  `received_at`) across restarts. An unreadable value makes the sensor unknown
  and opens one repair per field.
- New action `cronkeeper.adopt_entity`: a Cronkeeper entity takes the entity
  id of a removed entity (such as a former template sensor), to keep its
  history and statistics; refused when units or statistic types differ, or
  when the old entity is still provided. The manual way is documented too.
- `header.py check --sample report.json` prints the values the fields take
  from an example report; the validator checks classes and units, conditions,
  paths and `object_id` uniqueness.
- **Change**: a field whose key is missing from a report now keeps its last
  value (it became unknown before). Add `missing: unknown` to a field to get
  the previous behaviour. Entities and entity ids of existing headers are
  unchanged.

### Français

Champs de résultat riches : un script n'appelle que le webhook de Cronkeeper,
et tous les capteurs qui dépendent de son rapport sont déclarés dans son
en-tête.

- `result.fields` peut se répéter (une ligne par champ) et prend des options
  après `;` : `path` (valeur imbriquée, `disks.nvme0.temp`, `items[0]`),
  `missing` (`keep`, `unknown`, `default`), `class`, `state`, `precision`,
  `scale`, `icon`, `attrs` (attributs lus dans le rapport, objets compris),
  `object_id` (identifiant d'entité suggéré), `only_if` (condition),
  `from: received_at`, `on` (`run`, `data`, `both`).
- Nouveau champ d'en-tête `result.binary` : des capteurs binaires (problème,
  connectivité, mise à jour…) lus depuis un booléen ou calculés par un petit
  langage de conditions sûr (`when: disk.passed != true or disk.errors > 0`),
  sans Jinja.
- Nouvel événement de webhook `data` (`ck_data` en bash, `job.data()` en
  Python) : il met à jour les champs seulement, sans début ni fin d'exécution,
  et sans créer ni effacer de retard.
- Chaque champ garde sa dernière valeur et son heure de réception (attribut
  `received_at`) au redémarrage. Une valeur illisible rend le capteur inconnu
  et ouvre une seule réparation par champ.
- Nouvelle action `cronkeeper.adopt_entity` : une entité Cronkeeper reprend
  l'identifiant d'une entité supprimée (par exemple un ancien capteur modèle),
  pour garder son historique et ses statistiques ; refusée si les unités ou
  les types de statistiques diffèrent, ou si l'ancienne entité est encore
  fournie. La marche à suivre manuelle est aussi documentée.
- `header.py check --sample rapport.json` affiche les valeurs que prennent les
  champs sur un rapport d'exemple ; le validateur vérifie les classes et
  unités, les conditions, les chemins et l'unicité des `object_id`.
- **Changement** : un champ dont la clé manque dans un rapport garde
  désormais sa dernière valeur (il devenait inconnu avant). Ajouter
  `missing: unknown` à un champ pour retrouver l'ancien comportement. Les
  entités et identifiants d'entité des en-têtes existants ne changent pas.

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
