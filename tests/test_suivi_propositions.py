"""Les propositions de l'assistant : calcul des délais (Relance, sans réponse, abandon), file
« À confirmer », confirmation par le service Dépôt.

Le Dépôt emploi est le persona monté dans un dépôt git temporaire, augmenté de suivis fabriqués ;
l'horloge est réglable.
"""

import asyncio
import datetime as dt
import shutil
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
import yaml

from assistant_emploi.collecte.service import enregistrer_offre
from assistant_emploi.db import get_engine
from assistant_emploi.depot.factice import depot_factice
from assistant_emploi.depot.fichiers import Envoi, Evenement
from assistant_emploi.depot.port import EcritureRefusee, Transition
from assistant_emploi.horloge import PARIS, HorlogeReglable
from assistant_emploi.suivi.cache import candidatures_en_attente, mettre_a_jour_cache
from assistant_emploi.suivi.candidatures import creer_candidature
from assistant_emploi.suivi.models import CandidatureEnCache
from assistant_emploi.suivi.propositions import (
    PropositionCaduque,
    PropositionDejaTraitee,
    PropositionInconnue,
    SaisieIncomplete,
    actualiser_propositions,
    calculer_propositions,
    confirmer_proposition,
    ecarter_proposition,
    lire_proposition,
    lister_propositions,
    proposer_abandons,
    proposer_entretien,
)
from assistant_emploi.worker import planification
from assistant_emploi.worker.planification import TACHES_PLANIFIEES

RACINE = Path(__file__).resolve().parents[1]
PERSONA = RACINE / "tests" / "fixtures" / "persona"
CONTACT = {"nom": "Robin Lambert", "role": "Recruteur", "email": "robin@example.com"}


def _suivi(etat: str = "envoyee", *, envoi: dt.date, contacts=(CONTACT,), evenements=()) -> dict:
    return {
        "etat": etat,
        "offre": {
            "intitule": "Data Analyst",
            "entreprise": "Brumeval",
            "url": "https://example.com/brumeval/1",
            "source": "LinkedIn",
        },
        "envoi": {"date": envoi, "source": "LinkedIn"},
        "contacts": list(contacts),
        "evenements": [{"date": envoi, "type": "envoi"}, *evenements],
    }


@pytest.fixture
def monter(tmp_path):
    """Fabrique un Dépôt emploi (persona + ces suivis, par nom de dossier) ; sans le suivi de
    Lumen, qui a déjà sa réponse et ses Entretiens."""

    def _monter(**suivis: dict[str, Any]):
        source = tmp_path / "persona"
        shutil.copytree(PERSONA, source)
        shutil.rmtree(source / "Candidatures")
        for dossier, suivi in suivis.items():
            (source / "Candidatures" / dossier).mkdir(parents=True)
            (source / "Candidatures" / dossier / "suivi.yaml").write_text(
                yaml.safe_dump(suivi, allow_unicode=True), encoding="utf-8"
            )
        return depot_factice(source, tmp_path / "depot")

    return _monter


def _horloge(jour: dt.date) -> HorlogeReglable:
    return HorlogeReglable(datetime(jour.year, jour.month, jour.day, 9, tzinfo=PARIS))


def test_une_relance_est_proposee_dix_jours_ouvres_apres_l_envoi(monter, session):
    # Envoi le lundi 2 novembre 2026 : le 11 novembre est férié, le 10e jour ouvré est le 17.
    depot = monter(brumeval=_suivi(envoi=dt.date(2026, 11, 2)))

    veille = calculer_propositions(session, depot, _horloge(dt.date(2026, 11, 16)))
    le_jour = calculer_propositions(session, depot, _horloge(dt.date(2026, 11, 17)))

    assert veille == []
    assert [(p.dossier, p.type, p.statut) for p in le_jour] == [
        ("brumeval", "relance", "en_attente")
    ]
    assert [p.id for p in lister_propositions(session)] == [p.id for p in le_jour]


def test_une_relance_n_est_proposee_qu_une_fois(monter, session):
    depot = monter(brumeval=_suivi(envoi=dt.date(2026, 11, 2)))

    premiere = calculer_propositions(session, depot, _horloge(dt.date(2026, 11, 17)))
    seconde = calculer_propositions(session, depot, _horloge(dt.date(2026, 11, 18)))

    assert len(premiere) == 1
    assert seconde == []
    assert len(lister_propositions(session)) == 1


def test_une_relance_ecartee_n_est_jamais_reproposee(monter, session):
    depot = monter(brumeval=_suivi(envoi=dt.date(2026, 11, 2)))
    (relance,) = calculer_propositions(session, depot, _horloge(dt.date(2026, 11, 17)))

    ecarter_proposition(session, relance.id, _horloge(dt.date(2026, 11, 17)))
    reproposees = calculer_propositions(session, depot, _horloge(dt.date(2026, 11, 24)))

    assert reproposees == []
    assert lister_propositions(session) == []


def test_pas_de_relance_sans_contact(monter, session):
    depot = monter(brumeval=_suivi(envoi=dt.date(2026, 11, 2), contacts=()))

    assert calculer_propositions(session, depot, _horloge(dt.date(2026, 12, 1))) == []


def test_pas_de_relance_quand_l_employeur_a_repondu(monter, session):
    depot = monter(
        brumeval=_suivi(
            envoi=dt.date(2026, 11, 2),
            evenements=[{"date": dt.date(2026, 11, 5), "type": "reponse"}],
        )
    )

    assert calculer_propositions(session, depot, _horloge(dt.date(2026, 12, 1))) == []


@pytest.mark.parametrize("quand", [datetime(2026, 11, 20, 14, 0), dt.date(2026, 11, 20)])
def test_un_entretien_vaut_reponse_et_exclut_la_relance_qu_il_soit_a_venir_ou_passe(
    monter, session, quand
):
    entretien = {"date": quand, "type": "entretien", "type_entretien": "rh"}
    depot = monter(
        brumeval=_suivi("en_entretien", envoi=dt.date(2026, 11, 2), evenements=[entretien])
    )

    avant = calculer_propositions(session, depot, _horloge(dt.date(2026, 11, 19)))
    apres = calculer_propositions(session, depot, _horloge(dt.date(2026, 12, 1)))

    assert avant == []
    assert apres == []


def test_pas_de_relance_quand_une_relance_est_deja_au_journal(monter, session):
    depot = monter(
        brumeval=_suivi(
            envoi=dt.date(2026, 11, 2),
            evenements=[{"date": dt.date(2026, 11, 17), "type": "relance"}],
        )
    )

    assert calculer_propositions(session, depot, _horloge(dt.date(2026, 11, 30))) == []


def _types(propositions) -> list[str]:
    return sorted(p.type for p in propositions)


def test_le_passage_a_sans_reponse_est_propose_trente_jours_apres_l_envoi(monter, session):
    depot = monter(brumeval=_suivi(envoi=dt.date(2026, 11, 2), contacts=()))

    veille = calculer_propositions(session, depot, _horloge(dt.date(2026, 12, 1)))
    le_jour = calculer_propositions(session, depot, _horloge(dt.date(2026, 12, 2)))

    assert veille == []
    assert _types(le_jour) == ["sans_reponse"]


def test_pas_de_sans_reponse_quand_l_employeur_a_repondu_ou_en_entretien(monter, session):
    reponse = {"date": dt.date(2026, 11, 5), "type": "reponse"}
    depot = monter(
        repondu=_suivi(envoi=dt.date(2026, 11, 2), evenements=[reponse]),
        en_entretien=_suivi("en_entretien", envoi=dt.date(2026, 11, 2), contacts=()),
    )

    assert calculer_propositions(session, depot, _horloge(dt.date(2026, 12, 20))) == []


@pytest.mark.parametrize("etat", ["refusee", "declinee", "sans_reponse", "offre_recue", "acceptee"])
def test_rien_n_est_propose_pour_une_candidature_qui_n_attend_plus_de_reponse(
    monter, session, etat
):
    depot = monter(brumeval=_suivi(etat, envoi=dt.date(2026, 10, 1)))

    assert calculer_propositions(session, depot, _horloge(dt.date(2026, 12, 20))) == []


def _offre(session) -> int:
    resultat = enregistrer_offre(
        session,
        source="Welcome to the Jungle",
        entreprise="Pixelia",
        titre="Ingénieur Machine Learning",
        ville="Paris",
        url="https://jobs.lever.co/pixelia/0000-ingenieur-ml",
        vue_le=datetime(2026, 12, 1, tzinfo=UTC),
    )
    session.commit()
    return resultat.offre.id


def test_l_abandon_est_propose_quand_l_offre_disparait_de_sa_source(monter, session):
    depot = monter()
    offre_id = _offre(session)
    candidature = creer_candidature(session, depot, offre_id, dt.date(2026, 12, 1))

    proposees = proposer_abandons(session, [offre_id], _horloge(dt.date(2026, 12, 3)))
    encore = proposer_abandons(session, [offre_id], _horloge(dt.date(2026, 12, 4)))

    assert [(p.dossier, p.type) for p in proposees] == [(candidature.dossier, "abandon")]
    assert encore == []


def test_pas_d_abandon_pour_une_offre_sans_candidature_ou_deja_envoyee(monter, session):
    depot = monter()
    sans_candidature = _offre(session)

    assert proposer_abandons(session, [sans_candidature], _horloge(dt.date(2026, 12, 3))) == []

    candidature = creer_candidature(session, depot, sans_candidature, dt.date(2026, 12, 1))
    session.commit()
    depot.appliquer_transition(
        candidature.dossier, Transition(vers="prete", date=dt.date(2026, 12, 2))
    )
    depot.appliquer_transition(
        candidature.dossier,
        Transition(
            vers="envoyee",
            date=dt.date(2026, 12, 2),
            envoi=Envoi(date=dt.date(2026, 12, 2), source="Lever"),
        ),
    )
    mettre_a_jour_cache(depot, session.get_bind())

    assert proposer_abandons(session, [sans_candidature], _horloge(dt.date(2026, 12, 3))) == []


def _proposee(monter, session, type_: str, **suivi):
    depot = monter(brumeval=_suivi(envoi=dt.date(2026, 11, 2), **suivi))
    horloge = _horloge(dt.date(2026, 12, 3))
    (proposition,) = [p for p in calculer_propositions(session, depot, horloge) if p.type == type_]
    return depot, horloge, proposition


def test_confirmer_un_sans_reponse_applique_la_transition_par_le_depot(monter, session):
    depot, horloge, proposition = _proposee(monter, session, "sans_reponse")

    confirmer_proposition(session, depot, proposition.id, horloge)

    suivi = depot.suivi("brumeval")
    assert suivi.etat == "sans_reponse"
    assert (suivi.evenements[-1].type, suivi.evenements[-1].vers) == (
        "changement_etat",
        "sans_reponse",
    )
    assert suivi.evenements[-1].date == dt.date(2026, 12, 3)
    assert proposition.id not in [p.id for p in lister_propositions(session)]


def test_confirmer_un_abandon_applique_la_transition_par_le_depot(monter, session):
    depot = monter()
    offre_id = _offre(session)
    candidature = creer_candidature(session, depot, offre_id, dt.date(2026, 12, 1))
    horloge = _horloge(dt.date(2026, 12, 3))
    (proposition,) = proposer_abandons(session, [offre_id], horloge)

    confirmer_proposition(session, depot, proposition.id, horloge)

    assert depot.suivi(candidature.dossier).etat == "abandonnee"


def test_confirmer_une_proposition_deja_traitee_est_refuse(monter, session):
    depot, horloge, proposition = _proposee(monter, session, "sans_reponse")
    confirmer_proposition(session, depot, proposition.id, horloge)

    with pytest.raises(PropositionDejaTraitee):
        confirmer_proposition(session, depot, proposition.id, horloge)
    with pytest.raises(PropositionInconnue):
        confirmer_proposition(session, depot, 9999, horloge)


def test_confirmer_une_proposition_caduque_est_refuse_et_la_marque_caduque(monter, session):
    depot, horloge, proposition = _proposee(monter, session, "sans_reponse")
    # Entre-temps l'employeur a refusé : « sans réponse » ne vaut plus.
    depot.appliquer_transition("brumeval", Transition(vers="refusee", date=dt.date(2026, 12, 2)))

    with pytest.raises(PropositionCaduque) as refus:
        confirmer_proposition(session, depot, proposition.id, horloge)

    assert isinstance(refus.value, EcritureRefusee)
    assert lire_proposition(session, proposition.id).statut == "caduque"
    assert proposition.id not in [p.id for p in lister_propositions(session)]
    assert depot.suivi("brumeval").etat == "refusee"


def test_une_proposition_de_relance_devient_caduque_quand_l_employeur_repond(monter, session):
    depot, horloge, proposition = _proposee(monter, session, "relance")
    depot.ajouter_evenement(
        "brumeval", Evenement(date=dt.date(2026, 12, 2), type="reponse", note="Merci")
    )

    with pytest.raises(PropositionCaduque):
        confirmer_proposition(session, depot, proposition.id, horloge)


def test_une_proposition_d_abandon_devient_caduque_une_fois_la_candidature_envoyee(monter, session):
    depot = monter()
    offre_id = _offre(session)
    candidature = creer_candidature(session, depot, offre_id, dt.date(2026, 12, 1))
    horloge = _horloge(dt.date(2026, 12, 3))
    (proposition,) = proposer_abandons(session, [offre_id], horloge)
    depot.appliquer_transition(
        candidature.dossier, Transition(vers="prete", date=horloge.aujourd_hui())
    )
    depot.appliquer_transition(
        candidature.dossier,
        Transition(
            vers="envoyee",
            date=horloge.aujourd_hui(),
            envoi=Envoi(date=horloge.aujourd_hui(), source="Lever"),
        ),
    )

    with pytest.raises(PropositionCaduque):
        confirmer_proposition(session, depot, proposition.id, horloge)


def test_la_tache_marque_caduques_les_propositions_qui_ne_tiennent_plus(monter, session):
    depot, horloge, proposition = _proposee(monter, session, "sans_reponse")
    session.commit()
    depot.appliquer_transition("brumeval", Transition(vers="refusee", date=dt.date(2026, 12, 2)))

    actualiser_propositions(depot, session.get_bind(), horloge)

    session.expire_all()
    assert lire_proposition(session, proposition.id).statut == "caduque"
    assert lister_propositions(session) == []


def test_confirmer_une_relance_inscrit_la_relance_faite_par_theo_au_journal(monter, session):
    depot, horloge, proposition = _proposee(monter, session, "relance")

    confirmer_proposition(session, depot, proposition.id, horloge)

    suivi = depot.suivi("brumeval")
    assert suivi.etat == "envoyee"
    assert (suivi.evenements[-1].type, suivi.evenements[-1].date) == (
        "relance",
        dt.date(2026, 12, 3),
    )
    # Une Relance au journal : plus jamais de proposition de Relance.
    assert calculer_propositions(session, depot, _horloge(dt.date(2026, 12, 20))) == []


def test_confirmer_un_entretien_saisit_sa_date_et_son_type(monter, session):
    depot = monter(brumeval=_suivi(envoi=dt.date(2026, 11, 2)))
    horloge = _horloge(dt.date(2026, 11, 10))
    proposition = proposer_entretien(session, "brumeval", horloge)
    quand = datetime(2026, 11, 20, 14, 30, tzinfo=PARIS)

    confirmer_proposition(
        session, depot, proposition.id, horloge, date_entretien=quand, type_entretien="technique"
    )

    suivi = depot.suivi("brumeval")
    assert suivi.etat == "en_entretien"
    (entretien,) = [e for e in suivi.evenements if e.type == "entretien"]
    assert (entretien.date, entretien.type_entretien) == (quand, "technique")


def test_un_second_entretien_s_ajoute_sans_nouvelle_transition(monter, session):
    premier = {"date": datetime(2026, 11, 5, 10), "type": "entretien", "type_entretien": "rh"}
    depot = monter(
        brumeval=_suivi("en_entretien", envoi=dt.date(2026, 11, 2), evenements=[premier])
    )
    horloge = _horloge(dt.date(2026, 11, 10))
    proposition = proposer_entretien(session, "brumeval", horloge)

    confirmer_proposition(
        session,
        depot,
        proposition.id,
        horloge,
        date_entretien=datetime(2026, 11, 20, 14, tzinfo=PARIS),
        type_entretien="manager",
    )

    suivi = depot.suivi("brumeval")
    assert suivi.etat == "en_entretien"
    assert [e.type_entretien for e in suivi.evenements if e.type == "entretien"] == [
        "rh",
        "manager",
    ]


def test_confirmer_un_entretien_sans_date_ni_type_est_refuse(monter, session):
    depot = monter(brumeval=_suivi(envoi=dt.date(2026, 11, 2)))
    horloge = _horloge(dt.date(2026, 11, 10))
    proposition = proposer_entretien(session, "brumeval", horloge)

    with pytest.raises(SaisieIncomplete):
        confirmer_proposition(session, depot, proposition.id, horloge)
    with pytest.raises(SaisieIncomplete):
        confirmer_proposition(
            session,
            depot,
            proposition.id,
            horloge,
            date_entretien=datetime(2026, 11, 20, tzinfo=PARIS),
        )

    assert depot.suivi("brumeval").etat == "envoyee"
    assert [p.id for p in lister_propositions(session)] == [proposition.id]


def test_la_date_et_le_type_proposes_servent_de_valeurs_par_defaut(monter, session):
    depot = monter(brumeval=_suivi(envoi=dt.date(2026, 11, 2)))
    horloge = _horloge(dt.date(2026, 11, 10))
    quand = datetime(2026, 11, 20, 9, tzinfo=PARIS)
    proposition = proposer_entretien(
        session, "brumeval", horloge, date_entretien=quand, type_entretien="rh"
    )

    confirmer_proposition(session, depot, proposition.id, horloge)

    (entretien,) = [e for e in depot.suivi("brumeval").evenements if e.type == "entretien"]
    assert (entretien.date, entretien.type_entretien) == (quand, "rh")


def test_les_candidatures_en_preparation_ou_pretes_sont_exposees_pour_le_digest(monter, session):
    depot = monter()
    offre_id = _offre(session)
    en_preparation = creer_candidature(session, depot, offre_id, dt.date(2026, 12, 1))
    session.commit()
    session.add(
        CandidatureEnCache(
            dossier="envoyee",
            etat="envoyee",
            entreprise="Brumeval",
            entreprise_normalisee="brumeval",
            intitule="Data Analyst",
            envoyee_le=dt.date(2026, 11, 2),
        )
    )
    session.commit()

    assert [c.dossier for c in candidatures_en_attente(session)] == [en_preparation.dossier]


def test_la_tache_planifiee_calcule_les_propositions_et_les_enregistre(
    monter, engine, session, monkeypatch
):
    depot = monter(brumeval=_suivi(envoi=dt.date(2026, 11, 2)))
    monkeypatch.setattr(planification, "_depot", lambda: depot)
    monkeypatch.setattr(planification, "_horloge", lambda: _horloge(dt.date(2026, 11, 17)))
    get_engine.cache_clear()
    tache = next(t for t in TACHES_PLANIFIEES if t.nom == "propositions")

    asyncio.run(tache.executer(None))
    asyncio.run(tache.executer(None))  # un second passage ne double rien

    assert [(p.dossier, p.type) for p in lister_propositions(session)] == [("brumeval", "relance")]
    get_engine.cache_clear()
