"""Les Réponses validées dans le Dépôt emploi (#62) : `reponses.md` de chaque Candidature
(question, réponse, date), écrit par le service Dépôt en un commit et relu pour donner en
exemples les Réponses validées à des questions proches.

Testés en direct (adaptateur factice) et à travers l'API HTTP interne (client HTTP réel).
"""

import datetime as dt
import subprocess
from pathlib import Path

import pytest

from assistant_emploi.depot.factice import depot_factice
from assistant_emploi.depot.fichiers import OffreSuivie, ReponseEnregistree, ReponseValidee
from assistant_emploi.depot.port import (
    CANDIDATURES,
    Depot,
    EcritureRefusee,
    NouvelleCandidature,
    Transition,
)

RACINE = Path(__file__).resolve().parents[1]
PERSONA = RACINE / "tests" / "fixtures" / "persona"
JOUR = dt.date(2026, 12, 5)
POURQUOI = "Pourquoi souhaitez-vous rejoindre Pixelia ?"


@pytest.fixture(params=["factice", "http"])
def depot(request, tmp_path, client_depot_http) -> Depot:
    service = depot_factice(PERSONA, tmp_path / "depot")
    return service if request.param == "factice" else client_depot_http(service)


@pytest.fixture
def clone(tmp_path) -> Path:
    return tmp_path / "depot" / "clone"


def _candidature(depot: Depot) -> str:
    return depot.creer_candidature(
        NouvelleCandidature(
            offre=OffreSuivie(intitule="Ingénieur ML", entreprise="Pixelia", source="LinkedIn"),
            date=JOUR,
        )
    )


def _git(clone: Path, *arguments: str) -> str:
    return subprocess.run(
        ["git", *arguments], cwd=clone, check=True, capture_output=True, text=True
    ).stdout


def test_une_reponse_validee_est_commitee_dans_reponses_md_et_relue(depot, clone):
    dossier = _candidature(depot)

    depot.ecrire_reponse(
        dossier, ReponseEnregistree(question=POURQUOI, reponse="Parce que.\n\nVoilà.", date=JOUR)
    )

    chemin = f"{CANDIDATURES}/{dossier}/reponses.md"
    assert _git(clone, "status", "--porcelain") == ""
    assert _git(clone, "log", "-1", "--format=%s") == f"Candidature {dossier} : réponse\n"
    assert POURQUOI in (clone / chemin).read_text(encoding="utf-8")
    assert (
        ReponseValidee(
            dossier=dossier, question=POURQUOI, reponse="Parce que.\n\nVoilà.", date=JOUR
        )
        in depot.reponses_validees()
    )


def test_une_seconde_validation_de_la_meme_question_remplace_la_premiere(depot):
    dossier = _candidature(depot)
    autre = "Décrivez un projet dont vous êtes fière."
    for question, texte in ((POURQUOI, "Avant."), (autre, "Projet."), (POURQUOI, "Après.")):
        depot.ecrire_reponse(
            dossier, ReponseEnregistree(question=question, reponse=texte, date=JOUR)
        )

    du_dossier = [r for r in depot.reponses_validees() if r.dossier == dossier]

    assert [(r.question, r.reponse) for r in du_dossier] == [
        (POURQUOI, "Après."),
        (autre, "Projet."),
    ]


def test_les_reponses_du_persona_sont_lues_avec_leur_dossier_et_leur_date(depot):
    lumen = [r for r in depot.reponses_validees() if r.dossier == "Lumen-Analytics_2026-10-14"]

    assert [r.date for r in lumen] == [dt.date(2026, 10, 14), dt.date(2026, 10, 14)]
    assert lumen[0].question == "Pourquoi souhaitez-vous rejoindre Lumen Analytics ?"
    assert "\n\n" in lumen[0].reponse  # les paragraphes de la réponse sont gardés


def test_apres_l_issue_la_liste_est_close(depot):
    dossier = _candidature(depot)
    depot.appliquer_transition(dossier, Transition(vers="abandonnee", date=JOUR))

    with pytest.raises(EcritureRefusee):
        depot.ecrire_reponse(
            dossier, ReponseEnregistree(question=POURQUOI, reponse="Trop tard.", date=JOUR)
        )


def test_une_reponse_aux_lignes_de_titre_markdown_se_relit_telle_quelle(depot):
    dossier = _candidature(depot)
    texte = "Mon projet :\n\n## Contexte\n\n# Résultat\n\\## déjà échappé"

    depot.ecrire_reponse(dossier, ReponseEnregistree(question=POURQUOI, reponse=texte, date=JOUR))

    [relue] = [r for r in depot.reponses_validees() if r.dossier == dossier]
    assert relue.reponse == texte


def test_un_reponses_md_illisible_est_ignore_sans_priver_les_autres(depot, clone, caplog):
    dossier = _candidature(depot)
    depot.ecrire_reponse(dossier, ReponseEnregistree(question=POURQUOI, reponse="Oui.", date=JOUR))
    abime = clone / CANDIDATURES / "Lumen-Analytics_2026-10-14" / "reponses.md"
    abime.write_text("# Réponses\n\n## Sans date\n\nTexte.\n", encoding="utf-8")

    validees = depot.reponses_validees()

    assert [r.dossier for r in validees] == [dossier]
