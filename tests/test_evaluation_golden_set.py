"""Le golden set : import des `annonce.md` des Candidatures passées comme Offres à labelliser,
Labels écrits dans le Dépôt emploi par le service Dépôt, rapport de stratification.

Le Dépôt est celui du persona (adaptateur factice) ; la base un SQLite migré.
"""

import datetime as dt
from pathlib import Path

import pytest
from sqlalchemy.orm import Session

from assistant_emploi.collecte.models import OffreCanonique
from assistant_emploi.collecte.service import enregistrer_offre
from assistant_emploi.depot.factice import depot_factice
from assistant_emploi.depot.fichiers import Label, OffreLabellisee, load_golden_set
from assistant_emploi.evaluation.golden_set import (
    LabelDejaDonne,
    ajouter_a_labelliser,
    importer_annonces,
    labelliser,
    offres_a_labelliser,
    stratification,
)
from assistant_emploi.horloge import PARIS, HorlogeReglable
from assistant_emploi.suivi.candidatures import OffreInconnue

RACINE = Path(__file__).resolve().parents[1]
PERSONA = RACINE / "tests" / "fixtures" / "persona"
HORLOGE = HorlogeReglable(dt.datetime(2026, 12, 5, 9, tzinfo=PARIS))


@pytest.fixture
def depot(tmp_path):
    return depot_factice(PERSONA, tmp_path / "depot")


def test_l_import_cree_une_offre_a_labelliser_par_annonce_des_candidatures(engine, depot):
    with Session(engine) as session, session.begin():
        importees = importer_annonces(session, depot, HORLOGE)

    with Session(engine) as session:
        a_labelliser = offres_a_labelliser(session, depot.golden_set())
        lumen = next(o for o in a_labelliser if o.entreprise == "Lumen Analytics")
        assert len(importees.ajoutees) == 2
        assert sorted(o.id_golden for o in a_labelliser) == [
            "atelier_quantique_2026_11_03",
            "lumen_analytics_2026_10_14",
        ]
        assert lumen.titre == "Data Scientist junior"
        assert lumen.ville == "Paris 10e"
        assert lumen.url == "https://boards.greenhouse.io/lumenanalytics/jobs/1000001"
        assert lumen.texte == depot.annonces()["Lumen-Analytics_2026-10-14"]
        assert session.get(OffreCanonique, lumen.offre_id).entreprise == "Lumen Analytics"


def test_reimporter_n_ajoute_rien(engine, depot):
    with Session(engine) as session, session.begin():
        importer_annonces(session, depot, HORLOGE)
    with Session(engine) as session, session.begin():
        assert importer_annonces(session, depot, HORLOGE).ajoutees == []

    with Session(engine) as session:
        assert len(offres_a_labelliser(session, depot.golden_set())) == 2


@pytest.fixture
def importees(engine, depot):
    with Session(engine) as session, session.begin():
        importer_annonces(session, depot, HORLOGE)
    with Session(engine) as session:
        return {o.entreprise: o for o in offres_a_labelliser(session, depot.golden_set())}


def _labelliser(engine, depot, offre_id, valeur, **options):
    with Session(engine) as session, session.begin():
        labelliser(session, depot, offre_id, valeur, HORLOGE, **options)


def test_un_label_go_ecrit_l_offre_dans_le_golden_set_et_la_sort_de_la_pile(
    engine, depot, importees, tmp_path
):
    lumen = importees["Lumen Analytics"]

    _labelliser(engine, depot, lumen.offre_id, "go")

    [ecrite] = [o for o in depot.golden_set().offres if o.id == lumen.id_golden]
    assert (ecrite.intitule, ecrite.entreprise, ecrite.lieu, ecrite.source) == (
        "Data Scientist junior",
        "Lumen Analytics",
        "Paris 10e",
        "Welcome to the Jungle",
    )
    assert (ecrite.label.valeur, ecrite.label.motif, ecrite.label.donne_le) == (
        "go",
        None,
        dt.date(2026, 12, 5),
    )
    assert ecrite.texte == lumen.texte
    assert ecrite in load_golden_set(tmp_path / "depot" / "clone" / "evaluation" / "golden_set")
    with Session(engine) as session:
        assert [o.entreprise for o in offres_a_labelliser(session, depot.golden_set())] == [
            "Atelier Quantique"
        ]


def test_un_no_go_garde_son_critere_eliminatoire_et_sa_note(engine, depot, importees):
    atelier = importees["Atelier Quantique"]

    _labelliser(engine, depot, atelier.offre_id, "no_go", motif="lieu", note="Trop loin")

    [ecrite] = [o for o in depot.golden_set().offres if o.id == atelier.id_golden]
    assert (ecrite.label.valeur, ecrite.label.motif, ecrite.label.note) == (
        "no-go",
        "lieu",
        "Trop loin",
    )
    assert ecrite.label.eliminee


def test_une_note_sans_motif_vaut_motif_autre(engine, depot, importees):
    atelier = importees["Atelier Quantique"]

    _labelliser(engine, depot, atelier.offre_id, "no_go", note="Projet peu ambitieux")

    [ecrite] = [o for o in depot.golden_set().offres if o.id == atelier.id_golden]
    assert (ecrite.label.motif, ecrite.label.note) == ("autre", "Projet peu ambitieux")
    assert not ecrite.label.eliminee


@pytest.mark.parametrize(
    "options",
    [{"motif": "lieu"}, {"note": "Bien"}],
    ids=["motif-sur-un-go", "note-sur-un-go"],
)
def test_un_go_ne_porte_ni_motif_ni_note(engine, depot, importees, options):
    with pytest.raises(ValueError, match="no-go"):
        _labelliser(engine, depot, importees["Lumen Analytics"].offre_id, "go", **options)

    assert depot.golden_set().offres == load_golden_set(PERSONA / "evaluation" / "golden_set")


def test_le_motif_autre_exige_une_note(engine, depot, importees):
    with pytest.raises(ValueError, match="note"):
        _labelliser(engine, depot, importees["Lumen Analytics"].offre_id, "no_go", motif="autre")


def test_un_label_deja_donne_n_est_jamais_reecrit_ni_les_corrections_a_la_main(
    engine, depot, importees
):
    lumen = importees["Lumen Analytics"]
    _labelliser(engine, depot, lumen.offre_id, "go")
    ecrit = next(o for o in depot.golden_set().offres if o.id == lumen.id_golden)
    corrige = ecrit.model_copy(update={"pieges": ["senior_sans_chiffre"]})
    depot.ecrire_offre_labellisee(corrige)

    with pytest.raises(LabelDejaDonne):
        _labelliser(engine, depot, lumen.offre_id, "no_go", motif="contrat")

    assert corrige in depot.golden_set().offres


def test_un_fichier_illisible_compte_comme_un_label_deja_donne(engine, depot, importees, tmp_path):
    lumen = importees["Lumen Analytics"]
    clone = tmp_path / "depot" / "clone"
    (clone / "evaluation" / "golden_set" / f"{lumen.id_golden}.md").write_text("cassé\n")

    with pytest.raises(LabelDejaDonne):
        _labelliser(engine, depot, lumen.offre_id, "go")


def test_une_url_refusee_donne_une_erreur_lisible(engine, depot, importees):
    atelier = importees["Atelier Quantique"]
    with Session(engine) as session, session.begin():
        session.get(OffreCanonique, atelier.offre_id).apparitions[0].url = "pas une url"

    with pytest.raises(ValueError, match="URL"):
        _labelliser(engine, depot, atelier.offre_id, "go")


def test_une_offre_hors_du_golden_set_ne_se_labellise_pas(engine, depot):
    with pytest.raises(OffreInconnue):
        _labelliser(engine, depot, 4242, "go")


def test_le_rapport_compte_go_no_go_eliminees_et_pieges_du_persona_face_aux_cibles(depot):
    rapport = stratification(depot.golden_set().offres)

    assert (rapport.go, rapport.no_go, rapport.eliminees, rapport.avec_pieges) == (6, 5, 5, 4)
    assert rapport.no_go_total == 10
    assert rapport.pieges_manquants == []
    assert (rapport.cible_go, rapport.cible_no_go, rapport.cible_eliminees) == (15, 15, 10)
    assert not rapport.atteinte


def _offre(identifiant: str, valeur="go", motif=None, pieges=()):
    return OffreLabellisee(
        id=identifiant,
        intitule="Poste",
        entreprise="Société",
        lieu="Paris",
        source="Welcome to the Jungle",
        label=Label(valeur=valeur, motif=motif, note="n" if motif == "autre" else None),
        pieges=list(pieges),
        texte="Texte.",
    )


def test_le_rapport_est_atteint_quand_chaque_cible_l_est_et_nomme_les_pieges_manquants():
    offres = (
        [_offre(f"go{i}") for i in range(15)]
        + [_offre(f"autre{i}", "no-go", "autre") for i in range(14)]
        + [_offre(f"elim{i}", "no-go", "contrat") for i in range(10)]
    )

    avant = stratification(offres)
    apres = stratification([*offres, _offre("dernier", "no-go", "autre", ["esn_client_final"])])

    assert (avant.go, avant.no_go, avant.eliminees) == (15, 14, 10)
    assert not avant.atteinte
    assert apres.no_go == 15
    assert apres.atteinte
    assert apres.avec_pieges == 1
    assert apres.pieges_manquants == [
        "fourchette_experience",
        "full_remote_hors_idf",
        "senior_sans_chiffre",
    ]


def test_un_no_go_a_critere_eliminatoire_compte_dans_les_eliminees_et_le_total_pas_dans_les_no_go():
    offres = [
        _offre("go"),
        _offre("veut_pas", "no-go", "autre"),
        _offre("elim", "no-go", "contrat"),
    ]

    rapport = stratification(offres)

    assert (rapport.go, rapport.no_go, rapport.eliminees) == (1, 1, 1)
    assert rapport.no_go_total == 2


def test_un_label_garde_le_caractere_partiel_du_texte_dans_le_golden_set(engine, depot, tmp_path):
    with Session(engine) as session, session.begin():
        partielle = enregistrer_offre(
            session,
            source="francetravail",
            entreprise="Atelier Fictif",
            titre="Data Scientist H/F",
            ville="Paris",
            texte="Un extrait coupé...",
            texte_partiel=True,
            vue_le=dt.datetime(2026, 12, 4, tzinfo=dt.UTC),
        ).offre
        complete = enregistrer_offre(
            session,
            source="linkedin",
            entreprise="Société Fictive",
            titre="Analyste",
            ville="Lyon",
            texte="Texte entier.",
            vue_le=dt.datetime(2026, 12, 4, tzinfo=dt.UTC),
        ).offre
        for offre in (partielle, complete):
            ajouter_a_labelliser(session, offre.id, f"tirage_{offre.id}", HORLOGE, origine="tirage")
        ids = (partielle.id, complete.id)

    for offre_id in ids:
        _labelliser(engine, depot, offre_id, "go")

    ecrites = {o.id: o for o in depot.golden_set().offres}
    assert ecrites[f"tirage_{ids[0]}"].texte_partiel is True
    assert ecrites[f"tirage_{ids[1]}"].texte_partiel is False
    relues = {
        o.id: o for o in load_golden_set(tmp_path / "depot" / "clone" / "evaluation" / "golden_set")
    }
    assert relues[f"tirage_{ids[0]}"].texte_partiel is True
