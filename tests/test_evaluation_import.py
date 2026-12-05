"""L'import des `annonce.md` des Candidatures passées : ce qu'il ajoute, ce qu'il saute, ce qu'il
refuse, et la commande qui le lance. Les Candidatures sont celles du persona, complétées de
dossiers fictifs."""

import datetime as dt
import shutil
from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from assistant_emploi.adequation.factice import evaluer_offre_fictive
from assistant_emploi.collecte.models import Apparition, OffreCanonique
from assistant_emploi.depot.factice import depot_factice
from assistant_emploi.evaluation.golden_set import (
    importer_annonces,
    labelliser,
    offres_a_labelliser,
)
from assistant_emploi.evaluation.importer import main
from assistant_emploi.horloge import PARIS, HorlogeReglable

RACINE = Path(__file__).resolve().parents[1]
PERSONA = RACINE / "tests" / "fixtures" / "persona"
HORLOGE = HorlogeReglable(dt.datetime(2026, 12, 5, 9, tzinfo=PARIS))
SUIVI = (PERSONA / "Candidatures" / "Lumen-Analytics_2026-10-14" / "suivi.yaml").read_text()

ANNONCE = """# Analyste données — Brumeval

**Lieu** : Paris 9e, hybride
**Contrat** : CDI

## Missions

- Construire des tableaux de bord.
- Python, SQL.
"""


@pytest.fixture
def source(tmp_path):
    """Le persona, où l'on ajoute des dossiers de Candidature fictifs."""
    dossier = tmp_path / "source"
    shutil.copytree(PERSONA, dossier)
    return dossier


def _candidature(source: Path, nom: str, *, annonce: str | None, suivi: str | None = SUIVI):
    dossier = source / "Candidatures" / nom
    dossier.mkdir(parents=True)
    if annonce is not None:
        (dossier / "annonce.md").write_text(annonce, encoding="utf-8")
    if suivi is not None:
        (dossier / "suivi.yaml").write_text(
            suivi.replace("Lumen Analytics", "Brumeval").replace(
                "https://boards.greenhouse.io/lumenanalytics/jobs/1000001",
                f"https://example.com/brumeval/{nom}",
            ),
            encoding="utf-8",
        )


def _importer(engine, tmp_path, source):
    depot = depot_factice(source, tmp_path / "depot")
    with Session(engine) as session, session.begin():
        rapport = importer_annonces(session, depot, HORLOGE)
    return depot, rapport


def test_les_dossiers_sans_suivi_ou_sans_annonce_sont_listes_et_font_echouer_l_import(
    engine, tmp_path, source
):
    _candidature(source, "Brumeval_2026-11-10", annonce=ANNONCE, suivi=None)
    _candidature(source, "Cobaltix_2026-11-11", annonce=None)

    _, rapport = _importer(engine, tmp_path, source)

    assert len(rapport.ajoutees) == 2
    assert rapport.ignorees == {
        "Brumeval_2026-11-10": "annonce.md sans suivi.yaml",
        "Cobaltix_2026-11-11": "suivi.yaml sans annonce.md",
    }
    assert not rapport.reussi


def test_les_rubriques_d_appreciation_sont_coupees_de_l_offre_et_du_golden_set(
    engine, tmp_path, source
):
    annonce = (
        ANNONCE
        + "\n## Points forts\n\nMon avis : colle bien.\n\n## Profil\n\nPython.\n"
        + "\nPas de lettre de motivation : réponse libre.\n"
        + "\n## Manques à préparer\n\n- Kubernetes\n"
    )
    _candidature(source, "Brumeval_2026-11-10", annonce=annonce)

    depot, rapport = _importer(engine, tmp_path, source)

    with Session(engine) as session:
        [offre] = [
            o
            for o in offres_a_labelliser(session, depot.golden_set())
            if o.id_golden.startswith("brumeval")
        ]
    assert rapport.reussi
    assert "Construire des tableaux de bord" in offre.texte
    assert "## Profil" in offre.texte
    for apprecie in ("Points forts", "colle bien", "Pas de lettre", "Manques", "Kubernetes"):
        assert apprecie not in offre.texte
    with Session(engine) as session, session.begin():
        labelliser(session, depot, offre.offre_id, "go", HORLOGE)
    [ecrite] = [o for o in depot.golden_set().offres if o.id == offre.id_golden]
    assert "colle bien" not in ecrite.texte


def test_une_annonce_qui_garde_un_marqueur_d_appreciation_est_refusee_et_listee(
    engine, tmp_path, source
):
    annonce = ANNONCE + "\n## Points d'accroche avec le profil\n\nMon avis.\n"
    _candidature(source, "Brumeval_2026-11-10", annonce=annonce)

    depot, rapport = _importer(engine, tmp_path, source)

    assert list(rapport.ignorees) == ["Brumeval_2026-11-10"]
    assert "appréciation" in rapport.ignorees["Brumeval_2026-11-10"]
    with Session(engine) as session:
        assert all(
            not o.id_golden.startswith("brumeval")
            for o in offres_a_labelliser(session, depot.golden_set())
        )
        assert (
            session.scalar(select(OffreCanonique).where(OffreCanonique.entreprise == "Brumeval"))
            is None
        )


def test_les_annonces_sans_ligne_lieu_sont_comptees(engine, tmp_path, source):
    _candidature(source, "Brumeval_2026-11-10", annonce="# Poste — Brumeval\n\nTexte de l'Offre.\n")

    depot, rapport = _importer(engine, tmp_path, source)

    assert rapport.sans_lieu == ["Brumeval_2026-11-10"]
    assert rapport.reussi


def test_une_offre_deja_connue_est_sautee_sans_etre_modifiee(engine, tmp_path, source):
    with Session(engine) as session, session.begin():
        connue = evaluer_offre_fictive(session, "Lumen")
        session.get(
            Apparition, session.scalar(select(Apparition.id))
        ).url = "https://boards.greenhouse.io/lumenanalytics/jobs/1000001"
        session.get(
            Apparition, session.scalar(select(Apparition.id))
        ).url_normalisee = "https://boards.greenhouse.io/lumenanalytics/jobs/1000001"
    _, rapport = _importer(engine, tmp_path, source)

    assert [d for d in rapport.deja_connues] == ["Lumen-Analytics_2026-10-14"]
    assert rapport.ajoutees == ["atelier_quantique_2026_11_03"]
    assert rapport.reussi
    with Session(engine) as session:
        assert len(session.get(OffreCanonique, connue).apparitions) == 1


def test_reimporter_saute_les_offres_deja_dans_le_golden_set(engine, tmp_path, source):
    depot, _ = _importer(engine, tmp_path, source)
    with Session(engine) as session, session.begin():
        rapport = importer_annonces(session, depot, HORLOGE)

    assert rapport.ajoutees == []
    assert sorted(rapport.deja_connues) == [
        "Atelier-Quantique_2026-11-03",
        "Lumen-Analytics_2026-10-14",
    ]
    assert rapport.reussi


def test_l_offre_importee_date_du_dossier_et_non_de_l_import(engine, tmp_path, source):
    _importer(engine, tmp_path, source)

    with Session(engine) as session:
        lumen = session.scalar(
            select(OffreCanonique).where(OffreCanonique.entreprise == "Lumen Analytics")
        )
        assert lumen.creee_le.date() == dt.date(2026, 10, 14)


def test_la_commande_rend_compte_et_sort_en_erreur_s_il_y_a_des_dossiers_ignores(
    engine, tmp_path, source, capsys
):
    _candidature(source, "Brumeval_2026-11-10", annonce=ANNONCE, suivi=None)
    _candidature(source, "Cobaltix_2026-11-12", annonce="# Poste\n\nTexte.\n")
    depot = depot_factice(source, tmp_path / "depot")

    code = main(engine=engine, depot=depot, horloge=HORLOGE)

    sortie = capsys.readouterr().out
    assert code == 1
    assert "3 Offres ajoutées" in sortie
    assert "Brumeval_2026-11-10 : annonce.md sans suivi.yaml" in sortie
    assert "sans lieu" in sortie and "Cobaltix_2026-11-12" in sortie


def test_la_commande_sort_proprement_quand_tout_est_importe(engine, tmp_path, capsys):
    depot = depot_factice(PERSONA, tmp_path / "depot")

    assert main(engine=engine, depot=depot, horloge=HORLOGE) == 0
    assert "2 Offres ajoutées" in capsys.readouterr().out
    assert main(engine=engine, depot=depot, horloge=HORLOGE) == 0
    assert "0 Offre ajoutée" in capsys.readouterr().out
