"""L'import des Candidatures passées (#48) : le plan tiré de `Candidatures/INVENTAIRE.md` et des
dossiers du Dépôt emploi (états, dates, renommages, écarts), puis la commande qui l'affiche
(`--dry-run`) ou l'exécute par le service Dépôt, en un commit.

L'inventaire est synthétique, aux entreprises du persona : aucun nom réel.
"""

import asyncio
import datetime as dt
from pathlib import Path

import pytest
from detection_support import ClassementSimule
from historique_support import depot_historique, git
from sqlalchemy.orm import Session

from assistant_emploi.depot.fichiers import Envoi
from assistant_emploi.depot.port import CandidaturesPassees, DossierExistant
from assistant_emploi.depot.service import ServiceDepot
from assistant_emploi.evaluation.golden_set import importer_annonces, offres_du_golden_set
from assistant_emploi.horloge import PARIS, HorlogeReglable
from assistant_emploi.llm import SocleLLM
from assistant_emploi.llm.couts import JournalCouts
from assistant_emploi.messagerie.detection import detecter_transitions
from assistant_emploi.messagerie.factice import MessagerieFactice
from assistant_emploi.messagerie.releve import relever
from assistant_emploi.suivi.cache import lister_candidatures, mettre_a_jour_cache
from assistant_emploi.suivi.import_candidatures import main, planifier_import
from assistant_emploi.suivi.suggestions import actualiser_suggestions, lister_suggestions

AUJOURD_HUI = dt.date(2026, 12, 7)
EN_TETE = (
    "# Inventaire des Candidatures\n\n"
    "| Entreprise | Date | annonce.md | Lettre | Variante CV | Statut |\n"
    "|---|---|---|---|---|---|\n"
)


def _inventaire(*lignes: str) -> str:
    return EN_TETE + "".join(f"{ligne}\n" for ligne in lignes)


def _plan(inventaire: str, *dossiers: DossierExistant, annonces: dict[str, str] | None = None):
    return planifier_import(
        CandidaturesPassees(inventaire=inventaire, dossiers=list(dossiers)),
        annonces or {},
        sans_reponse_jours=30,
        aujourd_hui=AUJOURD_HUI,
    )


def _dossier(
    nom: str, premier_commit: dt.date | None = None, suivi: bool = False, importee: bool = False
):
    return DossierExistant(
        nom=nom, premier_commit=premier_commit, suivi=suivi or importee, importee=importee
    )


def test_une_candidature_recente_sans_reponse_est_importee_envoyee_avec_une_source_inconnue():
    plan = _plan(
        _inventaire("| Brumeval | 2026-11-20 | oui | non | cv_fr_data.tex | sans réponse |"),
        _dossier("Brumeval_2026-11-20", dt.date(2026, 11, 20)),
    )

    assert not plan.bloque
    [importee] = plan.imports
    assert importee.dossier == "Brumeval_2026-11-20"
    assert importee.renommer_en is None
    suivi = importee.suivi
    assert suivi.etat == "envoyee"
    assert suivi.drapeaux == ["importee"]
    assert suivi.offre.entreprise == "Brumeval"
    assert suivi.variante_cv == "cv_fr_data.tex"
    assert suivi.envoi == Envoi(date=dt.date(2026, 11, 20), source="inconnue")
    assert suivi.contacts == []
    assert [(e.type, e.vers) for e in suivi.evenements] == [
        ("changement_etat", "envoyee"),
        ("envoi", None),
    ]
    assert all(e.date == dt.date(2026, 11, 20) for e in suivi.evenements[:2])


def test_une_candidature_de_plus_de_trente_jours_sans_reponse_est_importee_sans_reponse():
    plan = _plan(
        _inventaire("| Brumeval | 2026-10-02 | oui | non | cv_fr_data.tex | sans réponse |"),
        _dossier("Brumeval_2026-10-02", dt.date(2026, 10, 2)),
    )

    [importee] = plan.imports
    assert importee.suivi.etat == "sans_reponse"
    assert importee.suivi.evenements[-1].type == "changement_etat"
    assert importee.suivi.evenements[-1].vers == "sans_reponse"
    # Comme si le délai avait couru : Envoi + sans_reponse_jours.
    assert importee.suivi.evenements[-1].date == dt.date(2026, 11, 1)


def test_un_refus_connu_est_importe_refusee_quelle_que_soit_sa_date():
    plan = _plan(
        _inventaire(
            "| Brumeval | 2026-11-25 | oui | non | cv_fr_data.tex | refus |",
            "| Cobaltix | 2026-09-02 | non | lettre.txt | cv_fr_ml.tex | Refus par email |",
        ),
        _dossier("Brumeval_2026-11-25", dt.date(2026, 11, 25)),
        _dossier("Cobaltix_2026-09-02", dt.date(2026, 9, 2)),
    )

    assert [i.suivi.etat for i in plan.imports] == ["refusee", "refusee"]
    assert [e.vers for e in plan.imports[1].suivi.evenements if e.type == "changement_etat"] == [
        "envoyee",
        "refusee",
    ]
    refus = plan.imports[1].suivi.evenements[-1]
    assert (refus.date, refus.note) == (AUJOURD_HUI, "date inconnue, importée")


def test_un_profil_transmis_devient_un_evenement_date_sans_changer_la_regle_des_trente_jours():
    statut = "profil transmis au recruteur le 2026-10-12, sans suite depuis"
    plan = _plan(
        _inventaire(f"| Cobaltix | 2026-10-01 | oui | non | cv_fr_ml.tex | {statut} |"),
        _dossier("Cobaltix_2026-10-01", dt.date(2026, 10, 1)),
    )

    [importee] = plan.imports
    assert importee.suivi.etat == "sans_reponse"
    [transmis] = [e for e in importee.suivi.evenements if e.type == "profil_transmis"]
    assert transmis.date == dt.date(2026, 10, 12)
    assert transmis.note == statut


def test_un_profil_transmis_suivi_d_un_refus_est_importe_refusee_avec_l_evenement():
    statut = "profil transmis au recruteur le 2026-11-24, refus le 2026-12-01"
    plan = _plan(
        _inventaire(f"| Cobaltix | 2026-11-20 | oui | non | cv_fr_ml.tex | {statut} |"),
        _dossier("Cobaltix_2026-11-20", dt.date(2026, 11, 20)),
    )

    [importee] = plan.imports
    assert importee.suivi.etat == "refusee"
    assert [e.type for e in importee.suivi.evenements] == [
        "changement_etat",
        "envoi",
        "profil_transmis",
        "changement_etat",
    ]


def test_chaque_ligne_va_au_dossier_de_son_entreprise_au_nom_normalise():
    plan = _plan(
        _inventaire(
            "| Atelier Nébulon | 2026-11-20 | oui | non | cv_fr_ml.tex | sans réponse |",
            "| Brumeval | 2026-11-21 | oui | non | cv_fr_data.tex | sans réponse |",
        ),
        _dossier("Brumeval_2026-11-21", dt.date(2026, 11, 21)),
        _dossier("atelier_nebulon_2026-11-20", dt.date(2026, 11, 20)),
    )

    assert {i.dossier: i.suivi.offre.entreprise for i in plan.imports} == {
        "atelier_nebulon_2026-11-20": "Atelier Nébulon",
        "Brumeval_2026-11-21": "Brumeval",
    }


def test_une_ligne_sans_dossier_et_un_dossier_sans_ligne_bloquent_l_import():
    plan = _plan(
        _inventaire(
            "| Brumeval | 2026-11-21 | oui | non | cv_fr_data.tex | sans réponse |",
            "| Ferrolis | 2026-11-22 | oui | non | cv_fr_data.tex | sans réponse |",
        ),
        _dossier("Brumeval_2026-11-21", dt.date(2026, 11, 21)),
        _dossier("Cobaltix_2026-11-23", dt.date(2026, 11, 23)),
    )

    assert plan.bloque
    assert plan.anomalies == [
        "ligne de l'inventaire sans dossier : Ferrolis",
        "dossier sans ligne dans l'inventaire : Cobaltix_2026-11-23",
    ]


def test_un_dossier_qui_a_deja_un_suivi_sans_ligne_d_inventaire_est_laisse_tel_quel():
    plan = _plan(
        _inventaire("| Brumeval | 2026-11-21 | oui | non | cv_fr_data.tex | sans réponse |"),
        _dossier("Brumeval_2026-11-21", dt.date(2026, 11, 21)),
        _dossier("Lumen-Analytics_2026-10-14", dt.date(2026, 10, 14), suivi=True),
    )

    assert not plan.bloque
    assert [i.dossier for i in plan.imports] == ["Brumeval_2026-11-21"]


def test_une_ligne_dont_le_dossier_a_deja_un_suivi_est_deja_importee_et_sautee():
    plan = _plan(
        _inventaire(
            "| Brumeval | 2026-11-21 | oui | non | cv_fr_data.tex | sans réponse |",
            "| Cobaltix | inconnue | oui | non | cv_fr_data.tex | sans réponse |",
        ),
        _dossier("Brumeval_2026-11-21", dt.date(2026, 11, 21), importee=True),
        _dossier("Cobaltix_2026-11-02", dt.date(2026, 11, 2), importee=True),
    )

    assert not plan.bloque
    assert plan.imports == []
    assert plan.deja_importees == ["Brumeval_2026-11-21", "Cobaltix_2026-11-02"]


def test_une_date_inconnue_prend_celle_du_premier_commit_du_dossier():
    plan = _plan(
        _inventaire("| Cobaltix | inconnue | oui | non | cv_fr_data.tex | sans réponse |"),
        _dossier("Cobaltix_2026-11-25", dt.date(2026, 11, 25)),
    )

    [importee] = plan.imports
    assert importee.suivi.envoi == Envoi(date=dt.date(2026, 11, 25), source="inconnue")


def test_seul_un_dossier_sans_date_est_renomme_avec_la_date_de_son_envoi():
    plan = _plan(
        _inventaire(
            "| Brumeval | 2026-11-21 | oui | non | cv_fr_data.tex | sans réponse |",
            "| Cobaltix | inconnue | oui | non | cv_fr_data.tex | sans réponse |",
        ),
        _dossier("Brumeval_2026-11-20", dt.date(2026, 11, 24)),
        _dossier("Cobaltix", dt.date(2026, 11, 26)),
    )

    assert {i.dossier: i.renommer_en for i in plan.imports} == {
        "Brumeval_2026-11-20": None,
        "Cobaltix": "Cobaltix_2026-11-26",
    }


def test_un_dossier_sans_date_ni_commit_dont_l_inventaire_ignore_la_date_bloque_l_import():
    plan = _plan(
        _inventaire("| Cobaltix | inconnue | oui | non | cv_fr_data.tex | sans réponse |"),
        _dossier("Cobaltix"),
    )

    assert plan.imports == []
    assert plan.anomalies == ["date d'Envoi introuvable (inventaire et git) : Cobaltix"]


def test_l_ecart_entre_la_date_du_nom_et_celle_du_premier_commit_est_signale_sans_bloquer():
    plan = _plan(
        _inventaire(
            "| Brumeval | 2026-11-20 | oui | non | cv_fr_data.tex | sans réponse |",
            "| Cobaltix | 2026-11-21 | oui | non | cv_fr_data.tex | sans réponse |",
        ),
        _dossier("Brumeval_2026-11-20", dt.date(2026, 11, 24)),
        _dossier("Cobaltix_2026-11-21", dt.date(2026, 11, 21)),
    )

    assert not plan.bloque
    assert plan.ecarts == [
        "Brumeval_2026-11-20 : date du nom 2026-11-20, premier commit le 2026-11-24 (nom gardé)"
    ]


ANNONCE = """# Analyste données — Brumeval

**Lieu** : Paris 9e, hybride
**Contrat** : CDI
**Source** : HelloWork

## Missions

- Construire des tableaux de bord.
"""


def test_l_intitule_et_la_source_de_l_offre_viennent_de_l_annonce_quand_elle_existe():
    plan = _plan(
        _inventaire(
            "| Brumeval | 2026-11-20 | oui | non | cv_fr_data.tex | sans réponse |",
            "| Cobaltix | 2026-11-21 | non | non | non | sans réponse |",
        ),
        _dossier("Brumeval_2026-11-20", dt.date(2026, 11, 20)),
        _dossier("Cobaltix_2026-11-21", dt.date(2026, 11, 21)),
        annonces={"Brumeval_2026-11-20": ANNONCE},
    )

    brumeval, cobaltix = (i.suivi for i in plan.imports)
    assert (brumeval.offre.intitule, brumeval.offre.source) == ("Analyste données", "HelloWork")
    assert brumeval.envoi.source == "inconnue"
    assert (cobaltix.offre.intitule, cobaltix.offre.source) == ("Intitulé inconnu", "inconnue")
    assert cobaltix.variante_cv is None


def test_un_statut_ou_une_date_illisible_bloque_l_import_au_lieu_d_inventer():
    plan = _plan(
        _inventaire(
            "| Brumeval | 2026-11-20 | oui | non | cv_fr_data.tex | entretien prévu |",
            "| Cobaltix | novembre | oui | non | cv_fr_data.tex | sans réponse |",
            "| Ferrolis | 2026-11-22 | oui | non | cv_fr_data.tex | profil transmis au recruteur |",
        ),
        _dossier("Brumeval_2026-11-20", dt.date(2026, 11, 20)),
        _dossier("Cobaltix_2026-11-21", dt.date(2026, 11, 21)),
        _dossier("Ferrolis_2026-11-22", dt.date(2026, 11, 22)),
    )

    assert plan.imports == []
    assert plan.anomalies == [
        "statut illisible pour Brumeval : « entretien prévu »",
        "date illisible pour Cobaltix : « novembre »",
        "date du profil transmis absente pour Ferrolis : « profil transmis au recruteur »",
    ]


def test_deux_candidatures_chez_la_meme_entreprise_se_departagent_par_la_date_du_dossier():
    plan = _plan(
        _inventaire(
            "| Brumeval | 2026-06-02 | oui | non | cv_fr_data.tex | refus |",
            "| Brumeval | 2026-11-20 | oui | non | cv_fr_data.tex | sans réponse |",
            "| Cobaltix | inconnue | oui | non | cv_fr_data.tex | sans réponse |",
        ),
        _dossier("Brumeval_2026-11-20", dt.date(2026, 11, 20)),
        _dossier("Brumeval_2026-06-02", dt.date(2026, 6, 2)),
        _dossier("Cobaltix_2026-03-01", dt.date(2026, 3, 1)),
        _dossier("Cobaltix_2026-04-01", dt.date(2026, 4, 1)),
    )

    assert {i.dossier: i.suivi.etat for i in plan.imports} == {
        "Brumeval_2026-06-02": "refusee",
        "Brumeval_2026-11-20": "envoyee",
    }
    assert plan.anomalies == [
        "ligne de l'inventaire ambiguë, plusieurs dossiers possibles : Cobaltix"
        " (Cobaltix_2026-03-01, Cobaltix_2026-04-01)",
        "dossier sans ligne dans l'inventaire : Cobaltix_2026-03-01",
        "dossier sans ligne dans l'inventaire : Cobaltix_2026-04-01",
    ]


def test_sans_inventaire_l_import_est_bloque():
    plan = planifier_import(
        CandidaturesPassees(inventaire=None, dossiers=[]),
        {},
        sans_reponse_jours=30,
        aujourd_hui=AUJOURD_HUI,
    )

    assert plan.anomalies == ["Candidatures/INVENTAIRE.md introuvable"]


# --- La commande, sur un Dépôt emploi à l'historique daté ------------------------------------

INVENTAIRE_PERSONA = """# Inventaire des Candidatures

Dates : date d'Envoi d'après l'historique git, « inconnue » sinon. Variante CV : exacte si
identifiée par son hash, « ≈ » si approchée par similarité.

| Entreprise | Date | annonce.md | Lettre | Variante CV | Statut |
|---|---|---|---|---|---|
| Brumeval | 2026-06-02 | oui | lettre.txt | cv_fr_data (hash 3f2a9c1) | refus |
| Cobaltix (via un cabinet) | inconnue | non | non | ≈ cv_fr_ml (similarité 0,82) | sans réponse |
| Ferrolis | 2026-11-20 | oui | Lettre de motivation Ferrolis.pdf | cv_fr_ml | sans réponse |
| Atelier Nébulon (cabinet) | 2026-10-01 | non | message.txt | cv_fr_ml | {profil} |
| Orbelia | inconnue | — (pas de dossier) | non | non | refus |

La plupart des Candidatures sont restées sans réponse. Les lettres en texte libre ne sont pas
des lettres LaTeX.
""".format(profil="profil transmis au recruteur le 2026-10-12, sans suite")
ANNONCE_BRUMEVAL = """# Brumeval — Analyste données (Paris 9e, 42-46 k€)

Source : HelloWork, publiée le 2026-05-28. Candidature par le formulaire du site.

## Missions

- Construire des tableaux de bord.
"""
HISTORIQUE = [
    (dt.date(2026, 6, 2), {"Candidatures/Brumeval_2026-06-02/annonce.md": ANNONCE_BRUMEVAL}),
    (dt.date(2026, 6, 20), {"Candidatures/Cobaltix/lettre.txt": "Madame, Monsieur,\n"}),
    (dt.date(2026, 10, 1), {"Candidatures/Atelier-Nebulon_2026-10-01/message.txt": "Bonjour,\n"}),
    (
        dt.date(2026, 11, 24),
        {"Candidatures/Ferrolis_2026-11-20/annonce.md": "# Ferrolis : Data Engineer - Big Data\n"},
    ),
    (
        dt.date(2026, 11, 30),
        {
            "Candidatures/INVENTAIRE.md": INVENTAIRE_PERSONA,
            "Candidatures/notes.md": "Un fichier à la racine, ignoré.\n",
        },
    ),
]
HORLOGE = HorlogeReglable(dt.datetime(2026, 12, 7, 9, tzinfo=PARIS))


@pytest.fixture
def distant(tmp_path) -> Path:
    return depot_historique(tmp_path, HISTORIQUE)


@pytest.fixture
def depot(tmp_path, distant) -> ServiceDepot:
    return ServiceDepot.ouvrir(tmp_path / "clone", distant)


def _commits(distant: Path) -> list[str]:
    return git(distant, "log", "--format=%s", "main").splitlines()


def test_le_dry_run_affiche_le_plan_et_n_ecrit_rien(depot, distant, capsys):
    avant = _commits(distant)

    code = main(["--dry-run"], depot=depot, horloge=HORLOGE)

    sortie = capsys.readouterr().out
    assert code == 0
    assert _commits(distant) == avant
    assert set(depot.suivis()) == {"Atelier-Quantique_2026-11-03", "Lumen-Analytics_2026-10-14"}
    for attendu in (
        "4 Candidatures à importer",
        "Atelier-Nebulon_2026-10-01 : sans réponse, Envoi le 2026-10-01,"
        " profil transmis le 2026-10-12 ; « Intitulé inconnu », Source de l'Offre inconnue",
        "Brumeval_2026-06-02 : refusée, Envoi le 2026-06-02 ; « Analyste données »,"
        " Source de l'Offre HelloWork",
        "Cobaltix → Cobaltix_2026-06-20 : sans réponse, Envoi le 2026-06-20",
        "Ferrolis_2026-11-20 : envoyée, Envoi le 2026-11-20 ; « Data Engineer - Big Data »",
        "Ferrolis_2026-11-20 : date du nom 2026-11-20, premier commit le 2026-11-24 (nom gardé)",
        "Non importables (sans dossier ni date) :\n  Orbelia : ni dossier ni date, non importée",
        "--dry-run : rien n'a été écrit",
    ):
        assert attendu in sortie


def test_l_import_reel_ecrit_toutes_les_candidatures_en_un_seul_commit(depot, distant, capsys):
    avant = _commits(distant)

    code = main([], depot=depot, horloge=HORLOGE)

    assert code == 0
    assert _commits(distant) == ["Import des Candidatures passées (4)", *avant]
    suivis = depot.suivis()
    assert {d: s.etat for d, s in suivis.items() if "importee" in s.drapeaux} == {
        "Atelier-Nebulon_2026-10-01": "sans_reponse",
        "Brumeval_2026-06-02": "refusee",
        "Cobaltix_2026-06-20": "sans_reponse",
        "Ferrolis_2026-11-20": "envoyee",
    }
    assert "Cobaltix" not in {d.nom for d in depot.candidatures_passees().dossiers}
    assert "4 Candidatures importées en un commit." in capsys.readouterr().out


def test_un_dossier_sans_ligne_fait_refuser_l_import_reel_que_le_dry_run_signale(tmp_path, capsys):
    sans_ligne = [*HISTORIQUE, (dt.date(2026, 12, 1), {"Candidatures/Quartzia/notes.md": "…\n"})]
    distant = depot_historique(tmp_path, sans_ligne)
    depot = ServiceDepot.ouvrir(tmp_path / "clone", distant)
    avant = _commits(distant)

    assert main(["--dry-run"], depot=depot, horloge=HORLOGE) == 1
    assert "dossier sans ligne dans l'inventaire : Quartzia" in capsys.readouterr().out
    assert main([], depot=depot, horloge=HORLOGE) == 1
    assert "Import refusé" in capsys.readouterr().out
    assert _commits(distant) == avant


def test_relancer_l_import_sur_un_depot_deja_importe_n_ecrit_rien(depot, distant, capsys):
    main([], depot=depot, horloge=HORLOGE)
    suivis, apres = depot.suivis(), _commits(distant)
    capsys.readouterr()

    code = main([], depot=depot, horloge=HorlogeReglable(dt.datetime(2027, 3, 1, tzinfo=PARIS)))

    sortie = capsys.readouterr().out
    assert code == 0
    assert _commits(distant) == apres
    assert depot.suivis() == suivis
    assert "Déjà importées, laissées telles quelles : 4" in sortie
    assert "Rien à importer." in sortie
    assert "0 Candidature" not in sortie


# --- Ce que l'import donne aux autres modules ------------------------------------------------


def test_le_cache_relit_les_candidatures_importees_sans_qu_aucune_suggestion_n_en_naisse(
    depot, engine
):
    mettre_a_jour_cache(depot, engine)  # le cache est à jour avant l'import
    main([], depot=depot, horloge=HORLOGE)

    assert mettre_a_jour_cache(depot, engine) == 4
    with Session(engine) as session:
        importees = {
            c.dossier: (c.etat, c.envoyee_le)
            for c in lister_candidatures(session)
            if c.dossier not in ("Atelier-Quantique_2026-11-03", "Lumen-Analytics_2026-10-14")
        }
    assert importees == {
        "Atelier-Nebulon_2026-10-01": ("sans_reponse", dt.date(2026, 10, 1)),
        "Brumeval_2026-06-02": ("refusee", dt.date(2026, 6, 2)),
        "Cobaltix_2026-06-20": ("sans_reponse", dt.date(2026, 6, 20)),
        "Ferrolis_2026-11-20": ("envoyee", dt.date(2026, 11, 20)),
    }
    # Le délai de Relance de Ferrolis (10 jours ouvrés) est échu au jour de l'import.
    assert actualiser_suggestions(depot, engine, HORLOGE) == 0
    with Session(engine) as session:
        assert lister_suggestions(session) == []


ECHANGE_FERROLIS = b"""From: Candidat Synthetique <candidat@example.com>
To: Recrutement <recrutement@ferrolis.example.org>
Subject: Question sur ma candidature
Date: Tue, 01 Dec 2026 10:00:00 +0100
Message-ID: <echange-ferrolis@example.com>
MIME-Version: 1.0
Content-Type: text/plain; charset=utf-8

Bonjour, une question sur ma candidature.
"""


def test_la_detection_ne_relit_pas_apres_l_import_un_email_deja_lu_sans_candidature(depot, engine):
    boite = MessagerieFactice()
    boite.deposer("Sent", ECHANGE_FERROLIS)
    socle = SocleLLM(ClassementSimule(), JournalCouts(engine))
    avant_import = HorlogeReglable(dt.datetime(2026, 12, 3, 9, tzinfo=PARIS))
    relever(boite, engine, avant_import)
    assert asyncio.run(detecter_transitions(depot, engine, socle, avant_import)) == 0

    main([], depot=depot, horloge=HORLOGE)
    mettre_a_jour_cache(depot, engine)
    relever(boite, engine, HORLOGE)

    assert asyncio.run(detecter_transitions(depot, engine, socle, HORLOGE)) == 0
    with Session(engine) as session:
        assert lister_suggestions(session) == []


def test_l_import_des_annonces_lit_les_suivis_importes(depot, engine):
    main([], depot=depot, horloge=HORLOGE)

    with Session(engine) as session, session.begin():
        rapport = importer_annonces(session, depot, HORLOGE)
        offres = {o.id_golden: (o.titre, o.entreprise) for o in offres_du_golden_set(session)}

    assert {"brumeval_2026_06_02", "ferrolis_2026_11_20"} <= set(rapport.ajoutees)
    assert offres["brumeval_2026_06_02"] == ("Analyste données", "Brumeval")
    assert offres["ferrolis_2026_11_20"] == ("Data Engineer - Big Data", "Ferrolis")
    assert rapport.ignorees == {
        "Atelier-Nebulon_2026-10-01": "suivi.yaml sans annonce.md",
        "Cobaltix_2026-06-20": "suivi.yaml sans annonce.md",
    }


def test_la_precision_entre_parentheses_de_l_entreprise_est_ignoree_et_absente_du_suivi():
    plan = _plan(
        _inventaire(
            "| Ferrolis (cabinet) | 2026-11-20 | oui | non | cv_fr_ml | sans réponse |",
            "| Cobaltix (via un cabinet) | 2026-11-21 | oui | non | cv_fr_ml | sans réponse |",
        ),
        _dossier("Ferrolis_2026-11-20", dt.date(2026, 11, 20)),
        _dossier("Cobaltix_2026-11-21", dt.date(2026, 11, 21)),
    )

    assert not plan.bloque
    assert {i.dossier: i.suivi.offre.entreprise for i in plan.imports} == {
        "Ferrolis_2026-11-20": "Ferrolis",
        "Cobaltix_2026-11-21": "Cobaltix",
    }


def test_l_intitule_se_lit_dans_les_deux_ordres_du_titre_et_ne_vaut_jamais_l_entreprise():
    annonces = {
        "Brumeval_2026-11-20": "# Brumeval — Analyste données (Paris 9e, 42-46 k€)\n",
        "Cobaltix_2026-11-21": "# Cobaltix : Data Engineer - Big Data\n",
        "Ferrolis_2026-11-22": "# Data Engineer - Big Data — Ferrolis\n",
        "Orbelia_2026-11-23": "# Orbelia (cabinet)\n\nTexte de l'annonce.\n",
    }
    plan = _plan(
        _inventaire(
            *(
                f"| {nom} | 2026-11-2{rang} | oui | non | non | sans réponse |"
                for rang, nom in enumerate(("Brumeval", "Cobaltix", "Ferrolis", "Orbelia"))
            )
        ),
        *(_dossier(dossier, dt.date(2026, 11, 20 + rang)) for rang, dossier in enumerate(annonces)),
        annonces=annonces,
    )

    assert {i.dossier: i.suivi.offre.intitule for i in plan.imports} == {
        "Brumeval_2026-11-20": "Analyste données",
        "Cobaltix_2026-11-21": "Data Engineer - Big Data",
        "Ferrolis_2026-11-22": "Data Engineer - Big Data",
        "Orbelia_2026-11-23": "Intitulé inconnu",
    }


def test_la_source_de_l_offre_ne_garde_que_la_source_de_la_ligne_de_l_annonce():
    annonces = {
        "Brumeval_2026-11-20": "# Brumeval — Analyste\n\nSource : HelloWork, publiée le 2026-11-02."
        " Candidature par le site.\n",
        "Cobaltix_2026-11-21": "# Cobaltix — Analyste\n\n**Source :** Welcome to the Jungle\n",
        "Ferrolis_2026-11-22": "# Ferrolis — Analyste\n\n**Source** : hellowork.com (alerte)\n",
    }
    plan = _plan(
        _inventaire(
            *(
                f"| {nom} | 2026-11-2{rang} | oui | non | non | sans réponse |"
                for rang, nom in enumerate(("Brumeval", "Cobaltix", "Ferrolis"))
            )
        ),
        *(_dossier(dossier, dt.date(2026, 11, 20 + rang)) for rang, dossier in enumerate(annonces)),
        annonces=annonces,
    )

    assert {i.dossier: i.suivi.offre.source for i in plan.imports} == {
        "Brumeval_2026-11-20": "HelloWork",
        "Cobaltix_2026-11-21": "Welcome to the Jungle",
        "Ferrolis_2026-11-22": "hellowork.com",
    }


def test_une_ligne_sans_dossier_ni_date_est_non_importable_sans_bloquer_l_import():
    plan = _plan(
        _inventaire(
            "| Brumeval | 2026-11-21 | oui | non | non | sans réponse |",
            "| Orbelia | inconnue | — (pas de dossier) | non | non | refus |",
        ),
        _dossier("Brumeval_2026-11-21", dt.date(2026, 11, 21)),
    )

    assert not plan.bloque
    assert [i.dossier for i in plan.imports] == ["Brumeval_2026-11-21"]
    assert plan.non_importables == ["Orbelia : ni dossier ni date, non importée"]
    assert "Non importables (sans dossier ni date) :\n  Orbelia" in plan.texte()


def test_seules_les_variantes_cv_exactes_sont_gardees():
    cellules = {
        "Brumeval": "cv_fr_data",
        "Cobaltix": "cv_fr_ml (hash 3f2a9c1)",
        "Ferrolis": "≈ cv_fr_ml (similarité 0,82)",
        "Orbelia": "cv_fr_ml / cv_fr_data",
    }
    plan = _plan(
        _inventaire(
            *(
                f"| {nom} | 2026-11-2{rang} | oui | non | {cellule} | sans réponse |"
                for rang, (nom, cellule) in enumerate(cellules.items())
            )
        ),
        *(
            _dossier(f"{nom}_2026-11-2{rang}", dt.date(2026, 11, 20 + rang))
            for rang, nom in enumerate(cellules)
        ),
    )

    assert {i.suivi.offre.entreprise: i.suivi.variante_cv for i in plan.imports} == {
        "Brumeval": "cv_fr_data",
        "Cobaltix": "cv_fr_ml",
        "Ferrolis": None,
        "Orbelia": None,
    }


def test_un_profil_transmis_sans_refus_n_est_pas_refusee():
    plan = _plan(
        _inventaire(
            "| Brumeval | 2026-11-20 | oui | non | non"
            " | profil transmis au recruteur le 2026-11-24, pas de refus |",
            "| Cobaltix | 2026-11-21 | oui | non | non"
            " | profil transmis au recruteur le 2026-11-25, sans refus à ce jour |",
        ),
        _dossier("Brumeval_2026-11-20", dt.date(2026, 11, 20)),
        _dossier("Cobaltix_2026-11-21", dt.date(2026, 11, 21)),
    )

    assert [i.suivi.etat for i in plan.imports] == ["envoyee", "envoyee"]


def test_un_profil_transmis_anterieur_a_l_envoi_est_signale():
    plan = _plan(
        _inventaire(
            "| Brumeval | 2026-11-20 | oui | non | non"
            " | profil transmis au recruteur le 2026-11-10 |"
        ),
        _dossier("Brumeval_2026-11-20", dt.date(2026, 11, 20)),
    )

    assert not plan.bloque
    assert plan.ecarts == [
        "Brumeval_2026-11-20 : profil transmis le 2026-11-10, avant l'Envoi du 2026-11-20"
    ]


def test_les_ecarts_des_dossiers_arrives_dans_un_meme_commit_tiennent_en_une_ligne():
    noms = ("Brumeval", "Cobaltix", "Ferrolis")
    plan = _plan(
        _inventaire(
            *(
                f"| {n} | 2026-10-0{r} | oui | non | non | sans réponse |"
                for r, n in enumerate(noms, 1)
            ),
            "| Orbelia | 2026-11-20 | oui | non | non | sans réponse |",
        ),
        *(_dossier(f"{n}_2026-10-0{r}", dt.date(2026, 11, 30)) for r, n in enumerate(noms, 1)),
        _dossier("Orbelia_2026-11-20", dt.date(2026, 11, 22)),
    )

    assert plan.ecarts == [
        "3 dossiers ont leur premier commit le 2026-11-30 (ajout groupé), noms gardés :"
        " Brumeval_2026-10-01, Cobaltix_2026-10-02, Ferrolis_2026-10-03",
        "Orbelia_2026-11-20 : date du nom 2026-11-20, premier commit le 2026-11-22 (nom gardé)",
    ]


def test_une_candidature_creee_par_l_assistant_n_est_jamais_rapprochee_d_une_ligne():
    ligne = "| Cobaltix | inconnue | oui | non | non | refus |"
    assistant = _dossier("Cobaltix_2026-11-01", dt.date(2026, 11, 1), suivi=True)

    premier_import = _plan(_inventaire(ligne), _dossier("Cobaltix", dt.date(2026, 5, 3)), assistant)
    importee = DossierExistant(
        nom="Cobaltix_2026-05-03", premier_commit=dt.date(2026, 5, 3), suivi=True, importee=True
    )
    rejeu = _plan(_inventaire(ligne), importee, assistant)

    assert not premier_import.bloque
    assert [i.dossier for i in premier_import.imports] == ["Cobaltix"]
    assert not rejeu.bloque
    assert rejeu.deja_importees == ["Cobaltix_2026-05-03"]


def test_un_titre_qui_ne_donne_que_l_entreprise_et_une_precision_n_a_pas_d_intitule():
    annonces = {
        "Brumeval_2026-11-20": "# Brumeval (recruteuse : Camille Martin), client grande banque\n",
        "Cobaltix_2026-11-21": "# Poste : Data Engineer — Cobaltix\n",
        "Ferrolis_2026-11-22": "# Ferrolis — ML Engineer — Lyon\n",
    }
    plan = _plan(
        _inventaire(
            *(
                f"| {nom} | 2026-11-2{rang} | oui | non | non | sans réponse |"
                for rang, nom in enumerate(("Brumeval", "Cobaltix", "Ferrolis"))
            )
        ),
        *(_dossier(dossier, dt.date(2026, 11, 20 + rang)) for rang, dossier in enumerate(annonces)),
        annonces=annonces,
    )

    assert {i.dossier: i.suivi.offre.intitule for i in plan.imports} == {
        "Brumeval_2026-11-20": "Intitulé inconnu",
        "Cobaltix_2026-11-21": "Poste : Data Engineer",
        "Ferrolis_2026-11-22": "ML Engineer — Lyon",
    }


def test_une_source_qui_n_est_pas_un_site_devient_inconnue():
    annonces = {
        "Brumeval_2026-11-20": "# Brumeval — Analyste\n\nSource : annonce collée le 3 mars 2026."
        " Lien perdu.\n",
        "Cobaltix_2026-11-21": "# Cobaltix — Analyste\n\nSource : annonce collée depuis le site\n",
        "Ferrolis_2026-11-22": "# Ferrolis — Analyste\n\nSource : Welcome to the Jungle\n",
    }
    plan = _plan(
        _inventaire(
            *(
                f"| {nom} | 2026-11-2{rang} | oui | non | non | sans réponse |"
                for rang, nom in enumerate(("Brumeval", "Cobaltix", "Ferrolis"))
            )
        ),
        *(_dossier(dossier, dt.date(2026, 11, 20 + rang)) for rang, dossier in enumerate(annonces)),
        annonces=annonces,
    )

    assert {i.dossier: i.suivi.offre.source for i in plan.imports} == {
        "Brumeval_2026-11-20": "inconnue",
        "Cobaltix_2026-11-21": "inconnue",
        "Ferrolis_2026-11-22": "Welcome to the Jungle",
    }


def test_un_push_refuse_est_annonce_comme_tel(depot, distant, capsys):
    hook = distant / "hooks" / "pre-receive"
    hook.write_text("#!/bin/sh\nexit 1\n")
    hook.chmod(0o755)

    code = main([], depot=depot, horloge=HORLOGE)

    sortie = capsys.readouterr().out
    assert code == 0
    assert "4 Candidatures importées en un commit, pas encore poussé" in sortie


def test_une_variante_identifiee_par_son_hash_est_gardee_et_un_rapprochement_jamais():
    cellules = {
        "Brumeval": "cv_fr_data v2 (hash 3f2a9c1)",
        "Cobaltix": "cv_fr_ml (≈ similarité 0,82)",
        "Ferrolis": "`cv_fr_ml` (hash 9b1e004)",
    }
    plan = _plan(
        _inventaire(
            *(
                f"| {nom} | 2026-11-2{rang} | oui | non | {cellule} | sans réponse |"
                for rang, (nom, cellule) in enumerate(cellules.items())
            )
        ),
        *(
            _dossier(f"{nom}_2026-11-2{rang}", dt.date(2026, 11, 20 + rang))
            for rang, nom in enumerate(cellules)
        ),
    )

    assert {i.suivi.offre.entreprise: i.suivi.variante_cv for i in plan.imports} == {
        "Brumeval": "cv_fr_data",
        "Cobaltix": None,
        "Ferrolis": "cv_fr_ml",
    }


@pytest.mark.parametrize(
    "statut",
    [
        "profil transmis au recruteur le 2026-11-24, pas encore de refus",
        "profil transmis au recruteur le 2026-11-24, ni réponse ni refus",
        "profil transmis au recruteur le 2026-11-24, refus ?",
    ],
)
def test_seul_un_refus_affirme_rend_la_candidature_refusee(statut):
    plan = _plan(
        _inventaire(f"| Brumeval | 2026-11-20 | oui | non | non | {statut} |"),
        _dossier("Brumeval_2026-11-20", dt.date(2026, 11, 20)),
    )

    assert [i.suivi.etat for i in plan.imports] == ["envoyee"]
