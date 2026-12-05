"""Prétentions proposées par Offre (#62) : les seams sont `fourchette_annoncee` (la fourchette
lue dans le texte de l'Offre) et `proposer_pretentions` (calée sur elle, jamais sous le plancher
d'`attentes.yaml`, avec sa justification)."""

import pytest

from assistant_emploi.depot.fichiers import Pretentions
from assistant_emploi.redaction.pretentions import (
    Fourchette,
    fourchette_annoncee,
    proposer_pretentions,
)

ATTENTES = Pretentions(plancher=38000, cible=43000)


@pytest.mark.parametrize(
    "texte",
    [
        "Salaire : 40 000 € - 48 000 € brut annuel selon profil.",
        "Rémunération entre 40 et 48 k€.",
        "Package: 40K-48K€ + variable",
        "Salaire : 40 000 à 48 000 euros par an",
        "Salary range: €40,000 – €48,000 per year.",
        "40-48 k€ bruts selon expérience",
    ],
)
def test_la_fourchette_annoncee_est_lue_dans_le_texte_de_l_offre(texte):
    assert fourchette_annoncee(texte) == Fourchette(bas=40000, haut=48000)


@pytest.mark.parametrize(
    "texte",
    [
        "Nous recrutons un Data Scientist junior à Paris.",
        "Expérience de 3 à 5 ans exigée, équipe de 40 à 60 personnes.",
        "TJM : 400 - 500 € par jour.",
        "Salaire : 2 500 € - 3 000 € brut par mois.",
        "Notre produit sert 50-100k utilisateurs actifs.",
        "Un budget de 100-200k€ pour l'infrastructure.",
        "Salary: $90,000 - $120,000 per year.",
        "Salaire : 90 000 - 110 000 CHF brut annuel.",
        "Salary: 60k-80k USD.",
        "Salaire : 40-48k selon profil.",
    ],
)
def test_sans_fourchette_annuelle_rien_n_est_lu(texte):
    assert fourchette_annoncee(texte) is None


def test_sans_fourchette_la_proposition_est_la_cible():
    proposition = proposer_pretentions(ATTENTES, None)

    assert proposition.montant == 43000
    assert "cible" in proposition.justification


def test_la_cible_dans_la_fourchette_est_proposee_telle_quelle():
    proposition = proposer_pretentions(ATTENTES, Fourchette(bas=40000, haut=48000))

    assert proposition.montant == 43000
    assert "40 000" in proposition.justification and "48 000" in proposition.justification


def test_une_fourchette_au_dessus_de_la_cible_donne_son_bas():
    assert proposer_pretentions(ATTENTES, Fourchette(bas=46000, haut=52000)).montant == 46000


def test_une_fourchette_sous_la_cible_donne_son_haut():
    assert proposer_pretentions(ATTENTES, Fourchette(bas=36000, haut=40000)).montant == 40000


def test_la_proposition_n_est_jamais_sous_le_plancher():
    proposition = proposer_pretentions(ATTENTES, Fourchette(bas=30000, haut=35000))

    assert proposition.montant == 38000
    assert "plancher" in proposition.justification
