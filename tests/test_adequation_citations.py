"""Vérification des citations : correspondance de chaînes à espaces normalisés (#43)."""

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
