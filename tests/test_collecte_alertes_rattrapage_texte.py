"""Le rattrapage du texte des Offres d'alerte LinkedIn (#105) : `python -m
assistant_emploi.collecte.alertes.rattrapage_texte`, ponctuel, lit la page des Offres d'alerte
LinkedIn évaluées sans texte, sans LLM, puis remet en file la réévaluation de celles qui l'ont
obtenu."""

import asyncio
from datetime import UTC, datetime

import pytest
from procrastinate import App
from procrastinate.testing import InMemoryConnector
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from assistant_emploi.adequation.models import Adequation
from assistant_emploi.collecte.alertes import rattrapage_texte
from assistant_emploi.collecte.linkedin_texte import LectureLinkedInRefusee, TexteLinkedIn
from assistant_emploi.collecte.models import Apparition
from assistant_emploi.collecte.service import enregistrer_offre
from assistant_emploi.config import Settings
from assistant_emploi.evaluation.models import OffreGolden
from assistant_emploi.horloge import PARIS, HorlogeReglable
from assistant_emploi.messagerie.models import MessageReleve
from assistant_emploi.travaux import mettre_en_file_adequation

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


def _offre(
    engine, numero: int, *, source="linkedin", alerte=True, texte_complet=False, etape="terminee",
    etape_elimination=None, texte=None, echouee=False, lu_le=None,
) -> int:  # fmt: skip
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
        if lu_le:
            offre.apparitions[0].texte_lu_le = lu_le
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


class PagesFactices:
    """Le port `PagesLinkedIn`, sans réseau : un texte par défaut, ou le refus donné par Offre."""

    def __init__(self, refus: dict[str, LectureLinkedInRefusee] | None = None) -> None:
        self.refus = refus or {}
        self.urls: list[str] = []

    async def lire(self, url: str) -> TexteLinkedIn:
        self.urls.append(url)
        for fin, erreur in self.refus.items():
            if url.endswith(fin):
                raise erreur
        return TexteLinkedIn("Le texte lu sur la page.")


@pytest.fixture
def file():
    connector = InMemoryConnector()
    return App(connector=connector), connector


def _lancer(engine, file, *arguments: str, pages=None, code_attendu=0) -> PagesFactices:
    pages = pages or PagesFactices()
    code = rattrapage_texte.main(
        [*arguments], engine=engine, job_queue=file[0], pages=pages,
        horloge=HorlogeReglable(LE_9_DECEMBRE),
    )  # fmt: skip
    assert code == code_attendu
    return pages


def _travaux(file) -> list[tuple[int, bool]]:
    return [
        (j["args"]["offre_id"], j["args"].get("reevaluer", False)) for j in file[1].jobs.values()
    ]


def _texte(engine, offre_id: int) -> str | None:
    with Session(engine) as session:
        return (
            session.scalars(select(Apparition).where(Apparition.offre_id == offre_id)).one().texte
        )


def _echouee(engine, offre_id: int) -> bool:
    with Session(engine) as session:
        apparition = session.scalars(
            select(Apparition).where(Apparition.offre_id == offre_id)
        ).one()
        return apparition.lecture_texte_echouee_le is not None


def test_seules_les_offres_d_alerte_linkedin_evaluees_sans_aucun_texte_sont_lues(engine, file):
    sans_texte = _offre(engine, 1)
    eliminee = _offre(
        engine, 2, texte_complet=None, etape_elimination="pre_tri"
    )  # sans texte aussi
    _offre(engine, 3, texte="Le texte lu")  # a déjà son texte
    _offre(engine, 4, alerte=False)  # LinkedIn, mais saisie à la main
    _offre(engine, 5, source="indeed")  # une autre Source
    _offre(engine, 6, etape=None)  # pas encore évaluée : l'évaluation normale lira la page
    _offre(engine, 7, etape="pre_tri_fait", texte_complet=None)  # évaluation interrompue
    _offre(engine, 8, echouee=True)  # refus définitif déjà noté

    pages = _lancer(engine, file)

    assert [u[-11:] for u in pages.urls] == ["4000000001/", "4000000002/"]
    assert _travaux(file) == [(sans_texte, True), (eliminee, True)]


def test_le_texte_lu_est_pose_sur_l_apparition_puis_la_reevaluation_est_mise_en_file(engine, file):
    offre_id = _offre(engine, 1)

    _lancer(engine, file)

    assert _texte(engine, offre_id) == "Le texte lu sur la page."
    assert _travaux(file) == [(offre_id, True)]


def test_un_refus_passager_ne_met_rien_en_file_ne_marque_rien_et_reste_reprenable(engine, file):
    offre_id = _offre(engine, 1)
    refus = {"4000000001/": LectureLinkedInRefusee("linkedin.com a répondu 429.")}

    _lancer(engine, file, pages=PagesFactices(refus))

    assert _travaux(file) == [] and _texte(engine, offre_id) is None
    assert not _echouee(engine, offre_id)
    _lancer(engine, file)  # le passage suivant relit, et obtient le texte
    assert _travaux(file) == [(offre_id, True)]


def test_un_refus_definitif_marque_l_offre_sans_rien_mettre_en_file(engine, file):
    offre_id = _offre(engine, 1)
    refus = {"4000000001/": LectureLinkedInRefusee("404", definitif=True)}

    _lancer(engine, file, pages=PagesFactices(refus))
    pages = _lancer(engine, file)  # plus jamais reprise

    assert _echouee(engine, offre_id) and _travaux(file) == []
    assert pages.urls == []


def test_une_offre_n_est_reevaluee_qu_une_fois_quand_son_texte_arrive(engine, file):
    offre_id = _offre(engine, 1)

    _lancer(engine, file)
    pages = _lancer(engine, file)

    assert pages.urls == [] and _travaux(file) == [(offre_id, True)]


def test_celles_du_golden_set_sont_lues_en_premier_et_une_offre_a_l_aveugle_le_reste(engine, file):
    ordinaire = _offre(engine, 1)
    du_golden = _offre(engine, 2)
    a_l_aveugle = _offre(engine, 3)
    _golden(engine, du_golden)
    _golden(engine, a_l_aveugle, origine="alerte")

    pages = _lancer(engine, file)

    assert [u[-11:] for u in pages.urls] == ["4000000002/", "4000000003/", "4000000001/"]
    assert [o for o, _ in _travaux(file)] == [du_golden, a_l_aveugle, ordinaire]
    with Session(engine) as session:  # rien n'est dévoilé
        assert session.scalar(select(func.count()).where(OffreGolden.devoilee_le.is_not(None))) == 0


def test_le_dry_run_n_affiche_que_des_effectifs_et_ne_lit_ni_n_ecrit_rien(engine, file, capsys):
    _offre(engine, 1)
    _golden(engine, _offre(engine, 2))
    _golden(engine, _offre(engine, 3), origine="alerte")
    _offre(engine, 4, texte="Le texte lu")
    _offre(engine, 5, echouee=True)
    with Session(engine) as session:
        avant = session.scalar(select(func.count()).select_from(Adequation))

    pages = _lancer(engine, file, "--dry-run")

    sortie = capsys.readouterr().out
    assert "3 Offres à lire" in sortie and "2 du golden set" in sortie and "1 à l'aveugle" in sortie
    assert "1 Offre déjà en échec définitif, non reprise" in sortie
    assert "Entreprise" not in sortie and "Data Scientist" not in sortie  # aucun contenu d'Offre
    assert pages.urls == [] and _travaux(file) == []
    assert _texte(engine, 1) is None
    with Session(engine) as session:
        assert session.scalar(select(func.count()).select_from(Adequation)) == avant


def test_sans_aucune_offre_le_rattrapage_le_dit_et_ne_fait_rien(engine, file, capsys):
    pages = _lancer(engine, file)

    assert "Aucune Offre" in capsys.readouterr().out
    assert pages.urls == [] and _travaux(file) == []


def test_sans_lecture_linkedin_le_rattrapage_refuse_de_tourner(engine, file, capsys):
    _offre(engine, 1)
    pages = PagesFactices()

    for arguments in ([], ["--dry-run"]):
        code = rattrapage_texte.main(
            arguments,
            engine=engine,
            job_queue=file[0],
            reglages=Settings(linkedin_lecture=False),
            pages=pages,
        )
        assert code == 1

    assert "LINKEDIN_LECTURE" in capsys.readouterr().out
    assert pages.urls == [] and _travaux(file) == []


PASSAGER = LectureLinkedInRefusee("linkedin.com a répondu 429.")
DEFINITIF = LectureLinkedInRefusee("404", definitif=True)


def _refus(*numeros: int, erreur=PASSAGER) -> PagesFactices:
    return PagesFactices({f"40000000{n:02d}/": erreur for n in numeros})


def test_apres_cinq_refus_passagers_d_affilee_la_commande_s_arrete_et_dit_ce_qui_reste(
    engine, file, capsys
):
    offres = [_offre(engine, n) for n in range(1, 9)]

    pages = _lancer(engine, file, pages=_refus(*range(1, 9)), code_attendu=2)

    assert len(pages.urls) == 5  # les trois dernières n'ont pas été lues
    sortie = capsys.readouterr().out
    assert "8 Offres restent à lire" in sortie and "5 refus passagers d'affilée" in sortie
    assert _travaux(file) == [] and not any(_echouee(engine, o) for o in offres)


def test_un_succes_ou_un_refus_definitif_remet_le_compteur_a_zero(engine, file):
    for n in range(1, 8):
        _offre(engine, n)
    # Quatre refus passagers, un succès (n° 5), puis trois passagers et un définitif : jamais 5.
    pages = PagesFactices({**_refus(1, 2, 3, 4, 6, 7).refus, **_refus(8, erreur=DEFINITIF).refus})
    _offre(engine, 8)

    _lancer(engine, file, pages=pages, code_attendu=0)

    assert len(pages.urls) == 8


def test_le_seuil_d_arret_se_regle_par_arret_apres(engine, file, capsys):
    for n in range(1, 6):
        _offre(engine, n)

    pages = _lancer(engine, file, "--arret-apres", "2", pages=_refus(*range(1, 6)), code_attendu=2)

    assert len(pages.urls) == 2
    assert "5 Offres restent à lire" in capsys.readouterr().out


AVANT = datetime(2026, 12, 2, 9, tzinfo=UTC)  # avant l'Adéquation du 3 décembre
APRES = datetime(2026, 12, 5, 9, tzinfo=UTC)  # après elle


def test_un_texte_pose_mais_jamais_reevalue_est_remis_en_file_sans_relecture(engine, file):
    """La commande a planté entre la pose du texte et la mise en file : l'Offre a son texte, donc
    n'est plus « à lire », mais sa dernière Adéquation est antérieure à la lecture."""
    offre_id = _offre(engine, 1, texte="Le texte lu", lu_le=APRES)

    pages = _lancer(engine, file)

    assert pages.urls == [] and _travaux(file) == [(offre_id, True)]


def test_un_travail_deja_en_file_laisse_l_offre_reprenable_au_passage_suivant(engine, file, capsys):
    offre_id = _offre(engine, 1, texte="Le texte lu", lu_le=APRES)
    asyncio.run(_enfiler_sans_reevaluer(file[0], offre_id))  # le travail ordinaire attend

    _lancer(engine, file)

    assert _travaux(file) == [(offre_id, False)]  # pas de doublon : le verrou de file est gardé
    assert "déjà en file, à reprendre au prochain passage" in capsys.readouterr().out
    assert rattrapage_texte.offres_a_rattraper(engine).a_remettre == [offre_id]


async def _enfiler_sans_reevaluer(app, offre_id: int) -> None:
    async with app.open_async():
        await mettre_en_file_adequation(app, offre_id)


def test_une_offre_eliminee_au_pre_tri_apres_sa_lecture_n_est_jamais_reprise(engine, file):
    _offre(
        engine, 1, texte="Lu avant", lu_le=AVANT, texte_complet=None, etape_elimination="pre_tri"
    )

    pages = _lancer(engine, file)

    assert pages.urls == [] and _travaux(file) == []


def test_une_offre_reevaluee_ou_evaluee_sur_son_texte_sort_de_la_remise_en_file(engine, file):
    reevaluee = _offre(engine, 1, texte="Le texte lu", lu_le=APRES)
    complete = _offre(engine, 2, texte="Lu pendant l'Adéquation", lu_le=APRES, texte_complet=True)
    with Session(engine) as session, session.begin():  # la réévaluation, plus récente
        session.add(
            Adequation(
                offre_id=reevaluee, evaluee_le=datetime(2026, 12, 9, tzinfo=UTC), etape="terminee",
                version_prompt_pre_tri="v1", modele_pre_tri="faux", estimation=80, champs={},
                eliminations=[], texte_complet=True, alerte_immediate=False,
            )
        )  # fmt: skip

    lot = rattrapage_texte.offres_a_rattraper(engine)

    assert lot.a_lire == [] and lot.a_remettre == []
    assert complete and not _travaux(file)


def test_le_texte_lu_par_le_rattrapage_porte_sa_date_de_lecture(engine, file):
    offre_id = _offre(engine, 1)

    _lancer(engine, file)

    with Session(engine) as session:
        apparition = session.scalars(
            select(Apparition).where(Apparition.offre_id == offre_id)
        ).one()
        assert apparition.texte_lu_le is not None
        assert apparition.texte_lu_le.replace(tzinfo=None) == LE_9_DECEMBRE.astimezone(UTC).replace(
            tzinfo=None
        )


def test_le_dry_run_compte_a_part_les_offres_a_lire_et_celles_a_remettre_en_file(
    engine, file, capsys
):
    _offre(engine, 1)
    _offre(engine, 2, texte="Le texte lu", lu_le=APRES)

    pages = _lancer(engine, file, "--dry-run")

    sortie = capsys.readouterr().out
    assert "1 Offre à lire" in sortie and "1 Offre à remettre en file" in sortie
    assert pages.urls == [] and _travaux(file) == []


def test_un_arret_sur_la_derniere_offre_sort_quand_meme_avec_le_code_2(engine, file, capsys):
    for n in range(1, 6):
        _offre(engine, n)

    _lancer(engine, file, pages=_refus(*range(1, 6)), code_attendu=2)

    assert "5 Offres restent à lire" in capsys.readouterr().out
