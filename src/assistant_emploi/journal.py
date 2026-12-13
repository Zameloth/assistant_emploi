"""Le journal des processus de l'assistant (worker).

Les clients HTTP `httpx` et `httpcore` journalisent chaque requête en INFO, URL complète comprise.
Or un lien de suivi d'email d'alerte porte l'adresse du destinataire (`collecte.alertes.liens`) :
ces deux journaux ne gardent que leurs avertissements et leurs erreurs.
"""

import logging

CLIENTS_HTTP = ("httpx", "httpcore")


def configurer_journal(niveau: int = logging.INFO) -> None:
    """Le journal au `niveau` demandé, sans les requêtes des clients HTTP."""
    logging.basicConfig(level=niveau)
    for nom in CLIENTS_HTTP:
        logging.getLogger(nom).setLevel(logging.WARNING)
