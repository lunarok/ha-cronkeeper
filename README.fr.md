# Cronkeeper

*[English version](README.md)*

Cronkeeper — santé des tâches et des services, dans Home Assistant, sans
service externe à maintenir.

- **Scripts planifiés** : chaque script déclare quand il tourne dans un petit
  en-tête et signale son début, sa fin et son résultat à Home Assistant.
  Cronkeeper sait quand chaque script doit tourner et repère un script en
  retard, en échec, trop long ou disparu.
- **Capteurs tirés des rapports** : le rapport JSON d'un script devient des
  capteurs et des capteurs binaires déclarés dans le même en-tête (valeurs
  imbriquées, classes d'appareil, unités, conditions), sans capteur modèle à
  côté.
- **Services** : sites web, API, certificats, ports, pings et noms DNS
  vérifiés par Home Assistant lui-même à intervalle régulier (sondes actives).
- **Carte du tableau de bord** : tout d'un coup d'œil, avec une frise des
  exécutions sur 24 heures ou 7 jours, taux de réussite et durées moyennes,
  et la crontab de chaque dossier reconstituée d'après les en-têtes, prête à
  copier.
- **Pas de fausse alerte au redémarrage d'un hôte** : les exécutions prévues
  pendant son arrêt et juste après son démarrage sont excusées.
- **Une seule alerte par hôte muet** au lieu d'une par script, et un **signal
  de vie sortant** facultatif, pour qu'un service extérieur vous prévienne
  quand Home Assistant lui-même est arrêté.

![La carte Cronkeeper](docs/images/card-fr.png)

**Documentation : [guide d'utilisation](docs/fr/guide.md)** (format de
l'en-tête, bibliothèques d'appel bash et Python, sondes actives, entités, actions,
statistiques, carte, notifications, dépannage).

## Installation (HACS)

1. HACS > Intégrations > ⋮ > Dépôts personnalisés : ajouter ce dépôt comme
   *Intégration*.
2. Installer **Cronkeeper**, redémarrer Home Assistant.
3. Paramètres > Appareils et services > Ajouter une intégration > **Cronkeeper**.
4. Sur la page de l'intégration, ajouter un **dossier de scripts** (dans le
   dossier de configuration).

## Licence

GPL-3.0
