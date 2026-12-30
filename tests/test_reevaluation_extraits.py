"""La réévaluation des Offres jugées sur un extrait (#112) : quand le texte retenu d'une Offre passe
de partiel à complet après une Adéquation faite sur l'extrait (`texte_complet` faux), l'Offre est
remise en file pour une nouvelle Adéquation, la nuit, au plus un plafond d'Offres par passage.
De même pour une Offre jugée sans aucun texte, que l'ATS complète ensuite (#151).

Les seams : ce qui apporte un texte complet (`enregistrer_offre`, `completer_offre`, la lecture
LinkedIn), la sélection `offres_jugees_sur_un_extrait`, rejouée depuis l'état de la base, et la
tâche planifiée qui met la réévaluation en file.
"""

import asyncio
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from procrastinate import App
from procrastinate.testing import InMemoryConnector
from rattrapage_texte_support import au_golden_set, message_d_alerte
from sqlalchemy.orm import Session

from assistant_emploi.adequation.models import Adequation
from assistant_emploi.collecte.ats.enrichissement import completer_offre
from assistant_emploi.collecte.linkedin_texte import TexteLinkedIn, appliquer_texte_linkedin
from assistant_emploi.collecte.models import Apparition, OffreCanonique
from assistant_emploi.collecte.service import enregistrer_offre
from assistant_emploi.collecte.vocabulaire import INCONNUS
from assistant_emploi.config import Settings
from assistant_emploi.db import get_engine
from assistant_emploi.exploitation.heartbeats import Heartbeats
from assistant_emploi.horloge import PARIS, HorlogeReglable
from assistant_emploi.suivi.models import CandidatureEnCache, OffreTriee
from assistant_emploi.travaux import NOM_TRAVAIL_ALERTE_IMMEDIATE
from assistant_emploi.worker.app import construire_app
from assistant_emploi.worker.planification import (
    TACHES_PLANIFIEES,
    FenetreDeSauvegardeError,
    tache_reevaluation_extraits,
)
from assistant_emploi.worker.rattrapage import (
    offres_jugees_sur_un_extrait,
    remettre_en_file_les_offres_jugees_sur_un_extrait,
)

VUE_LE = datetime(2026, 12, 2, 9, 0, tzinfo=UTC)
EXTRAIT = "Nous recherchons un Data Scientist junior pour rejoindre notre équipe…"
TEXTE_COMPLET = "Le texte complet de l'annonce, avec le profil recherché et la stack."


def _vue_dans_une_alerte_france_travail(
    engine, numero: int = 1, *, texte_complet: bool | None = False
) -> int:
    """Une Offre vue dans une alerte France Travail (texte partiel), et son Adéquation terminée,
    faite sur cet extrait (`texte_complet` faux) ; sans Adéquation si `texte_complet` est `None`
    (Pré-tri seul)."""
    with Session(engine) as session, session.begin():
        offre = enregistrer_offre(
            session,
            source="francetravail",
            vue_le=VUE_LE,
            entreprise=f"Entreprise {numero}",
            titre="Data Scientist junior (H/F)",
            ville="Lyon",
            url=f"https://candidat.francetravail.fr/offres/recherche/detail/{numero}ABCDE",
            texte=EXTRAIT,
            texte_partiel=True,
        ).offre
        session.add(_adequation(offre.id, datetime(2026, 12, 2, 10, 0, tzinfo=UTC), texte_complet))
        return offre.id


def _adequation(offre_id: int, evaluee_le: datetime, texte_complet: bool | None) -> Adequation:
    """Une Adéquation terminée ; sans Adéquation complète (éliminée au Pré-tri) si
    `texte_complet` est `None`."""
    complete = texte_complet is not None
    return Adequation(
        offre_id=offre_id,
        evaluee_le=evaluee_le,
        etape="terminee",
        version_prompt_pre_tri="v1",
        modele_pre_tri="faux",
        estimation=70,
        champs={},
        eliminations=[],
        etape_elimination=None if complete else "pre_tri",
        version_prompt="v1" if complete else None,
        modele="faux" if complete else None,
        texte_complet=texte_complet if complete else None,
        verdict="passer" if complete else None,
        score=0.4 if complete else None,
        alerte_immediate=False,
    )


def _revue_sur_linkedin(
    engine, numero: int = 1, *, texte: str | None = TEXTE_COMPLET, partiel: bool = False
) -> int:
    """La même Offre, revue ensuite avec un texte (complet par défaut)."""
    with Session(engine) as session, session.begin():
        return enregistrer_offre(
            session,
            source="linkedin",
            vue_le=datetime(2026, 12, 5, 9, 0, tzinfo=UTC),
            entreprise=f"Entreprise {numero}",
            titre="Data Scientist junior (H/F)",
            ville="Lyon",
            url=f"https://www.linkedin.com/jobs/view/40000000{numero:02d}/",
            texte=texte,
            texte_partiel=partiel,
        ).offre.id


def test_une_offre_jugee_sur_un_extrait_puis_revue_avec_son_texte_complet_est_a_reevaluer(engine):
    offre_id = _vue_dans_une_alerte_france_travail(engine)
    assert offres_jugees_sur_un_extrait(engine) == []

    assert _revue_sur_linkedin(engine) == offre_id

    assert offres_jugees_sur_un_extrait(engine) == [offre_id]


def test_le_texte_complet_de_l_ats_rend_l_offre_a_reevaluer(engine):
    offre_id = _vue_dans_une_alerte_france_travail(engine)
    with Session(engine) as session, session.begin():
        offre = session.get_one(OffreCanonique, offre_id)
        apparition = Apparition(
            offre=offre, source="greenhouse", url="https://boards.greenhouse.io/x/jobs/1",
            vue_le=VUE_LE,
        )  # fmt: skip
        session.add(apparition)
        completer_offre(offre, apparition, texte=TEXTE_COMPLET, lieu=None, champs=INCONNUS)

    assert offres_jugees_sur_un_extrait(engine) == [offre_id]


def test_le_texte_lu_sur_la_page_linkedin_rend_l_offre_a_reevaluer(engine):
    offre_id = _vue_dans_une_alerte_france_travail(engine)
    assert _revue_sur_linkedin(engine, texte=None) == offre_id  # l'alerte LinkedIn, sans texte
    assert offres_jugees_sur_un_extrait(engine) == []

    with Session(engine) as session, session.begin():
        appliquer_texte_linkedin(
            session.get_one(OffreCanonique, offre_id),
            "https://www.linkedin.com/jobs/view/4000000001/",
            TexteLinkedIn(TEXTE_COMPLET),
            datetime(2026, 12, 6, 2, 15, tzinfo=UTC),
        )

    assert offres_jugees_sur_un_extrait(engine) == [offre_id]


def test_un_nouvel_extrait_ne_rend_pas_l_offre_a_reevaluer(engine):
    _vue_dans_une_alerte_france_travail(engine)

    plus_long = "Un autre extrait, plus long que le premier. " * 3
    _revue_sur_linkedin(engine, texte=plus_long, partiel=True)

    assert offres_jugees_sur_un_extrait(engine) == []


def test_une_offre_jugee_sur_son_texte_complet_n_est_jamais_reevaluee(engine):
    _vue_dans_une_alerte_france_travail(engine, texte_complet=True)  # données d'avant #109
    _vue_dans_une_alerte_france_travail(engine, 2, texte_complet=None)  # éliminée au Pré-tri

    _revue_sur_linkedin(engine)
    _revue_sur_linkedin(engine, 2)

    assert offres_jugees_sur_un_extrait(engine) == []


def test_l_offre_sort_de_la_selection_des_que_sa_reevaluation_a_vu_le_texte_complet(engine):
    offre_id = _vue_dans_une_alerte_france_travail(engine)
    _revue_sur_linkedin(engine)
    with Session(engine) as session, session.begin():
        session.add(_adequation(offre_id, datetime(2026, 12, 6, tzinfo=UTC), texte_complet=True))

    assert offres_jugees_sur_un_extrait(engine) == []


def test_les_plus_recentes_d_abord(engine):
    anciennes = [_vue_dans_une_alerte_france_travail(engine, n) for n in (1, 2)]
    for n in (1, 2):
        _revue_sur_linkedin(engine, n)

    assert offres_jugees_sur_un_extrait(engine) == sorted(anciennes, reverse=True)


@pytest.mark.parametrize("origine", ["candidature", "alerte", "tirage"])
def test_une_offre_du_golden_set_n_est_pas_touchee(engine, origine):
    offre_id = _vue_dans_une_alerte_france_travail(engine)
    _revue_sur_linkedin(engine)
    au_golden_set(engine, offre_id, origine=origine)

    assert offres_jugees_sur_un_extrait(engine) == []


@pytest.mark.parametrize("decision", ["ecartee", "postulee", "ignoree"])
def test_une_offre_deja_decidee_dans_le_tri_n_est_pas_reevaluee(engine, decision):
    offre_id = _vue_dans_une_alerte_france_travail(engine)
    _revue_sur_linkedin(engine)
    with Session(engine) as session, session.begin():
        session.add(OffreTriee(offre_id=offre_id, decision=decision, decidee_le=VUE_LE))

    assert offres_jugees_sur_un_extrait(engine) == []


def test_une_offre_remise_a_plus_tard_reste_a_reevaluer(engine):
    offre_id = _vue_dans_une_alerte_france_travail(engine)
    _revue_sur_linkedin(engine)
    with Session(engine) as session, session.begin():
        session.add(OffreTriee(offre_id=offre_id, decision="plus_tard", decidee_le=VUE_LE))

    assert offres_jugees_sur_un_extrait(engine) == [offre_id]


def test_une_offre_qui_a_sa_candidature_n_est_pas_reevaluee(engine):
    offre_id = _vue_dans_une_alerte_france_travail(engine)
    _revue_sur_linkedin(engine)
    with Session(engine) as session, session.begin():
        session.add(
            CandidatureEnCache(
                dossier="Entreprise-1_2026-12-05", offre_id=offre_id, etat="en_preparation",
                entreprise="Entreprise 1", entreprise_normalisee="entreprise 1",
                intitule="Data Scientist junior",
            )
        )  # fmt: skip

    assert offres_jugees_sur_un_extrait(engine) == []


class PipelineAlertant:
    """Le pipeline d'Adéquation factice, sans LLM : toute Adéquation qu'il rend appellerait une
    Alerte immédiate, si le travail ne reconnaissait pas la réévaluation."""

    def __init__(self) -> None:
        self.appels: list[tuple[int, bool]] = []

    async def evaluer(self, offre_id: int, reevaluer: bool = False):
        self.appels.append((offre_id, reevaluer))
        return SimpleNamespace(alerte_immediate=True)


@pytest.fixture
def worker(engine):
    get_engine.cache_clear()  # le worker lit la base de test (`DATABASE_URL`)
    yield
    get_engine.cache_clear()


def _passer_la_tache(engine, reglages: Settings) -> tuple[PipelineAlertant, Heartbeats, dict]:
    connector = InMemoryConnector()
    heartbeats = Heartbeats(engine, HorlogeReglable(datetime(2026, 12, 6, 4, 30, tzinfo=PARIS)))
    tache = tache_reevaluation_extraits(reglages)
    pipeline = PipelineAlertant()
    app = construire_app(connector, heartbeats, (tache,), pipeline_adequation=lambda: pipeline)

    async def scenario():
        async with App(connector=connector).open_async():
            await app.configure_task(name=f"planifiee.{tache.nom}").defer_async(timestamp=0)
        await app.run_worker_async(wait=False, install_signal_handlers=False)

    asyncio.run(scenario())
    return pipeline, heartbeats, connector.jobs


def test_la_tache_remet_en_file_la_reevaluation_sans_notification(engine, worker):
    offre_id = _vue_dans_une_alerte_france_travail(engine)
    _revue_sur_linkedin(engine)

    pipeline, heartbeats, travaux = _passer_la_tache(engine, Settings(_env_file=None))

    assert pipeline.appels == [(offre_id, True)]
    assert not [t for t in travaux.values() if t["task_name"] == NOM_TRAVAIL_ALERTE_IMMEDIATE]
    assert heartbeats.derniere_reussite("reevaluation_extraits") is not None


def test_au_plus_le_plafond_par_passage_les_plus_recentes_d_abord(engine, worker):
    offres = [_vue_dans_une_alerte_france_travail(engine, n) for n in (1, 2, 3)]
    for n in (1, 2, 3):
        _revue_sur_linkedin(engine, n)

    pipeline, _, _ = _passer_la_tache(
        engine, Settings(_env_file=None, reevaluation_extraits_plafond=2)
    )

    assert pipeline.appels == [(offres[2], True), (offres[1], True)]


def test_rejouee_avant_la_reevaluation_elle_ne_met_rien_en_file_deux_fois(engine):
    offre_id = _vue_dans_une_alerte_france_travail(engine)
    _revue_sur_linkedin(engine)
    connector = InMemoryConnector()
    app = App(connector=connector)

    async def deux_passages() -> list[int]:
        async with app.open_async():
            return [
                await remettre_en_file_les_offres_jugees_sur_un_extrait(app, engine, plafond=5),
                await remettre_en_file_les_offres_jugees_sur_un_extrait(app, engine, plafond=5),
            ]

    assert asyncio.run(deux_passages()) == [1, 0]
    [travail] = connector.jobs.values()
    assert travail["args"] == {"offre_id": offre_id, "reevaluer": True}
    assert offres_jugees_sur_un_extrait(engine) == [offre_id]  # toujours là, pour un rattrapage


def test_la_tache_est_planifiee_la_nuit_et_refusee_dans_la_fenetre_de_sauvegarde():
    [tache] = [t for t in TACHES_PLANIFIEES if t.nom == "reevaluation_extraits"]
    assert tache.cron == Settings(_env_file=None).reevaluation_extraits_cron == "30 4 * * *"

    with pytest.raises(FenetreDeSauvegardeError):
        tache_reevaluation_extraits(
            Settings(_env_file=None, reevaluation_extraits_cron="0 4 * * *")
        )


def test_une_offre_jugee_sur_son_seul_resume_n_est_pas_de_ce_mecanisme(engine):
    """Sans extrait ni texte d'ATS (#151), `texte_complet` faux veut dire « sur le résumé » : les
    Offres d'alerte LinkedIn (rattrapage de #105), par exemple, n'en sont pas."""
    with Session(engine) as session, session.begin():
        offre = enregistrer_offre(
            session, source="linkedin", vue_le=VUE_LE, entreprise="Entreprise 1",
            titre="Data Scientist junior (H/F)", ville="Lyon",
            url="https://www.linkedin.com/jobs/view/4000000001/",
        ).offre  # fmt: skip
        offre.apparitions[0].message_releve_id = message_d_alerte(session)
        session.add(_adequation(offre.id, datetime(2026, 12, 2, 10, 0, tzinfo=UTC), False))
        appliquer_texte_linkedin(
            offre,
            "https://www.linkedin.com/jobs/view/4000000001/",
            TexteLinkedIn(TEXTE_COMPLET),
            datetime(2026, 12, 6, 2, 15, tzinfo=UTC),
        )

    assert offres_jugees_sur_un_extrait(engine) == []


# --- Offres jugées sans aucun texte, que l'ATS complète ensuite (#151) --------------------------


def _jugee_sans_texte(engine, *, source: str = "hellowork", alerte: bool = True) -> int:
    """Une Offre d'alerte sans aucun texte, et son Adéquation terminée, faite sur son résumé."""
    urls = {
        "hellowork": "https://www.hellowork.com/fr-fr/emplois/1.html",
        "linkedin": "https://www.linkedin.com/jobs/view/4000000001/",
    }
    with Session(engine) as session, session.begin():
        offre = enregistrer_offre(
            session, source=source, vue_le=VUE_LE, entreprise="Acme",
            titre="Data Scientist junior - M H/F", ville="Ville de Paris", url=urls[source],
        ).offre  # fmt: skip
        if alerte:
            offre.apparitions[0].message_releve_id = message_d_alerte(session)
        session.add(_adequation(offre.id, datetime(2026, 12, 2, 10, 0, tzinfo=UTC), False))
        return offre.id


def _vue_sur_l_ats(engine, *, texte: str | None = TEXTE_COMPLET) -> int:
    """La même Offre, trouvée ensuite par le polling sur le board de son Entreprise cible, dont
    les URL de candidature mènent au site de l'entreprise."""
    with Session(engine) as session, session.begin():
        return enregistrer_offre(
            session, source="greenhouse", vue_le=datetime(2026, 12, 5, 9, 0, tzinfo=UTC),
            entreprise="Acme", titre="Data Scientist junior (x/f/m)", ville="Paris",
            url="https://careers.acme.example/jobs/1", cle_ats="greenhouse:acme:1", texte=texte,
        ).offre.id  # fmt: skip


def test_une_offre_jugee_sans_texte_est_reevaluee_la_nuit_quand_l_ats_apporte_le_texte(
    engine, worker
):
    offre_id = _jugee_sans_texte(engine)
    assert offres_jugees_sur_un_extrait(engine) == []
    assert _vue_sur_l_ats(engine) == offre_id

    pipeline, _, travaux = _passer_la_tache(engine, Settings(_env_file=None))

    assert pipeline.appels == [(offre_id, True)]
    assert not [t for t in travaux.values() if t["task_name"] == NOM_TRAVAIL_ALERTE_IMMEDIATE]


def test_une_offre_jugee_sans_texte_compte_dans_le_plafond(engine, worker):
    _vue_dans_une_alerte_france_travail(engine)
    _revue_sur_linkedin(engine)
    sans_texte = _jugee_sans_texte(engine)
    _vue_sur_l_ats(engine)

    pipeline, _, _ = _passer_la_tache(
        engine, Settings(_env_file=None, reevaluation_extraits_plafond=1)
    )

    assert pipeline.appels == [(sans_texte, True)]


def test_l_ats_qui_n_apporte_aucun_texte_ne_rend_pas_l_offre_a_reevaluer(engine):
    offre_id = _jugee_sans_texte(engine)
    assert _vue_sur_l_ats(engine, texte=None) == offre_id

    assert offres_jugees_sur_un_extrait(engine) == []


def test_reevaluee_sur_le_texte_de_l_ats_elle_sort_de_la_selection(engine):
    offre_id = _jugee_sans_texte(engine)
    _vue_sur_l_ats(engine)
    with Session(engine) as session, session.begin():
        session.add(_adequation(offre_id, datetime(2026, 12, 6, tzinfo=UTC), texte_complet=True))

    assert offres_jugees_sur_un_extrait(engine) == []


@pytest.mark.parametrize("cas", ["golden", "decidee", "candidature"])
def test_jugee_sans_texte_mais_non_reevaluable_elle_n_est_pas_reprise(engine, cas):
    offre_id = _jugee_sans_texte(engine)
    _vue_sur_l_ats(engine)
    assert offres_jugees_sur_un_extrait(engine) == [offre_id]

    if cas == "golden":
        au_golden_set(engine, offre_id, origine="alerte")
    else:
        with Session(engine) as session, session.begin():
            session.add(
                OffreTriee(offre_id=offre_id, decision="ecartee", decidee_le=VUE_LE)
                if cas == "decidee"
                else CandidatureEnCache(
                    dossier="Acme_2026-12-05", offre_id=offre_id, etat="en_preparation",
                    entreprise="Acme", entreprise_normalisee="acme",
                    intitule="Data Scientist junior",
                )
            )  # fmt: skip

    assert offres_jugees_sur_un_extrait(engine) == []


def test_une_offre_d_alerte_linkedin_reste_a_son_propre_rattrapage(engine):
    offre_id = _jugee_sans_texte(engine, source="linkedin")
    assert _vue_sur_l_ats(engine) == offre_id

    assert offres_jugees_sur_un_extrait(engine) == []
