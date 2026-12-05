"""Les champs usuels d'un formulaire de candidature (#62), tirés de `profil.tex` et
d'`attentes.yaml` : le seam est `champs_usuels`."""

from pathlib import Path

from assistant_emploi.depot.fichiers import Coordonnees, load_attentes, load_coordonnees
from assistant_emploi.redaction.champs_usuels import champs_usuels

PERSONA = Path(__file__).resolve().parent / "fixtures" / "persona"
ATTENTES = load_attentes(PERSONA / "attentes.yaml")


def test_les_champs_usuels_du_persona_viennent_de_son_profil_et_de_ses_attentes():
    champs = champs_usuels(load_coordonnees(PERSONA / "lettre_motivation" / "profil.tex"), ATTENTES)

    assert champs.model_dump() == {
        "nom_complet": "Camille Martin",
        "prenom": "Camille",
        "nom": "Martin",
        "email": "camille.martin@example.com",
        "telephone": "Sur demande",
        "linkedin": "https://www.linkedin.com/in/camille-martin-exemple",
        "github": "https://github.com/camille-martin-exemple",
        "ville": "Paris",
        "disponibilite": "Immédiate",
    }


def test_un_lien_deja_complet_reste_tel_quel_et_un_champ_absent_reste_vide():
    coordonnees = Coordonnees(nom="Camille", linkedin="https://linkedin.com/in/camille")

    champs = champs_usuels(coordonnees, ATTENTES)

    assert champs.linkedin == "https://linkedin.com/in/camille"
    assert (champs.prenom, champs.nom, champs.github, champs.email) == ("Camille", None, None, None)
