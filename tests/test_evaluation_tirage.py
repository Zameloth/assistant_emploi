"""Le tirage à l'aveugle des Offres déjà évaluées pour le golden set (#103).

Le seam est `tirer_pour_le_golden_set`, devant une base SQLite migrée, puis la commande
`python -m assistant_emploi.evaluation.tirage` (`main`). Les Offres sont fictives ; aucun appel
LLM ni réseau.
"""

import datetime as dt

from sqlalchemy import select
from sqlalchemy.orm import Session

from assistant_emploi.adequation.factice import evaluer_offre_fictive
from assistant_emploi.evaluation.models import OffreGolden
from assistant_emploi.evaluation.tirage import (
    EFFECTIFS_PAR_DEFAUT,
    tirer_pour_le_golden_set,
)
from assistant_emploi.horloge import PARIS, HorlogeReglable

HORLOGE = HorlogeReglable(dt.datetime(2026, 12, 9, 9, tzinfo=PARIS))


def _population(
    session: Session, *, pre_tri=20, critere=15, passer=20, sous_condition=7, postuler=11
) -> dict[str, list[int]]:
    """Des Offres évaluées, par étape de leur dernière Adéquation (entreprises fictives)."""
    ids: dict[str, list[int]] = {k: [] for k in ("pre_tri", "critere", "passer", "sc", "postuler")}

    def _ajouter(strate: str, nombre: int, **options):
        for _ in range(nombre):
            nom = f"Entreprise {sum(len(v) for v in ids.values())}"
            ids[strate].append(evaluer_offre_fictive(session, nom, **options))

    _ajouter("pre_tri", pre_tri, elimination="pre_tri")
    _ajouter("critere", critere, elimination="texte_complet")
    _ajouter("passer", passer, verdict="passer", score=30.0)
    _ajouter("sc", sous_condition, verdict="postuler_sous_condition", score=65.0)
    _ajouter("postuler", postuler, verdict="postuler", score=80.0)
    return ids


def _golden(session: Session) -> list[OffreGolden]:
    return list(session.scalars(select(OffreGolden).order_by(OffreGolden.offre_id)))


def test_le_tirage_respecte_les_effectifs_par_strate_et_les_ecrit_comme_offres_tirage(engine):
    with Session(engine) as session, session.begin():
        ids = _population(session)
        rapport = tirer_pour_le_golden_set(session, HORLOGE)

    assert rapport.tirees == {
        "pre_tri": 12,
        "critere_eliminatoire": 10,
        "passer": 12,
        "sous_condition": 7,
        "postuler": 8,
    }
    with Session(engine) as session:
        golden = _golden(session)
    assert len(golden) == 49
    assert {g.origine for g in golden} == {"tirage"}
    assert all(g.id_golden == f"tirage_{g.offre_id}" for g in golden)
    assert all(g.devoilee_le is None for g in golden)
    tires = {g.offre_id for g in golden}
    assert len(tires & set(ids["pre_tri"])) == 12
    assert len(tires & set(ids["critere"])) == 10
    assert len(tires & set(ids["passer"])) == 12
    assert tires >= set(ids["sc"])
    assert len(tires & set(ids["postuler"])) == 8
    assert EFFECTIFS_PAR_DEFAUT["sous_condition"] is None


def _tires(engine) -> set[int]:
    with Session(engine) as session:
        return {g.offre_id for g in _golden(session)}


def test_le_tirage_est_deterministe_avec_une_graine_reglable(engine, tmp_path):
    with Session(engine) as session, session.begin():
        _population(session)
        tirer_pour_le_golden_set(session, HORLOGE, graine=7)
    premier = _tires(engine)
    with Session(engine) as session, session.begin():
        session.query(OffreGolden).delete()
    with Session(engine) as session, session.begin():
        tirer_pour_le_golden_set(session, HORLOGE, graine=7)
    assert _tires(engine) == premier

    with Session(engine) as session, session.begin():
        session.query(OffreGolden).delete()
    with Session(engine) as session, session.begin():
        tirer_pour_le_golden_set(session, HORLOGE, graine=8)
    assert _tires(engine) != premier


def test_les_effectifs_se_reglent_et_une_strate_plus_petite_donne_moins_d_offres(engine):
    with Session(engine) as session, session.begin():
        _population(session, pre_tri=3, critere=15, passer=20, sous_condition=7)
        rapport = tirer_pour_le_golden_set(
            session,
            HORLOGE,
            effectifs={
                "pre_tri": 12,  # la strate n'en a que 3
                "critere_eliminatoire": 2,
                "passer": 0,
                "sous_condition": 4,
                "postuler": 1,
            },
        )

    assert rapport.tirees == {
        "pre_tri": 3,
        "critere_eliminatoire": 2,
        "passer": 0,
        "sous_condition": 4,
        "postuler": 1,
    }
    assert rapport.disponibles == {
        "pre_tri": 3,
        "critere_eliminatoire": 15,
        "passer": 20,
        "sous_condition": 7,
        "postuler": 11,
    }
    assert len(_tires(engine)) == 10


def test_ne_sont_tirables_que_les_offres_ni_triees_ni_labellisees_ni_deja_au_golden_set(engine):
    from assistant_emploi.evaluation.golden_set import ajouter_a_labelliser
    from assistant_emploi.evaluation.live_set import noter_label
    from assistant_emploi.suivi.models import OffreTriee

    with Session(engine) as session, session.begin():
        libres = [evaluer_offre_fictive(session, f"Libre {i}", verdict="passer") for i in range(3)]
        triee = evaluer_offre_fictive(session, "Triée", verdict="passer")
        labellisee = evaluer_offre_fictive(session, "Labellisée", verdict="passer")
        au_golden = evaluer_offre_fictive(session, "Au golden", verdict="passer")
        en_cours = evaluer_offre_fictive(
            session, "En cours", verdict="passer", etape="pre_tri_fait"
        )
        session.add(OffreTriee(offre_id=triee, decision="ignoree", decidee_le=HORLOGE.maintenant()))
        noter_label(session, labellisee, "go", adequation_id=None, donne_le=HORLOGE.maintenant())
        ajouter_a_labelliser(session, au_golden, "au_golden", HORLOGE)

        rapport = tirer_pour_le_golden_set(session, HORLOGE)

    assert rapport.disponibles["passer"] == 3
    with Session(engine) as session:
        tirees = {g.offre_id for g in _golden(session) if g.origine == "tirage"}
    assert tirees == set(libres)
    assert en_cours not in tirees


def test_les_offres_evaluees_sans_texte_complet_sont_exclues_et_comptees(engine):
    with Session(engine) as session, session.begin():
        avec_texte = evaluer_offre_fictive(session, "Avec texte", verdict="passer")
        sans_texte = [
            evaluer_offre_fictive(session, "Résumé seul 1", verdict="passer", texte_complet=False),
            evaluer_offre_fictive(
                session, "Résumé seul 2", elimination="texte_complet", texte_complet=False
            ),
        ]
        # Éliminée au Pré-tri : le texte complet n'est jamais lu (`texte_complet` nul), et c'est
        # justement la strate des fausses éliminations à mesurer : elle reste tirable.
        pre_tri = evaluer_offre_fictive(session, "Pré-tri", elimination="pre_tri")

        rapport = tirer_pour_le_golden_set(session, HORLOGE)

    assert rapport.exclues_sans_texte_complet == 2
    assert _tires(engine) == {avec_texte, pre_tri}
    assert not _tires(engine) & set(sans_texte)


def test_le_dry_run_n_ecrit_rien_et_ne_montre_que_des_effectifs(engine, capsys):
    from assistant_emploi.evaluation.tirage import main

    with Session(engine) as session, session.begin():
        _population(session)
        evaluer_offre_fictive(session, "Résumé Seul", verdict="passer", texte_complet=False)

    code = main(["--dry-run"], engine=engine, horloge=HORLOGE)

    sortie = capsys.readouterr().out
    assert code == 0
    assert _tires(engine) == set()
    assert "12 éliminées au Pré-tri sur 20" in sortie
    assert "10 éliminées par un Critère éliminatoire sur 15" in sortie
    assert "12 « passer » sur 20" in sortie
    assert "7 « postuler sous condition » sur 7" in sortie
    assert "8 « postuler » sur 11" in sortie
    assert "1 Offre exclue" in sortie and "texte connu" in sortie
    assert "dry-run" in sortie
    # Ni identité d'Offre, ni score, ni Verdict d'une Offre.
    assert "Entreprise" not in sortie and "Résumé Seul" not in sortie
    for secret in ("30.0", "65.0", "80.0", "tirage_"):
        assert secret not in sortie


def test_la_commande_ecrit_le_tirage_avec_la_graine_et_les_effectifs_donnes(engine, capsys):
    from assistant_emploi.evaluation.tirage import main

    with Session(engine) as session, session.begin():
        _population(session)

    code = main(
        [
            "--graine",
            "5",
            "--pre-tri",
            "2",
            "--critere-eliminatoire",
            "1",
            "--passer",
            "3",
            "--postuler",
            "4",
        ],
        engine=engine,
        horloge=HORLOGE,
    )

    assert code == 0
    with Session(engine) as session:
        assert len(_golden(session)) == 2 + 1 + 3 + 7 + 4
    assert "17 Offres tirées" in capsys.readouterr().out


class _HorlogeQuiAvance(HorlogeReglable):
    """Une horloge comme la réelle : chaque lecture est plus tardive que la précédente."""

    def maintenant(self):
        instant = super().maintenant()
        self.avancer(dt.timedelta(microseconds=1))
        return instant


def test_l_ordre_de_la_pile_des_labels_ne_suit_pas_les_strates(engine):
    from assistant_emploi.evaluation.golden_set import offres_du_golden_set

    with Session(engine) as session, session.begin():
        ids = _population(session)
        tirer_pour_le_golden_set(
            session, _HorlogeQuiAvance(dt.datetime(2026, 12, 9, 9, tzinfo=PARIS))
        )
    with Session(engine) as session:
        pile = [o.offre_id for o in offres_du_golden_set(session)]

    # Un seul instant pour tout le tirage : l'ordre est celui des identifiants, qui ne dit rien
    # de la strate (sinon les premières Offres seraient toutes éliminées au Pré-tri).
    assert pile == sorted(pile)
    assert len({o.ajoutee_le for o in _golden(Session(engine))}) == 1
    assert set(pile[:12]) != set(ids["pre_tri"][:12])


def test_les_offres_sans_texte_connu_sont_exclues_meme_au_pre_tri_et_comptees_une_fois(engine):
    with Session(engine) as session, session.begin():
        avec_texte = evaluer_offre_fictive(session, "Avec texte", elimination="pre_tri")
        # Un résumé seul (alerte LinkedIn) trahirait sa strate : ni texte, ni tirage.
        sans_texte = [
            evaluer_offre_fictive(session, "Sans texte 1", elimination="pre_tri", texte=None),
            evaluer_offre_fictive(session, "Sans texte 2", verdict="passer", texte="  "),
            evaluer_offre_fictive(
                session, "Sans texte 3", verdict="passer", texte=None, texte_complet=False
            ),
        ]

        rapport = tirer_pour_le_golden_set(session, HORLOGE)

    assert rapport.exclues_sans_texte_complet == 3
    assert _tires(engine) == {avec_texte}
    assert not _tires(engine) & set(sans_texte)


def test_la_commande_refuse_un_second_tirage_sauf_avec_force_et_le_dry_run_le_signale(
    engine, capsys
):
    from assistant_emploi.evaluation.tirage import main

    with Session(engine) as session, session.begin():
        _population(session, pre_tri=30, critere=30, passer=30, sous_condition=0, postuler=30)
    assert main([], engine=engine, horloge=HORLOGE) == 0
    premier = len(_tires(engine))
    capsys.readouterr()

    assert main([], engine=engine, horloge=HORLOGE) == 1
    refus = capsys.readouterr()
    assert "--force" in refus.err and f"{premier} Offres" in refus.err
    assert len(_tires(engine)) == premier

    assert main(["--dry-run"], engine=engine, horloge=HORLOGE) == 0
    sortie = capsys.readouterr().out
    assert f"{premier} Offres de tirage" in sortie and "--force" in sortie
    assert len(_tires(engine)) == premier

    assert main(["--force"], engine=engine, horloge=HORLOGE) == 0
    assert len(_tires(engine)) == 2 * premier


def test_une_offre_dont_l_alerte_immediate_est_partie_n_est_jamais_tiree_et_est_comptee(
    engine, capsys
):
    from assistant_emploi.adequation.models import Adequation
    from assistant_emploi.evaluation.tirage import main

    with Session(engine) as session, session.begin():
        libre = evaluer_offre_fictive(session, "Libre", verdict="postuler", score=80.0)
        alertee = evaluer_offre_fictive(session, "Alertée", verdict="postuler", score=95.0)
        # Une ré-évaluation plus récente : l'Alerte est partie avec l'ancienne Adéquation, dont
        # le titre disait le score à l'utilisateur.
        evaluer_offre_fictive(
            session,
            "Alertée",
            verdict="postuler",
            score=90.0,
            evaluee_le=dt.datetime(2026, 12, 5, tzinfo=dt.UTC),
        )
        premiere = session.scalars(
            select(Adequation).where(Adequation.offre_id == alertee).order_by(Adequation.id)
        ).first()
        premiere.alerte_envoyee_le = dt.datetime(2026, 12, 3, tzinfo=dt.UTC)

        rapport = tirer_pour_le_golden_set(session, HORLOGE, ecrire=False)

    assert rapport.exclues_deja_alertees == 1
    assert rapport.disponibles["postuler"] == 1
    assert main(["--dry-run"], engine=engine, horloge=HORLOGE) == 0
    assert "1 Offre exclue : son Alerte immédiate est déjà partie" in capsys.readouterr().out
    with Session(engine) as session, session.begin():
        tirer_pour_le_golden_set(session, HORLOGE)
    assert _tires(engine) == {libre}


def test_une_offre_a_texte_partiel_reste_tirable_dans_toutes_les_strates(engine):
    with Session(engine) as session, session.begin():
        partielles = [
            evaluer_offre_fictive(
                session, "Extrait Pré-tri", elimination="pre_tri", texte_partiel=True
            ),
            evaluer_offre_fictive(
                session, "Extrait Passer", verdict="passer", texte_complet=False, texte_partiel=True
            ),
            evaluer_offre_fictive(
                session,
                "Extrait Critère",
                elimination="texte_complet",
                texte_complet=False,
                texte_partiel=True,
            ),
        ]

        rapport = tirer_pour_le_golden_set(session, HORLOGE)

    assert rapport.exclues_sans_texte_complet == 0
    assert _tires(engine) == set(partielles)
