# Cronkeeper

*[English version](README.md)*

Cronkeeper — santé des tâches et des services, dans Home Assistant, sans
service externe à maintenir.

- **Scripts planifiés** : chaque script déclare quand il tourne dans un petit
  en-tête et signale son début, sa fin et son résultat à Home Assistant.
  Cronkeeper sait quand chaque script doit tourner et repère un script en
  retard, en échec, trop long ou disparu.
- **Services** (prévu en 0.2) : sites web, API, ports et certificats vérifiés
  à intervalle régulier.

**Documentation : [guide d'utilisation](docs/fr/guide.md)** (format de
l'en-tête, bibliothèques d'appel bash et Python, entités, actions,
notifications, dépannage).

## Installation (HACS)

1. HACS > Intégrations > ⋮ > Dépôts personnalisés : ajouter ce dépôt comme
   *Intégration*.
2. Installer **Cronkeeper**, redémarrer Home Assistant.
3. Paramètres > Appareils et services > Ajouter une intégration > **Cronkeeper**.
4. Sur la page de l'intégration, ajouter un **dossier de scripts** (dans le
   dossier de configuration).

## Licence

GPL-3.0
