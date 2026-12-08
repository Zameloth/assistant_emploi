"""Le chemin des PDF du Dossier tel que le voit le navigateur supervisé (#64) : #95 le donne à
`DOM.setFileInputFiles`, qui exige le même chemin dans neko et dans pilote."""

import pytest

from assistant_emploi.navigateur.chemins import (
    CANDIDATURES_DANS_LE_NAVIGATEUR,
    chemin_dans_le_navigateur,
)


def test_un_pdf_du_depot_a_son_chemin_dans_le_home_de_neko():
    chemin = chemin_dans_le_navigateur("Candidatures/Pixelia_2026-12-03/CV Camille Martin.pdf")

    assert chemin == "/home/neko/Candidatures/Pixelia_2026-12-03/CV Camille Martin.pdf"


def test_la_racine_des_candidatures_est_celle_du_montage():
    assert CANDIDATURES_DANS_LE_NAVIGATEUR == "/home/neko/Candidatures"


@pytest.mark.parametrize(
    "relatif",
    [
        "Profil/profil.tex",
        "/Candidatures/Pixelia_2026-12-03/cv.pdf",
        "Candidatures/../Profil/profil.tex",
        "Candidatures",
        "CandidaturesAutres/cv.pdf",
        "",
    ],
)
def test_seul_un_fichier_de_candidatures_est_traduit(relatif):
    with pytest.raises(ValueError):
        chemin_dans_le_navigateur(relatif)
