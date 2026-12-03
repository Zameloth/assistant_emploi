"""Vérification des citations : correspondance de chaînes à espaces normalisés (#43)."""

import pytest

from assistant_emploi.adequation import citations_introuvables

TEXTE = """CDI, hybride. Vectorielle Santé développe des modèles de vision.
Expérience souhaitée : 3 à 5 ans en machine learning,
ou un parcours   équivalent."""


def test_une_citation_exacte_est_trouvee():
    assert citations_introuvables(["modèles de vision"], TEXTE) == []


def test_les_espaces_et_retours_a_la_ligne_sont_normalises():
    citations = ["3 à 5 ans en machine learning, ou un parcours équivalent"]

    assert citations_introuvables(citations, TEXTE) == []


def test_une_citation_inventee_est_signalee():
    inventee = "télétravail illimité"

    assert citations_introuvables(["modèles de vision", inventee], TEXTE) == [inventee]


def test_la_casse_compte():
    assert citations_introuvables(["cdi, HYBRIDE"], TEXTE) == ["cdi, HYBRIDE"]


def test_une_citation_vide_est_signalee():
    assert citations_introuvables(["  "], TEXTE) == ["  "]


def test_les_apostrophes_et_guillemets_typographiques_sont_normalises():
    texte = "Vous rejoignez l’équipe « data » de l'entreprise."

    assert citations_introuvables(['l\'équipe "data" de l’entreprise'], texte) == []


@pytest.mark.parametrize(
    "citation",
    [
        "stage de fin d'études",
        "Cadre : stage de fin d'études",
        "un autoencodeur LSTM",
        "voir la documentation officielle",
        "Le script quotidien envoie un rapport",
    ],
)
def test_le_markdown_en_ligne_est_neutralise_des_deux_cotes(citation):
    texte = (
        "**Cadre** : stage de fin d'études, avec un *autoencodeur* LSTM. "
        "Pour `cron`, [voir la documentation officielle](https://exemple.invalid/doc). "
        "Le script quotidien envoie un rapport."
    ).replace("un *autoencodeur* LSTM", "un *autoencodeur LSTM*")

    assert citations_introuvables([citation], texte) == []
    assert citations_introuvables([f"**{citation}**"], texte) == []


def test_le_markdown_neutralise_ne_rend_pas_une_citation_inventee_valide():
    texte = "**Cadre** : stage de fin d'études, [lien](https://exemple.invalid/x)."

    assert citations_introuvables(["stage de longue durée"], texte) == ["stage de longue durée"]
    assert citations_introuvables(["https://exemple.invalid/x"], texte) == [
        "https://exemple.invalid/x"
    ]
