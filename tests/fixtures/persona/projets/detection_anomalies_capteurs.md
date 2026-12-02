# Détection d'anomalies sur des capteurs industriels

**Cadre** : stage de fin d'études, 6 mois (mars à août 2026), dans une PME fictive de
maintenance industrielle, « Atelier Fictif SAS ».
**Rôle** : seule data scientist du projet, encadrée par le responsable technique.

## Ce qui a été fait

- Nettoyage de 18 mois de mesures de vibration et de température (40 capteurs).
- Comparaison d'une forêt d'isolation et d'un autoencodeur LSTM sur des pannes étiquetées
  a posteriori par l'équipe de maintenance.
- L'autoencodeur retient : rappel de 0,82 sur les pannes étiquetées, contre 0,61 pour la
  forêt d'isolation, à taux de fausses alertes comparable.
- Mise en service d'un script quotidien (cron, Docker) qui envoie un rapport par email.

## Ce qu'il ne faut pas survendre

- Le modèle n'a tourné que sur une seule ligne de production.
- Le déploiement est un script planifié, pas une plateforme MLOps.
- Les étiquettes de panne sont peu nombreuses (23 événements).

## Stack

Python, pandas, scikit-learn, PyTorch, Docker.
