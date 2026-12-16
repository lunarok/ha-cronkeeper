# Guide d'utilisation de Cronkeeper

*[English version](../en/guide.md)*

Cronkeeper surveille vos scripts planifiés depuis Home Assistant, sans autre
service à faire tourner. Chaque script indique quand il tourne dans un petit
en-tête et signale ses exécutions à Home Assistant. Cronkeeper sait quand
chaque script doit tourner et vous prévient s'il est en retard, en échec, trop
long ou disparu.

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
| `max_duration` | non | Au-delà : « trop long » |
| `expect_success_within` | non | Une réussite est attendue au moins à cette fréquence (`7d`), même si la plupart des exécutions n'ont rien à faire |
| `result` | non | `none`, `json` ou `text` |
| `result.fields` | non | Champs du résultat JSON exposés en capteurs : `nom(type[: options][, unité])` ; types `number`, `integer`, `string`, `boolean`, `enum`, `list`, `timestamp` |
| `severity` | non | `critical`, `warning` (par défaut) ou `info` (jamais notifié) |
| `tags`, `owner`, `docs` | non | Regroupement, responsable, lien vers une procédure |

Un champ `status` de type `enum` décide de l'issue d'une exécution : `ok`,
`partial`, `failure`, et `skipped` pour une exécution sans rien à faire. Les
autres valeurs se rattachent avec `=` : `status(enum: ok|failure|no_disk=skipped)`.

Des gabarits bash, Python et PowerShell sont dans
[`templates/`](../../templates). Un en-tête invalide crée une **réparation**
qui cite le fichier et la ligne ; les autres scripts continuent de fonctionner.

### Vérifier les en-têtes avant de valider

`header.py` fonctionne seul (Python 3.13+, sans Home Assistant) :

```bash
python header.py check *.sh *.py
python header.py check --crontab /etc/crontab *.sh
crontab -l | python header.py check --crontab - --crontab-user root *.sh
```

Avec `--crontab`, chaque ligne `cron` d'un en-tête doit exister telle quelle
dans la vraie crontab : un horaire déplacé ou une ligne absente est une erreur.
Il s'intègre à un hook pre-commit du dépôt des scripts.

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
```

**Python** : copier [`client/cronkeeper.py`](../../client/cronkeeper.py) à côté des scripts.

```python
import cronkeeper

with cronkeeper.run() as job:  # l'échec est signalé si une exception s'échappe
    job.log("dump terminé")
    job.result = {"status": "ok", "size": 12.5}
```

Les appels durent 5 s au plus, sont retentés deux fois et n'arrêtent jamais le
script.

**Webhook brut** : `POST /api/webhook/cronkeeper_<id>` avec l'en-tête
`X-Cronkeeper-Token: <secret>` (ou `?token=<secret>`). L'événement est
`?event=` ou le champ `event` : `start`, `ok` (par défaut), `fail`, `log`.
Champs facultatifs : `exit_code`, `duration` (s), `message`, `run_id`,
`result`. Toute autre clé JSON fait partie du résultat : un script qui envoie
déjà son propre rapport JSON fonctionne en changeant seulement son URL.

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

## Entités, actions et événements

Par script, sur l'appareil de son hôte (ou de son dossier) : **état** (avec
raison, ligne cron, dernier message, journal, prochaine exécution… en
attributs), **problème**, **dernière exécution**, **dernière réussite**,
**prochaine exécution**, **durée**, un capteur par champ de `result.fields`, et
un interrupteur **surveillance**. Sur l'appareil Cronkeeper : **problèmes**
(nombre, liste en attribut), **scripts en retard**, **tout va bien**, et
l'interrupteur **notifications**.

| Action | Effet |
|---|---|
| `cronkeeper.get_report` | Renvoie l'état de tout (ou d'un `tag` / `host`) et un `text` prêt pour un résumé |
| `cronkeeper.pause` | Met des scripts en pause (cible : n'importe laquelle de leurs entités), avec une `duration` facultative |
| `cronkeeper.resume` | Reprend la surveillance ; les exécutions manquées pendant la pause ne sont pas reprochées |
| `cronkeeper.acknowledge` | Marque le problème en cours comme vu : plus de rappel jusqu'au retour à la normale |
| `cronkeeper.reload_repository` | Relit les dossiers tout de suite |

```yaml
- action: cronkeeper.get_report
  data:
    tag: backup
  response_variable: report
- action: notify.mobile_app_telephone
  data:
    message: "{{ report.text }}"
```

Événements : `cronkeeper_status_changed` (`id`, `old_status`, `new_status`,
`reason`, `severity`, `host`) et `cronkeeper_run_finished` (`id`, `outcome`,
`duration`, `exit_code`, `message`, `result`).

## Notifications

Page de l'intégration > **Configurer** : choisir **votre propre script**
(conseillé : il peut envoyer vers Telegram, l'application mobile…) ou une
action `notify`. Le script est appelé avec les champs `title`, `message`,
`tag`, `link`, `clear` et `actions` ; renommez-les dans les options si votre
script utilise d'autres noms.

- Un message quand des scripts passent en problème (regroupés sur 30 s), un au
  retour à la normale (facultatif).
- Rappel facultatif toutes les N heures tant qu'un problème n'a pas reçu
  d'accusé de réception.
- Rien pour `severity: info`, les scripts en pause ou retirés, ni tant que
  l'interrupteur **Notifications** est éteint (pratique pendant la période en
  parallèle avec l'ancien dispositif).
- Les messages de problème portent un bouton **Accuser réception** (action de
  l'application mobile `CRONKEEPER_ACK_<id>`).

## Surveiller la surveillance

Tout tourne dans Home Assistant : si Home Assistant ou son hôte tombe,
personne n'est prévenu. Pour cela, ajoutez une automatisation qui appelle un
service externe gratuit de signal de vie (par exemple un contrôle
healthchecks.io) toutes les quelques minutes : quand les appels s'arrêtent, il
vous alerte.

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

## Dépannage

- **Un script reste « Jamais vu »** : vérifier le secret (Home Assistant
  journalise « Refused a signal »), l'URL, et que l'hôte est sur le réseau
  local (ou désactiver « Réseau local uniquement » pour ce dossier).
- **« En retard » juste après un changement d'horaire** : le dossier est relu
  toutes les heures ; lancer `cronkeeper.reload_repository`.
- **Pas d'entité pour un script** : regarder Paramètres > Réparations pour un
  problème d'en-tête.
- **Diagnostics** : page de l'intégration > ⋮ > Télécharger les diagnostics
  (secrets masqués).
