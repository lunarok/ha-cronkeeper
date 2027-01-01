# Guide d'utilisation de Cronkeeper

*[English version](../en/guide.md)*

Cronkeeper surveille vos scripts planifiés depuis Home Assistant, sans autre
service à faire tourner. Chaque script indique quand il tourne dans un petit
en-tête et signale ses exécutions à Home Assistant. Cronkeeper sait quand
chaque script doit tourner et vous prévient s'il est en retard, en échec, trop
long ou disparu. Il vérifie aussi lui-même vos services (sites web,
certificats, ports, pings, noms DNS) avec des sondes actives.

## Fonctionnement

1. Vos scripts sont dans un dossier lisible par Home Assistant (dans son
   dossier de configuration), tenu à jour comme vous voulez : `git pull`,
   rsync, partage réseau.
2. Chaque script commence par un **en-tête Cronkeeper** : son identifiant, son
   titre et la ligne crontab qui le lance.
3. Quand il tourne, le script appelle son **webhook** : début, puis réussite ou
   échec, avec un résultat facultatif. Les bibliothèques d'appel le font en une
   ligne.
4. Cronkeeper calcule la prochaine échéance de chaque script depuis sa ligne
   cron et affiche états, entités, réparations et notifications.

## Installation

1. HACS > Intégrations > ⋮ > Dépôts personnalisés : ajouter
   `https://github.com/lunarok/ha-cronkeeper` comme *Intégration*.
2. Installer **Cronkeeper** et redémarrer Home Assistant.
3. Paramètres > Appareils et services > Ajouter une intégration > **Cronkeeper**.
4. Sur la page de l'intégration, **Ajouter un dossier de scripts** :

| Réglage | Sens |
|---|---|
| Dossier | Relatif au dossier de configuration (`scripts/cron`) ou absolu à l'intérieur |
| Fichiers à lire | Motifs, par défaut `*.sh, *.py` ; sous-dossiers lus, dossiers cachés ignorés |
| Relire le dossier toutes les | Par défaut 60 min ; l'action `cronkeeper.reload_repository` relit tout de suite |
| Secret du webhook | Généré ; les scripts l'envoient, à garder hors des scripts eux-mêmes |
| Réseau local uniquement | Activé par défaut : les signaux venant d'ailleurs sont refusés |

## L'en-tête des scripts

L'en-tête est un bloc de commentaires dans les 50 premières lignes. Tout
préfixe de commentaire convient (`#`, `//`, `--`, `;`, `REM`) : il est repris
de la ligne d'ouverture.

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

| Champ | Obligatoire | Sens |
|---|---|---|
| `id` | oui | Minuscules, chiffres, tirets ; unique ; sert dans l'URL du webhook |
| `title`, `title.fr` | oui (`title`) | Nom affiché ; `.fr` (ou toute langue) quand Home Assistant l'utilise |
| `description`, `expected` (`.fr`) | non | Ce que fait le script, à quoi ressemble une bonne exécution |
| `cron` | oui, sauf `schedule` | La ligne crontab complète, utilisateur compris (format `/etc/crontab`) ; `@daily`, `@hourly`, `@reboot` acceptés ; à répéter pour plusieurs horaires |
| `schedule` | non | À la place de `cron` : `every 10m` (timer systemd…) ou `manual` |
| `host` | non | Hôte où il tourne : un appareil par hôte |
| `timezone` | non | Fuseau de la ligne cron ; par défaut celui de Home Assistant |
| `grace` | non | Délai avant « en retard » ; par défaut 10 % de la période, entre 2 min et 1 h |
| `max_duration` | non | Au-delà : « trop long ». Jusque-là, une exécution en cours reste « en cours », même quand ses passages prévus suivants tombent (voir `overlap`) |
| `overlap` | non | Exécutions qui se chevauchent : `allow` (autorisées, par défaut) ou `late` (comptées en retard). Avec `allow` et un `max_duration`, les passages prévus pendant une exécution ne sont pas comptés manqués (ils s'arrêtent d'ordinaire sur son verrou) ; le premier passage prévu après sa fin est attendu normalement. `late` : comportement de la 0.3, un passage manqué met le script en retard |
| `entity_names` | non | Noms des entités : `full` (complets, par défaut) ou `short` (courts, sans le titre du script ; l'appareil, l'hôte, reste affiché par Home Assistant) |
| `expect_success_within` | non | Une réussite est attendue au moins à cette fréquence (`7d`), même si la plupart des exécutions n'ont rien à faire |
| `result` | non | `none`, `json` ou `text` |
| `result.fields` | non | Champs du résultat JSON exposés en capteurs : `nom(type[: options][, unité][; option: valeur…])` ; types `number`, `integer`, `string`, `boolean`, `enum`, `list`, `timestamp` ; répéter la ligne pour d'autres champs |
| `result.binary` | non | Capteurs binaires calculés à partir du résultat JSON : `nom(classe; path: … ou when: …)` ; voir plus bas |
| `severity` | non | `critical`, `warning` (par défaut) ou `info` (jamais notifié) |
| `tags`, `owner`, `docs` | non | Regroupement, responsable, lien vers une procédure |

Un champ `status` de type `enum` décide de l'issue d'une exécution : `ok`,
`partial`, `failure`, et `skipped` pour une exécution sans rien à faire. Les
autres valeurs se rattachent avec `=` : `status(enum: ok|failure|no_disk=skipped)`.

Des gabarits bash, Python et PowerShell sont dans
[`templates/`](../../templates). Un en-tête invalide crée une **réparation**
qui cite le fichier et la ligne ; les autres scripts continuent de fonctionner.

### Champs de résultat riches

`result.fields` et `result.binary` peuvent se répéter, une ligne par champ,
pour garder des en-têtes lisibles. Les options suivent le type et l'unité,
après `;` :

```bash
# result: json
# result.fields: nvme_temp(number, °C; path: disks.nvme0.temp; class: temperature; precision: 0)
# result.fields: nvme_wear(number, %; path: disks.nvme0.used; icon: mdi:harddisk; attrs: disks.nvme0)
# result.fields: nvme_hours(number, h; path: disks.nvme0.hours; class: duration; state: total_increasing)
# result.fields: last_success(timestamp; from: received_at; only_if: status == "ok")
# result.binary: nvme_problem(problem; when: disks.nvme0.passed != true or disks.nvme0.errors > 0)
# result.binary: reboot_required(update; path: reboot_required)
```

| Option | Exemple | Effet |
|---|---|---|
| `path` | `disks.nvme0.temp`, `items[0].name` | Où se trouve la valeur dans le rapport ; par défaut le nom du champ |
| `missing` | `keep`, `unknown`, `default` | Valeur absente (ou `null`) d'un rapport : garder la dernière (par défaut), inconnu, ou `default` |
| `default` | `0` | Valeur prise en cas d'absence (implique `missing: default`) |
| `class` | `temperature`, `data_size`, `duration`, `timestamp`, `date` | Classe d'appareil de Home Assistant ; l'unité doit lui convenir |
| `state` | `measurement`, `total`, `total_increasing`, `none` | Classe d'état ; `measurement` par défaut pour les nombres |
| `precision` | `1` | Précision d'affichage suggérée |
| `scale` | `0.001` | Multiplicateur appliqué d'abord (Wh vers kWh, octets vers Mo) |
| `icon` | `mdi:harddisk` | Icône |
| `attrs` | `disks.nvme0, model=info.model` | Attributs lus dans le rapport (objets compris, 4 Ko chacun au plus) ; `nom=chemin` pour en nommer un |
| `object_id` | `nvme_temperature` | Identifiant d'entité suggéré à la création |
| `only_if` | `status == "ok"` | Seuls les rapports où la condition est vraie mettent le champ à jour |
| `from` | `received_at` | La valeur est l'heure de réception du rapport (champ `timestamp`) |
| `on` | `run`, `data`, `both` | Rapports qui mettent le champ à jour (`both` par défaut) |
| `when` | `a.passed != true or a.errors > 0` | `result.binary` seulement : allumé quand la condition est vraie |
| `name`, `name.fr` | `Température du NVMe` | Nom affiché de l'entité ; `name.<langue>` quand Home Assistant utilise cette langue. Sans lui : l'identifiant du champ, `_` en espaces. Sans `,` `;` `(` `)` |

Un nom modifié dans Home Assistant (paramètres de l'entité) l'emporte toujours
sur `name`. `python header.py check` avertit quand deux champs d'un script
auraient le même nom.

Un champ `timestamp` accepte une heure ISO 8601 (sans fuseau : celui de Home
Assistant), ou des secondes Unix en nombre ou en texte (`date +%s` ; au-delà
de 10¹¹, des millisecondes : `date +%s%3N`). `0`, `null` et un texte vide
valent « pas de valeur » et suivent `missing`.

`result.binary` crée des **capteurs binaires**. La partie avant le premier `;`
est la classe d'appareil (`problem`, `connectivity`, `update`… ou rien). La
valeur est un booléen lu avec `path` (`true`, `1`, `"on"`, `"yes"`), ou une
condition `when`. Les conditions sont un petit langage sûr, sans Jinja :
chemins, comparaisons `== != > >= < <=`, `and`, `or`, `not`, nombres, textes
entre guillemets, `true`, `false`, `null` ; `and` passe avant `or`. Un chemin
absent du rapport vaut `null` ; quand aucun chemin de la condition n'est dans
le rapport, le capteur binaire suit `missing`.

Chaque champ garde sa dernière valeur et son heure de réception (attribut
**reçu le**) au redémarrage. Une valeur illisible (du texte dans un `number`)
rend le capteur inconnu et ouvre une réparation pour ce champ, qui disparaît à
la valeur valide suivante.

### Vérifier les en-têtes avant de valider

`header.py` fonctionne seul (Python 3.13+, sans Home Assistant) :

```bash
python header.py check *.sh *.py
python header.py check --crontab /etc/crontab *.sh
crontab -l | python header.py check --crontab - --crontab-user root *.sh
python header.py check --sample rapport.json disk-health.sh
```

Avec `--crontab`, chaque ligne `cron` d'un en-tête doit exister telle quelle
dans la vraie crontab : un horaire déplacé ou une ligne absente est une erreur.
Il s'intègre à un hook pre-commit du dépôt des scripts. Avec `--sample`, les
champs de résultat sont lus dans un rapport d'exemple et leurs valeurs
affichées (`--event data` pour un rapport « données seules ») : un en-tête se
teste sans Home Assistant. Classes et unités, conditions, chemins et
`object_id` unique parmi les fichiers sont aussi vérifiés.

## Signaler les exécutions depuis un script

Écrire `/etc/cronkeeper.conf` sur l'hôte (lisible seulement par les
utilisateurs qui lancent les scripts) :

```ini
CRONKEEPER_URL=http://192.0.2.10:8123
CRONKEEPER_TOKEN=le-secret-du-webhook-du-dossier
```

**bash** : copier [`client/cronkeeper.sh`](../../client/cronkeeper.sh) sur l'hôte.

```bash
. /usr/local/lib/cronkeeper.sh
ck_start
ck_trap                      # ok ou échec selon le code de sortie, automatiquement
ck_log "dump terminé"
# ou explicitement : ck_ok "3 copies" '{"status": "ok", "size": 12.5}'
#                    ck_fail "disque plein" 1
ck_data '{"disks": {"sda": {"temp": 38}}}'   # champs seuls, à tout moment
```

**Python** : copier [`client/cronkeeper.py`](../../client/cronkeeper.py) à côté des scripts.

```python
import cronkeeper

with cronkeeper.run() as job:  # l'échec est signalé si une exception s'échappe
    job.log("dump terminé")
    job.data({"disks": {"sda": {"temp": 38}}})  # champs seuls, à tout moment
    job.result = {"status": "ok", "size": 12.5}
```

Les appels durent 5 s au plus, sont retentés deux fois et n'arrêtent jamais le
script.

**Webhook brut** : `POST /api/webhook/cronkeeper_<id>` avec l'en-tête
`X-Cronkeeper-Token: <secret>` (ou `?token=<secret>`). L'événement est
`?event=` ou le champ `event` : `start`, `ok` (par défaut), `fail`, `log`,
`data`.
Champs facultatifs : `exit_code`, `duration` (s), `message`, `run_id`,
`result`. Toute autre clé JSON fait partie du résultat : un script qui envoie
déjà son propre rapport JSON fonctionne en changeant seulement son URL.

Un rapport `data` met à jour seulement les champs de résultat et les capteurs
binaires : ni début, ni fin, et il ne crée ni n'efface de retard. Il convient
à un script qui publie une mesure plus souvent qu'il ne s'exécute vraiment, ou
à une deuxième famille de mesures du même script.

## États

| État | Quand |
|---|---|
| OK | La dernière exécution a réussi (ou n'avait rien à faire) |
| En cours | Démarré, pas encore terminé |
| En retard | Aucun signal après une échéance et le délai de grâce, ou pas de réussite dans `expect_success_within` |
| En échec | `fail`, code de sortie non nul ou statut `failure`, jusqu'à la prochaine réussite |
| Partiel | Statut `partial` |
| Trop long | En cours, ou terminé, au-delà de `max_duration` |
| En pause | Surveillance en pause |
| Retiré | Plus dans son dossier : confirmer dans la réparation pour supprimer ses entités |
| Jamais vu | Aucun signal encore, et aucune exécution manquée depuis qu'il est surveillé |

Un redémarrage de Home Assistant ne crée pas de fausse alerte : les états sont
conservés et seules les heures sont comparées.

### Hôtes muets

Quand au moins deux scripts du même `host` ont manqué une exécution, et
qu'aucun script de cet hôte n'a rien envoyé depuis l'heure prévue de la
première, l'hôte lui-même (ou son réseau) est probablement en panne. Cronkeeper
envoie alors **un seul** message pour l'hôte au lieu d'un par script, allume le
capteur binaire **muet** de l'hôte, et prévient de nouveau quand un script de
l'hôte se signale. Un seul script en retard sur un hôte reste un problème de
script.

### Redémarrage de l'hôte

Quand l'hôte des scripts redémarre, les exécutions prévues pendant son arrêt et
juste après son démarrage ne peuvent pas avoir lieu : cron n'est pas encore
lancé. Cronkeeper les excuse : ni en retard, ni manquées dans les statistiques.
Chaque script est de nouveau attendu à partir de sa première échéance après le
**délai après le démarrage de l'hôte** (`startup_grace`, page de l'intégration >
**Configurer**, 10 min par défaut, de 0 à 60). Un script qui ne reprend pas est
signalé à ce moment-là.

Cronkeeper sait qu'un hôte a redémarré :

- au mieux, par l'heure de démarrage qu'un de ses scripts envoie dans un champ
  de classe `uptime`, par exemple un script lancé par `@reboot` :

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
sleep 60   # le réseau, et Home Assistant s'il tourne sur le même hôte
ck_ok "" "{\"boot\": $(awk '/^btime/ {print $2}' /proc/stat)}"
```

- à défaut, par le premier signal après un silence complet : aucun script de
  l'hôte ne s'est signalé pendant environ deux fois la plus courte période de
  ses scripts, et au moins deux d'entre eux ont manqué une exécution. Avec un
  seul script, rien ne distingue un redémarrage d'un script arrêté : seule
  l'heure de démarrage excuse un arrêt long.

L'hôte est le `host` de l'en-tête ; les scripts sans `host` comptent comme un
même hôte.

Tant qu'aucun script d'un hôte ne se signale, personne ne sait encore s'il
redémarre. Les retards sont alors retenus pendant ce même délai, compté depuis
la première exécution manquée, avant de juger les scripts un par un. Un script
qui est le seul à tourner souvent sur son hôte est donc signalé en retard
jusqu'à `startup_grace` plus tard que sans cette option. Avec `startup_grace` à
0, rien n'est excusé et rien n'est retenu.

Tant qu'une exécution est excusée, le capteur d'état du script porte les
attributs `excused_until` et `excused_reason` (`host_down` ou `host_startup`).
Chaque redémarrage donne une ligne dans le journal et un événement
`cronkeeper_host_restarted`. Les diagnostics listent les redémarrages connus de
chaque hôte, avec leur source (`uptime` ou `silence`).

## Sondes actives

Les sondes sont vérifiées par Home Assistant lui-même, à intervalle régulier.
Ajoutez-en une depuis la page de l'intégration (**Ajouter une sonde**), ou
listez-les dans un fichier `cronkeeper.yaml` à la racine d'un dossier de
scripts (lu avec le dossier ; voir `templates/cronkeeper.yaml`). Pour un même
`id`, la sonde ajoutée depuis la page de l'intégration l'emporte sur le
fichier.

| Type | Vérifie | Mesures |
|---|---|---|
| `http` | Code de statut (`expected_status`, par défaut `200-399`), `keyword` présent, `keyword_absent` absent, `json_path` égal à `json_value`, `max_response_time` | Temps de réponse |
| `tls` | Certificat valide, pour ce nom, n'expirant pas dans les `days` jours (14 par défaut) | Jours restants |
| `tcp` | Le `port` accepte les connexions | Temps de connexion |
| `icmp` | L'hôte répond aux pings (`count`, 3 par défaut) | Aller-retour, pertes |
| `dns` | Le nom se résout (`record_type`, `A` par défaut), vers `expected` s'il est donné, via `nameserver` s'il est donné | Temps de résolution |

Chaque sonde a un `id` (lettres minuscules, chiffres, tirets), un `type`, une
cible `target` (l'URL pour `http`, sinon un nom d'hôte ou une adresse) et un
`title` facultatif (`title.fr`…). Les sondes HTTP acceptent aussi `method`
(`GET` ou `HEAD`), `follow_redirects` et `verify_ssl` (activés par défaut).

Réglages communs à tous les types :

| Réglage | Sens |
|---|---|
| `interval` | Secondes entre deux vérifications, 300 par défaut, 30 au minimum ; les vérifications sont étalées dans le temps |
| `timeout` | Secondes, 10 par défaut |
| `failures` | Vérifications ratées d'affilée avant la panne, 2 par défaut |
| `successes` | Vérifications réussies d'affilée avant le retour, 1 par défaut |
| `severity` | `critical`, `warning` (par défaut) ou `info` (pas de notification) |
| `group` | Appareil de la sonde ; le nom d'un `host` de scripts la range avec ses scripts. Par défaut : l'hôte vérifié |
| `tags`, `docs` | Pour `get_report` et `check_now` ; un lien joint aux notifications |
| `maintenance` | Fenêtre quotidienne comme `02:00-03:00` (heure de Home Assistant) sans vérification |
| `headers` | HTTP seulement, `Nom: valeur` ; masqués dans les diagnostics (préférez la page de l'intégration pour les secrets) |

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

Une sonde invalide dans le fichier crée une réparation et garde ses anciens
réglages ; un fichier illisible garde toutes les sondes telles quelles. Une
sonde retirée du fichier est supprimée avec ses entités.

## Entités, actions et événements

Par script, sur l'appareil de son hôte (ou de son dossier) : **état** (avec
raison, ligne cron, dernier message, journal, prochaine exécution… en
attributs), **problème**, **dernière exécution**, **dernière réussite**,
**prochaine exécution**, **durée**, **taux de réussite**, **durée moyenne**
(voir [Statistiques](#statistiques)), un capteur par champ de `result.fields`, un
capteur binaire par champ de `result.binary`, et un interrupteur
**surveillance**. Sur l'appareil Cronkeeper : **problèmes**
(nombre, liste en attribut), **scripts en retard**, **sondes en panne**,
**tout va bien**, l'interrupteur **notifications** et, s'il est réglé, le
**signal de vie**. Par hôte : un capteur binaire **muet**.

Par sonde, sur l'appareil de son groupe : **état** (OK, en panne, en pause,
jamais vérifiée ; avec raison, détail de la dernière vérification, dernière
réussite… en attributs), **problème**, **disponibilité**, **temps de réponse**
et **temps de réponse moyen** (ou **jours avant
expiration du certificat** pour `tls`), **pertes** pour `icmp`, un
interrupteur **surveillance** et un bouton **vérifier**.

| Action | Effet |
|---|---|
| `cronkeeper.get_report` | Renvoie l'état de tout (ou d'un `tag` / `host`) et un `text` prêt pour un résumé |
| `cronkeeper.pause` | Met des scripts et des sondes en pause (cible : n'importe laquelle de leurs entités, ou un appareil : tout un hôte), avec une `duration` facultative |
| `cronkeeper.resume` | Reprend la surveillance ; les exécutions manquées pendant la pause ne sont pas reprochées |
| `cronkeeper.acknowledge` | Marque le problème en cours comme vu : plus de rappel jusqu'au retour à la normale |
| `cronkeeper.check_now` | Vérifie des sondes tout de suite : celles ciblées, sinon celles avec le `tag`, sinon toutes |
| `cronkeeper.reload_repository` | Relit les dossiers tout de suite |
| `cronkeeper.get_crontab` | Renvoie les lignes cron d'un dossier (`folder`, ou de tous), groupées par hôte, en présentation (`layout`) `system` ou `user` (voir [Crontab d'un dossier](#crontab-dun-dossier)) |
| `cronkeeper.adopt_entity` | Donne à une entité Cronkeeper (`target`) l'identifiant d'une entité supprimée (`source`), pour garder son historique et ses statistiques |

```yaml
- action: cronkeeper.get_report
  data:
    tag: backup
  response_variable: report
- action: notify.mobile_app_telephone
  data:
    message: "{{ report.text }}"
```

Événements : `cronkeeper_status_changed` (`id`, `kind` `script` ou `probe`,
`old_status`, `new_status`, `reason`, `severity`, `host`),
`cronkeeper_run_finished` (`id`, `outcome`, `duration`, `exit_code`,
`message`, `result`), `cronkeeper_host_status_changed` (`host`, `silent`,
`late`) et `cronkeeper_host_restarted` (`host`, `started`, `down_since`,
`excused_until`, `source` `uptime` ou `silence`).

## Statistiques

Cronkeeper garde les exécutions de chaque script et les vérifications de
chaque sonde, et les cumule par jour pendant 90 jours. Quatre capteurs donnent
les chiffres des 30 derniers jours (les 7 derniers jours sont en attributs) :

| Capteur | Pour | Signification |
|---|---|---|
| Taux de réussite (%) | scripts | Exécutions réussies parmi celles qui comptent : réussies, partielles, en échec et **manquées** |
| Durée moyenne (s) | scripts | Durée moyenne des exécutions, avec la plus longue en attribut |
| Disponibilité (%) | sondes | Vérifications réussies parmi toutes les vérifications |
| Temps de réponse moyen (ms) | sondes | Temps de réponse moyen des vérifications (pas pour `tls`) |

- Une **exécution manquée** est une échéance sans aucun signal. Tant qu'un
  script est en retard, chaque échéance qui passe compte pour une exécution
  manquée, et le compte s'arrête quand il se manifeste à nouveau. Les
  exécutions dont le `status` signifie « rien à faire » (`skipped`, le disque
  USB absent) ne comptent ni pour ni contre lui, pas plus que celles qu'excuse
  un [redémarrage de l'hôte](#redémarrage-de-lhôte).
- Les jours sont ceux du fuseau horaire de Home Assistant. Les statistiques
  commencent avec la version 1.0 : les premiers jours reposent sur peu
  d'exécutions (attribut `since`).
- Ces capteurs ont une classe d'état : Home Assistant garde leurs statistiques
  longues, pour une carte graphique de statistiques sur plusieurs mois.
- Les périodes de retard et de panne sont gardées 7 jours, pour la carte.

## Carte du tableau de bord

L'intégration apporte sa propre carte, chargée sur tous les tableaux de bord :
aucune ressource à ajouter. Modifier un tableau de bord > **Ajouter une
carte** > **Cronkeeper** ; l'éditeur visuel règle toutes les options.

![La carte Cronkeeper](../images/card-fr.png)

```yaml
type: custom:cronkeeper-card
title: Tâches planifiées
group_by: host
period: 24h
problems_only: false
```

| Option | Par défaut | Signification |
|---|---|---|
| `title` | « Tâches planifiées » | Titre de la carte (vide : pas de titre) |
| `entry` | la seule | Entrée Cronkeeper à afficher |
| `group_by` | `host` | `host` (hôte), `tag` (étiquette), `folder` (dossier) ou `none` (aucun) |
| `period` | `24h` | Frise sur `24h` ou `7d` (aussi modifiable sur la carte) |
| `problems_only` | `false` | N'afficher au départ que les problèmes (modifiable sur la carte) |
| `show_probes` | `true` | Afficher aussi les sondes actives |
| `show_timeline` | `true` | Afficher la frise de chaque script et sonde |
| `show_stats` | `true` | Afficher le taux de réussite, la durée moyenne et les exécutions manquées |

- Une ligne par script ou sonde : pastille et badge d'état, dernière
  exécution, prochaine, statistiques. Les problèmes passent en tête de chaque
  groupe. Un clic ouvre le détail de son capteur d'état (attributs,
  historique, interrupteur de surveillance).
- La **frise** montre chaque exécution par une barre aussi longue que
  l'exécution, verte pour une réussite, orange pour une exécution partielle,
  rouge pour un échec, grise pour « rien à faire », bleue pour une exécution en
  cours. Les retards sont hachurés en orange, les pannes d'une sonde hachurées
  en rouge. Le survol d'une barre donne son heure et sa durée ; le survol d'un
  titre donne la description et le résultat attendu.
- La carte suit le thème de Home Assistant (clair et sombre) et sa langue
  (anglais ou français). Elle redemande ses données à Home Assistant quand un
  état change, et au moins toutes les 5 minutes.

### Crontab d'un dossier

Chaque script déclare ses propres lignes cron ; le bouton **Crontab** de la
carte rassemble celles d'un dossier en un seul texte, groupé par hôte, prêt à
comparer avec `crontab -l` ou à coller sur l'hôte. Avec `group_by: folder`,
chaque dossier a son propre bouton.

![La crontab d'un dossier](../images/crontab-fr.png)

- Présentation **Système** : le format de `/etc/crontab` et `/etc/cron.d`,
  avec la colonne utilisateur, exactement comme dans les en-têtes.
- Présentation **Utilisateur** : le format de `crontab -e`, sans la colonne
  utilisateur, un bloc par utilisateur.
- Les scripts sans ligne cron (`schedule: every …` ou `manual`) apparaissent
  en commentaire. **Copier** met le texte dans le presse-papiers (il faut pour
  cela que Home Assistant soit servi en HTTPS ; sinon le texte est
  sélectionné).

Le même texte vient de l'action `cronkeeper.get_crontab`, par exemple pour
l'écrire dans un fichier ou le comparer dans une automatisation :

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

Page de l'intégration > **Configurer** : choisir **votre propre script**
(conseillé : il peut envoyer vers Telegram, l'application mobile…) ou une
action `notify`. Le script est appelé avec les champs `title`, `message`,
`tag`, `link`, `clear` et `actions` ; renommez-les dans les options si votre
script utilise d'autres noms.

- Un message quand des scripts ou des sondes passent en problème (regroupés
  sur 30 s), un au retour à la normale (facultatif). Un hôte muet reçoit un
  seul message pour tous ses scripts en retard.
- Rappel facultatif toutes les N heures tant qu'un problème n'a pas reçu
  d'accusé de réception.
- Rien pour `severity: info`, les scripts en pause ou retirés, ni tant que
  l'interrupteur **Notifications** est éteint (pratique pendant la période en
  parallèle avec l'ancien dispositif).
- Les messages de problème portent un bouton **Accuser réception** (action de
  l'application mobile `CRONKEEPER_ACK_<id>`, `CRONKEEPER_ACK_probe:<id>` pour
  une sonde, `CRONKEEPER_ACK_host:<hôte>` pour un hôte muet).

## Surveiller la surveillance

Tout tourne dans Home Assistant : si Home Assistant ou son hôte tombe,
personne n'est prévenu. Pour cela, créez un contrôle sur un service externe
gratuit de signal de vie (par exemple healthchecks.io), puis collez son URL de
ping dans les options de l'intégration (**URL du signal de vie**, envoyée
toutes les 5 minutes par défaut). Quand les appels s'arrêtent, ce service vous
alerte. Le capteur binaire **signal de vie** montre si les appels passent ;
l'URL reste secrète (ni dans les entités ni dans les diagnostics).

## Migrer depuis des automatisations écrites à la main

1. Ajouter l'en-tête à chaque script et le vérifier avec `header.py check --crontab`.
2. Ajouter `ck_start` / `ck_trap` (ou garder votre rapport JSON et l'envoyer
   aussi au webhook Cronkeeper).
3. Éteindre l'interrupteur **Notifications** et faire tourner les deux
   dispositifs en parallèle une à deux semaines ; comparer les états avec vos
   automatisations actuelles.
4. Configurer les notifications, rallumer l'interrupteur, puis retirer les
   anciennes automatisations « rapport manquant » et de relais ; utiliser
   `cronkeeper.get_report` dans vos résumés.

### Garder l'historique d'un capteur modèle

Un capteur modèle alimenté par webhook est remplacé par un champ de résultat.
L'historique et les statistiques suivent l'identifiant d'entité : le nouveau
capteur peut donc reprendre l'identifiant de l'ancien.

1. Retirer le capteur modèle de la configuration YAML et recharger les
   modèles.
2. Appeler `cronkeeper.adopt_entity` avec `source` (l'ancien identifiant) et
   `target` (le capteur Cronkeeper). L'action vérifie que l'ancienne entité
   n'est plus fournie, et que son unité et son type de statistiques
   correspondent ; puis elle retire l'ancienne entité du registre et renomme
   le capteur Cronkeeper.

```yaml
action: cronkeeper.adopt_entity
data:
  source: sensor.nvme_temperature
  target: sensor.backup_host_disk_health_nvme_temp
```

Plusieurs à la fois, en une passe, avec le détail de chaque paire dans la
réponse (`ok`, ou `refused` avec la raison) ; une paire refusée ne bloque pas
les autres :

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

À la main, c'est pareil : supprimer l'ancienne entité (**Paramètres >
Entités**), puis donner son identifiant au capteur Cronkeeper. Un capteur
modèle sans `unique_id` n'est pas dans le registre : le retirer du YAML suffit,
et `object_id: nvme_temperature` dans l'en-tête donne son identifiant au
nouveau capteur à sa création.

## Dépannage

- **Un script reste « Jamais vu »** : vérifier le secret (Home Assistant
  journalise « Refused a signal »), l'URL, et que l'hôte est sur le réseau
  local (ou désactiver « Réseau local uniquement » pour ce dossier).
- **« En retard » juste après un changement d'horaire** : le dossier est relu
  toutes les heures ; lancer `cronkeeper.reload_repository`.
- **Pas d'entité pour un script** : regarder Paramètres > Réparations pour un
  problème d'en-tête.
- **Une sonde ping indique « Pings non autorisés sur ce système »** : Home
  Assistant ne peut pas y envoyer d'ICMP sans privilèges ; utilisez plutôt une
  sonde `tcp`.
- **La carte n'apparaît pas dans le choix des cartes** : recharger la page
  sans le cache du navigateur (Ctrl+Maj+R, ou vider le cache de l'application
  mobile).
- **Diagnostics** : page de l'intégration > ⋮ > Télécharger les diagnostics
  (secrets masqués).
