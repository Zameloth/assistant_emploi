# Assistant de recherche documentaire (RAG)

**Cadre** : projet personnel, environ 3 mois (septembre à novembre 2026).
**Rôle** : conception et réalisation, seule.

## Ce qui a été fait

- Indexation de la documentation publique de trois bibliothèques Python open source.
- Pipeline RAG : découpage par section, embeddings, base vectorielle locale, génération
  par un modèle de langage via une API.
- Jeu d'évaluation de 60 questions écrites à la main, avec la section attendue.
- Le passage au découpage par section fait passer le taux de bonne section retrouvée
  de 0,58 à 0,74 sur ce jeu.
- Interface en ligne de commande et API FastAPI minimale.

## Ce qu'il ne faut pas survendre

- Projet personnel, sans utilisateurs réels.
- Pas de mise en production ni de suivi de coûts.
- L'évaluation porte sur la recherche de la section, pas sur la qualité des réponses.

## Stack

Python, FastAPI, sentence-transformers, base vectorielle locale, pytest.
