"""Les Comparaisons à l'aveugle (#71) par le port `Depot` : les choix de l'utilisateur dans
`evaluation/redaction/preferences/`, et le contexte de rédaction d'une Offre sans Candidature. En
direct (adaptateur factice) comme à travers l'API HTTP interne."""

import datetime as dt
import subprocess

import pytest

from assistant_emploi.depot.factice import depot_factice
from assistant_emploi.depot.fichiers import ChoixDeComparaison, VersionComparee
from assistant_emploi.depot.port import EcritureRefusee


@pytest.fixture(params=["factice", "http"])
def monter(request, tmp_path, persona, client_depot_http):
    """Le port `Depot` du persona, et le clone du service."""
    service = depot_factice(persona, tmp_path / "depot")
    depot = service if request.param == "factice" else client_depot_http(service)
    return depot, tmp_path / "depot" / "clone"


def _version(prompt: str) -> VersionComparee:
    return VersionComparee(
        prompt=prompt,
        modele="anthropic/claude-sonnet-5.5",
        effort="low",
        motivation="J'ai évalué un assistant : 60 questions, 95 \\% de réponses justes.",
        accroche="Data scientist junior.",
    )


def _choix(identifiant: str = "serie-01", **champs) -> ChoixDeComparaison:
    return ChoixDeComparaison(
        **{
            "id": identifiant,
            "serie": "serie",
            "prevues": 10,
            "offre": "01_lumen_ml_engineer_junior",
            "entreprise": "Lumen Analytics",
            "intitule": "ML Engineer junior",
            "choix": "nouvelle",
            "nouvelle_en": "b",
            "donnee_le": dt.date(2026, 12, 30),
            "ancienne": _version("v3"),
            "nouvelle": _version("v4"),
            **champs,
        }
    )


def test_un_choix_ecrit_est_relu_a_l_identique_et_commitee(monter):
    depot, clone = monter
    assert depot.choix_de_comparaison().choix == []

    depot.ecrire_choix_de_comparaison(_choix())

    assert depot.choix_de_comparaison().choix == [_choix()]
    commit = subprocess.run(
        ["git", "show", "--name-only", "--format=%s", "origin/main"],
        cwd=clone, capture_output=True, text=True, check=True,
    ).stdout.split("\n")  # fmt: skip
    assert "evaluation/redaction/preferences/serie-01.yaml" in commit


def test_un_choix_illisible_est_ignore_et_signale(monter):
    depot, clone = monter
    depot.ecrire_choix_de_comparaison(_choix())
    (clone / "evaluation/redaction/preferences/casse.yaml").write_text("choix: peut-être\n")

    lus = depot.choix_de_comparaison()

    assert [p.id for p in lus.choix] == ["serie-01"]
    assert lus.illisibles == ["casse"]


def test_un_identifiant_qui_sort_du_dossier_est_refuse(monter):
    depot, _ = monter

    with pytest.raises(EcritureRefusee):
        depot.ecrire_choix_de_comparaison(_choix("../golden_set/x"))


def test_le_contexte_d_une_offre_sans_candidature_porte_l_entreprise_et_les_faits(monter):
    depot, _ = monter

    contexte = depot.contexte_redaction_d_offre("Lumen Analytics")

    assert contexte.entreprise == "lumen_analytics"  # celle que le leave-one-out écarte
    assert "assistant_recherche_documentaire" in [f.id for f in contexte.fiches_projet]
    assert [c.nom for c in contexte.contenus_cv] == ["eng_content", "fr_content"]
    assert contexte.template_lettre.nom == "template"
