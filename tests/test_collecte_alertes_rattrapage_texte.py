"""Le rattrapage du texte des Offres d'alerte LinkedIn (#105) : `python -m
assistant_emploi.collecte.alertes.rattrapage_texte`, ponctuel, remet en file l'Adéquation des Offres
d'alerte LinkedIn évaluées sans texte complet."""

from datetime import UTC, datetime

import pytest
from procrastinate import App
from procrastinate.testing import InMemoryConnector
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from assistant_emploi.adequation.models import Adequation
from assistant_emploi.collecte.alertes import rattrapage_texte
from assistant_emploi.collecte.models import Apparition
from assistant_emploi.collecte.service import enregistrer_offre
from assistant_emploi.config import Settings
from assistant_emploi.evaluation.models import OffreGolden
from assistant_emploi.horloge import PARIS, HorlogeReglable
from assistant_emploi.messagerie.models import MessageReleve

LE_9_DECEMBRE = datetime(2026, 12, 9, 9, 0, tzinfo=PARIS)


def _message(session: Session) -> int:
    message = MessageReleve(
        dossier="Folders/Alertes", uidvalidity=1, uid=session.scalar(
            select(func.count()).select_from(MessageReleve)) + 1,
        empreinte="e", expediteur="jobalerts-noreply@linkedin.com", destinataires=[],
        objet="Alerte", recu_le=LE_9_DECEMBRE, statut="lu", releve_le=LE_9_DECEMBRE,
    )  # fmt: skip
    session.add(message)
    session.flush()
    return message.id


def _offre(engine, numero: int, *, source="linkedin", alerte=True, texte_complet=False,
           etape="terminee", etape_elimination=None, texte=None, echouee=False) -> int:  # fmt: skip
    """Une Offre vue par `source`, avec une Adéquation sauf si `etape` est `None`."""
    with Session(engine) as session, session.begin():
        offre = enregistrer_offre(
            session,
            source=source,
            vue_le=datetime(2026, 12, 2, tzinfo=UTC),
            entreprise=f"Entreprise {numero}",
            titre="Data Scientist junior (H/F)",
            url=f"https://www.{source}.com/comm/jobs/view/40000000{numero:02d}/",
            texte=texte,
        ).offre
        if echouee:
            offre.apparitions[0].lecture_texte_echouee_le = LE_9_DECEMBRE
        if alerte:
            offre.apparitions[0].message_releve_id = _message(session)
        if etape is not None:
            session.add(
                Adequation(
                    offre_id=offre.id,
                    evaluee_le=datetime(2026, 12, 3, tzinfo=UTC),
                    etape=etape,
                    version_prompt_pre_tri="v1",
                    modele_pre_tri="faux",
                    estimation=80,
                    champs={},
                    eliminations=[],
                    etape_elimination=etape_elimination,
                    texte_complet=texte_complet,
                    alerte_immediate=False,
                )
            )
        return offre.id


def _golden(engine, offre_id: int, origine="candidature") -> None:
    with Session(engine) as session, session.begin():
        from assistant_emploi.evaluation.golden_set import ajouter_a_labelliser

        ajouter_a_labelliser(
            session, offre_id, f"g_{offre_id}", HorlogeReglable(LE_9_DECEMBRE), origine=origine
        )


@pytest.fixture
def file():
    connector = InMemoryConnector()
    return App(connector=connector), connector


def _lancer(engine, file, *arguments: str) -> None:
    app, _ = file
    assert rattrapage_texte.main([*arguments], engine=engine, job_queue=app) == 0


def _travaux(file) -> list[tuple[int, bool]]:
    return [
        (j["args"]["offre_id"], j["args"].get("reevaluer", False)) for j in file[1].jobs.values()
    ]


def test_seules_les_offres_d_alerte_linkedin_evaluees_sans_aucun_texte_sont_remises_en_file(
    engine, file
):
    sans_texte = _offre(engine, 1)
    eliminee = _offre(
        engine, 2, texte_complet=None, etape_elimination="pre_tri"
    )  # sans texte aussi
    _offre(engine, 3, texte="Le texte lu")  # a déjà son texte
    _offre(engine, 4, alerte=False)  # LinkedIn, mais saisie à la main
    _offre(engine, 5, source="indeed")  # une autre Source
    _offre(engine, 6, etape=None)  # pas encore évaluée : l'évaluation normale lira la page
    _offre(engine, 7, etape="pre_tri_fait", texte_complet=None)  # évaluation interrompue
    _offre(engine, 8, echouee=True)  # une lecture a déjà été refusée : un seul essai

    _lancer(engine, file)

    assert _travaux(file) == [(sans_texte, True), (eliminee, True)]


def test_celles_du_golden_set_viennent_en_premier_y_compris_a_l_aveugle(engine, file):
    ordinaire = _offre(engine, 1)
    du_golden = _offre(engine, 2)
    a_l_aveugle = _offre(engine, 3)
    _golden(engine, du_golden)
    _golden(engine, a_l_aveugle, origine="alerte")

    _lancer(engine, file)

    assert [offre_id for offre_id, _ in _travaux(file)] == [du_golden, a_l_aveugle, ordinaire]
    with Session(engine) as session:  # rien n'est dévoilé
        assert session.scalar(select(func.count()).where(OffreGolden.devoilee_le.is_not(None))) == 0


def test_le_dry_run_n_affiche_que_des_effectifs_et_n_ecrit_rien(engine, file, capsys):
    _offre(engine, 1)
    _golden(engine, _offre(engine, 2))
    _golden(engine, _offre(engine, 3), origine="alerte")
    _offre(engine, 4, texte="Le texte lu")
    _offre(engine, 5, echouee=True)
    with Session(engine) as session:
        avant = session.scalar(select(func.count()).select_from(Adequation))

    _lancer(engine, file, "--dry-run")

    sortie = capsys.readouterr().out
    assert "3 Offres" in sortie and "2 du golden set" in sortie and "1 à l'aveugle" in sortie
    assert "1 Offre déjà essayée sans succès, non reprise" in sortie
    assert "Entreprise" not in sortie and "Data Scientist" not in sortie  # aucun contenu d'Offre
    assert _travaux(file) == []
    with Session(engine) as session:
        assert session.scalar(select(func.count()).select_from(Adequation)) == avant


def test_relancer_le_rattrapage_ne_remet_rien_en_double_et_une_offre_rattrapee_sort_du_lot(
    engine, file
):
    rattrapee = _offre(engine, 1)
    restee = _offre(engine, 2)
    _lancer(engine, file)
    _lancer(engine, file)  # le verrou de file refuse les doublons

    assert sorted(o for o, _ in _travaux(file)) == [rattrapee, restee]

    with Session(engine) as session, session.begin():  # le worker a lu le texte de la première
        session.scalars(
            select(Apparition).where(Apparition.offre_id == rattrapee)
        ).one().texte = "Le texte lu"
    assert rattrapage_texte.offres_a_rattraper(engine).offres == [restee]


def test_sans_aucune_offre_le_rattrapage_le_dit_et_ne_met_rien_en_file(engine, file, capsys):
    _lancer(engine, file)

    assert "Aucune Offre" in capsys.readouterr().out
    assert _travaux(file) == []


def test_sans_lecture_linkedin_le_rattrapage_refuse_de_tourner(engine, file, capsys):
    _offre(engine, 1)

    for arguments in ([], ["--dry-run"]):
        code = rattrapage_texte.main(
            arguments,
            engine=engine,
            job_queue=file[0],
            reglages=Settings(linkedin_lecture=False),
        )
        assert code == 1

    assert "LINKEDIN_LECTURE" in capsys.readouterr().out
    assert _travaux(file) == []
