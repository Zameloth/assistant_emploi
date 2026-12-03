"""La machine à états de la Candidature, fonction pure, testée sur toutes les paires d'états."""

import pytest

from assistant_emploi.depot.fichiers import ETATS_CANDIDATURE
from assistant_emploi.suivi.etats import TransitionRefusee, appliquer_transition


def test_une_candidature_en_preparation_devient_prete():
    assert appliquer_transition("en_preparation", "prete") == "prete"


def test_une_candidature_en_preparation_ne_peut_pas_etre_acceptee():
    with pytest.raises(TransitionRefusee):
        appliquer_transition("en_preparation", "acceptee")


# La spec (#7, #45) : en préparation → prête → envoyée → en entretien → offre reçue → Issue.
# Abandonnée avant l'Envoi seulement ; seule « sans réponse » se rouvre (email tardif).
PERMISES = {
    "en_preparation": {"prete", "abandonnee"},
    "prete": {"envoyee", "abandonnee"},
    "envoyee": {"en_entretien", "refusee", "declinee", "sans_reponse"},
    "en_entretien": {"offre_recue", "refusee", "declinee", "sans_reponse"},
    "offre_recue": {"acceptee", "declinee"},
    "sans_reponse": {"en_entretien", "refusee"},
    "acceptee": set(),
    "refusee": set(),
    "declinee": set(),
    "abandonnee": set(),
}
PAIRES = [(depuis, vers) for depuis in PERMISES for vers in PERMISES]


@pytest.mark.parametrize(("depuis", "vers"), PAIRES)
def test_chaque_paire_d_etats_est_permise_ou_refusee_selon_la_spec(depuis, vers):
    if vers in PERMISES[depuis]:
        assert appliquer_transition(depuis, vers) == vers
    else:
        with pytest.raises(TransitionRefusee, match=f"« {depuis} ».*« {vers} »"):
            appliquer_transition(depuis, vers)


def test_les_etats_de_la_machine_sont_ceux_du_suivi():
    assert set(PERMISES) == ETATS_CANDIDATURE
