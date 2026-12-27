"""`/metrics` de web : la dépense LLM par étage, lue dans le journal des coûts (#142)."""

from datetime import datetime, timedelta
from decimal import Decimal

import pytest
from prometheus_client.parser import text_string_to_metric_families

from assistant_emploi.horloge import PARIS, HorlogeReglable
from assistant_emploi.llm import Etage, JournalCouts
from assistant_emploi.llm.ports import Appel

COUT = "assistant_llm_cout_dollars_total"


@pytest.fixture
def horloge():
    return HorlogeReglable(datetime(2026, 12, 2, 23, 0, tzinfo=PARIS))


@pytest.fixture
def depenser(engine_du_processus, horloge):
    """Journalise un appel LLM, comme le socle le fait après chaque réponse."""
    journal = JournalCouts(engine_du_processus, horloge)

    def _depenser(etage: Etage, cout: str | None) -> None:
        appel = Appel(tache="essai", version_prompt="v1", etage=etage, modele="exemple/modele")
        journal.enregistrer(appel, None if cout is None else Decimal(cout))

    return _depenser


@pytest.fixture
def lire(engine_du_processus, client_web):
    """Lit la dépense comme Prometheus : {étage: dollars}."""

    def _lire() -> dict[str, float]:
        reponse = client_web().get("/metrics")
        assert reponse.status_code == 200
        return {
            e.labels["etage"]: e.value
            for famille in text_string_to_metric_families(reponse.text)
            for e in famille.samples
            if e.name == COUT
        }

    return _lire


def test_la_depense_se_cumule_par_etage_d_un_jour_a_l_autre(depenser, horloge, lire):
    depenser(Etage.TRIAGE, "0.001250")
    depenser(Etage.REDACTION, "0.40")
    horloge.avancer(timedelta(hours=2))  # après minuit : un compteur ne repart pas de zéro
    depenser(Etage.TRIAGE, "0.002")
    depenser(Etage.REDACTION, "1.10")

    assert lire() == pytest.approx({"triage": 0.00325, "redaction": 1.5})


def test_un_etage_sans_depense_est_a_zero(depenser, lire):
    """Sans ce zéro, Prometheus ne verrait pas la première dépense d'un étage."""
    assert lire() == {"triage": 0, "redaction": 0}

    depenser(Etage.TRIAGE, "0.5")

    assert lire() == pytest.approx({"triage": 0.5, "redaction": 0})


def test_un_appel_au_cout_inconnu_ne_compte_pas(depenser, lire):
    depenser(Etage.TRIAGE, None)
    depenser(Etage.REDACTION, "0.25")
    depenser(Etage.REDACTION, None)

    assert lire() == pytest.approx({"triage": 0, "redaction": 0.25})
