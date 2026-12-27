"""`/metrics` de web : l'état du service Dépôt, relayé depuis son API interne (#143)."""

import httpx
import pytest
from prometheus_client.parser import text_string_to_metric_families

from assistant_emploi.config import Settings
from assistant_emploi.depot.client import client_depot
from assistant_emploi.depot.factice import depot_factice
from assistant_emploi.depot.port import EtatDepot

JOIGNABLE = "assistant_depot_joignable"
BLOQUEES = "assistant_depot_ecritures_bloquees"
EN_ATTENTE = "assistant_depot_commits_en_attente"


@pytest.fixture
def lire(engine_du_processus, client_web):
    """Lit les métriques du Dépôt comme Prometheus : {métrique: valeur}."""

    def _lire(depot) -> dict[str, float]:
        reponse = client_web(depot=depot).get("/metrics")
        assert reponse.status_code == 200
        exposees = {
            e.name: e.value
            for famille in text_string_to_metric_families(reponse.text)
            for e in famille.samples
        }
        assert "assistant_entreprises_cibles_cassees" in exposees  # le reste est toujours servi
        return {
            nom: valeur for nom, valeur in exposees.items() if nom.startswith("assistant_depot")
        }

    return _lire


@pytest.fixture
def depot_dans_l_etat(persona, tmp_path, client_depot_http, monkeypatch):
    """Le client réel d'un service Dépôt mis dans un état donné, à travers son API interne."""
    service = depot_factice(persona, tmp_path)

    def _depot(etat: EtatDepot):
        monkeypatch.setattr(service, "etat", lambda: etat)
        return client_depot_http(service)

    return _depot


def _depot_qui(repondre):
    """Le client des réglages, dont chaque requête passe par `repondre`."""
    return client_depot(Settings(_env_file=None), httpx.MockTransport(repondre))


def test_un_depot_synchronise_est_joignable_et_sans_conflit(lire, depot_dans_l_etat):
    etat = EtatDepot(branche_conflit=None, commits_en_attente=0)

    assert lire(depot_dans_l_etat(etat)) == {JOIGNABLE: 1, BLOQUEES: 0, EN_ATTENTE: 0}


def test_un_conflit_et_ses_commits_en_attente_sont_relayes(lire, depot_dans_l_etat):
    etat = EtatDepot(branche_conflit="assistant/conflit-abc1234", commits_en_attente=2)

    assert lire(depot_dans_l_etat(etat)) == {JOIGNABLE: 1, BLOQUEES: 1, EN_ATTENTE: 2}


def _connexion_refusee(requete):
    raise httpx.ConnectError("connexion refusée", request=requete)


def _delai_depasse(requete):
    raise httpx.ReadTimeout("délai dépassé", request=requete)


@pytest.mark.parametrize(
    "repondre",
    [
        _connexion_refusee,
        _delai_depasse,
        lambda _: httpx.Response(500, text="Internal Server Error"),
        lambda _: httpx.Response(200, text="pas du JSON"),
        lambda _: httpx.Response(200, json={}),  # un champ absent ne vaut pas « aucun conflit »
    ],
)
def test_un_depot_injoignable_n_empeche_pas_metrics_de_repondre(lire, repondre):
    """Son état est alors inconnu : ni conflit, ni absence de conflit."""
    assert lire(_depot_qui(repondre)) == {JOIGNABLE: 0}


def test_un_depot_lent_est_abandonne_avant_le_delai_du_scrape(lire):
    """Prometheus abandonne `/metrics` après 10 s, bien avant `DEPOT_TIMEOUT_API` : toutes les
    métriques seraient perdues."""
    delais = []

    def observer(requete):
        delais.append(requete.extensions["timeout"])
        return _delai_depasse(requete)

    lire(_depot_qui(observer))

    [delai] = delais
    assert delai["connect"] + delai["read"] < 10
