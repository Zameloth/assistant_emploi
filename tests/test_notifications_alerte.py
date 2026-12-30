"""L'Alerte immédiate : part après l'Adéquation complète d'une Offre marquée (seuil de
`attentes.yaml`, évalué par le pipeline), une seule fois.

Le seam est `notifications.alerte.envoyer_alerte_immediate`, devant le port `Push` factice.
"""

from datetime import UTC, datetime

import pytest
from sqlalchemy import select

from assistant_emploi.adequation.models import Adequation
from assistant_emploi.collecte.models import OffreCanonique
from assistant_emploi.horloge import PARIS, HorlogeReglable
from assistant_emploi.notifications.alerte import envoyer_alerte_immediate
from assistant_emploi.notifications.factice import PushFactice
from assistant_emploi.notifications.models import PresentationOffre
from assistant_emploi.notifications.port import Destinataire
from assistant_emploi.notifications.presentation import offres_presentees
from assistant_emploi.notifications.service import abonner
from assistant_emploi.suivi.models import CandidatureEnCache, OffreTriee

LE_4_DECEMBRE = HorlogeReglable(datetime(2026, 12, 4, 10, 30, tzinfo=PARIS))


@pytest.fixture
def push() -> PushFactice:
    return PushFactice()


@pytest.fixture(autouse=True)
def un_appareil(session):
    abonner(
        session,
        Destinataire("https://push.example/a", "pa", "aa"),
        libelle="iPhone",
        maintenant=datetime(2026, 12, 1, tzinfo=UTC),
    )
    session.commit()


def _avec_contrat(session, offre_id: int, contrat: str) -> None:
    ligne = session.scalar(select(Adequation).where(Adequation.offre_id == offre_id))
    ligne.champs = {**ligne.champs, "contrat": contrat}
    session.commit()


def test_l_alerte_titre_score_intitule_entreprise_et_dit_lieu_contrat_premiere_justification(
    evaluer, session, push
):
    offre = evaluer("Pixelia", score=91.0, alerte=True)
    _avec_contrat(session, offre, "cdi")

    envoyer_alerte_immediate(session, push, offre, horloge=LE_4_DECEMBRE)

    [envoi] = push.envoyees
    assert envoi.notification.titre == "91 · Ingénieur data · Pixelia"
    assert envoi.notification.corps == "Paris · CDI · Python et SQL au quotidien."
    assert envoi.notification.url == f"/offres/{offre}"
    assert envoi.notification.urgence == "high"


def test_un_contrat_inconnu_est_dit_inconnu(evaluer, session, push):
    offre = evaluer("Pixelia", score=91.0, alerte=True)

    envoyer_alerte_immediate(session, push, offre, horloge=LE_4_DECEMBRE)

    assert push.envoyees[0].notification.corps.startswith("Paris · contrat inconnu · ")


def test_le_contrat_stocke_sur_l_offre_l_emporte_sur_celui_de_l_adequation(evaluer, session, push):
    offre = evaluer("Pixelia", score=91.0, alerte=True)
    _avec_contrat(session, offre, "cdd")
    session.get_one(OffreCanonique, offre).contrat = "cdi"
    session.commit()

    envoyer_alerte_immediate(session, push, offre, horloge=LE_4_DECEMBRE)

    assert push.envoyees[0].notification.corps.startswith("Paris · CDI · ")


def test_une_offre_sous_le_seuil_n_envoie_aucune_alerte(evaluer, session, push):
    offre = evaluer("Pixelia", score=60.0, alerte=False)

    resultat = envoyer_alerte_immediate(session, push, offre, horloge=LE_4_DECEMBRE)

    assert (resultat, push.envoyees) == (None, [])


def test_une_adequation_non_terminee_n_envoie_aucune_alerte(evaluer, session, push):
    offre = evaluer("Pixelia", etape="pre_tri_fait", alerte=False)

    assert envoyer_alerte_immediate(session, push, offre, horloge=LE_4_DECEMBRE) is None
    assert push.envoyees == []


def test_l_alerte_ne_part_qu_une_fois_meme_si_le_travail_est_repris(evaluer, session, push):
    offre = evaluer("Pixelia", score=91.0, alerte=True)

    envoyer_alerte_immediate(session, push, offre, horloge=LE_4_DECEMBRE)
    session.commit()
    envoyer_alerte_immediate(session, push, offre, horloge=LE_4_DECEMBRE)

    assert len(push.envoyees) == 1


def test_une_alerte_qu_aucun_appareil_n_a_recue_part_a_la_reprise(evaluer, session, push):
    offre = evaluer("Pixelia", score=91.0, alerte=True)
    push.echouer("https://push.example/a", OSError("réseau"))
    envoyer_alerte_immediate(session, push, offre, horloge=LE_4_DECEMBRE)
    session.commit()
    assert push.envoyees == []

    push2 = PushFactice()
    envoyer_alerte_immediate(session, push2, offre, horloge=LE_4_DECEMBRE)

    assert len(push2.envoyees) == 1


def test_un_contrat_compose_est_lisible(evaluer, session, push):
    offre = evaluer("Pixelia", score=91.0, alerte=True)
    _avec_contrat(session, offre, "contrat_pro")

    envoyer_alerte_immediate(session, push, offre, horloge=LE_4_DECEMBRE)

    assert push.envoyees[0].notification.corps.startswith("Paris · contrat pro · ")


def test_une_adequation_sans_critere_donne_une_alerte_sans_justification(evaluer, session, push):
    offre = evaluer("Pixelia", score=91.0, alerte=True)
    ligne = session.scalar(select(Adequation).where(Adequation.offre_id == offre))
    ligne.criteres = []
    session.commit()

    envoyer_alerte_immediate(session, push, offre, horloge=LE_4_DECEMBRE)

    assert push.envoyees[0].notification.corps == "Paris · contrat inconnu"


def test_une_alerte_recue_presente_l_offre_qui_ne_reviendra_pas_dans_le_digest(
    evaluer, session, push
):
    offre = evaluer("Pixelia", score=91.0, alerte=True)

    envoyer_alerte_immediate(session, push, offre, horloge=LE_4_DECEMBRE)
    session.commit()

    assert offres_presentees(session) == {offre}


def test_une_alerte_sans_appareil_atteint_ne_presente_pas_l_offre(evaluer, session, push):
    offre = evaluer("Pixelia", score=91.0, alerte=True)
    push.echouer("https://push.example/a", OSError("réseau"))

    envoyer_alerte_immediate(session, push, offre, horloge=LE_4_DECEMBRE)
    session.commit()

    assert offres_presentees(session) == set()


def test_une_offre_a_l_aveugle_recoit_une_notification_neutre_jamais_une_alerte_immediate(
    evaluer, a_l_aveugle, session, push
):
    haute = a_l_aveugle(evaluer("Pixelia", score=91.0, alerte=True))
    basse = a_l_aveugle(evaluer("Cobaltix", verdict="passer", score=12.0))

    for offre in (haute, basse):
        envoyer_alerte_immediate(session, push, offre, horloge=LE_4_DECEMBRE)
    session.commit()

    [premiere, seconde] = [e.notification for e in push.envoyees]
    assert (premiere.titre, premiere.corps) == (
        "Une Offre à labelliser",
        "Ingénieur data · Pixelia",
    )
    assert (seconde.titre, seconde.corps) == ("Une Offre à labelliser", "Ingénieur data · Cobaltix")
    assert (premiere.url, premiere.urgence) == (seconde.url, seconde.urgence) == ("/tri", "high")
    assert {haute, basse} <= offres_presentees(session)


def test_la_notification_neutre_ne_part_qu_une_fois_et_attend_un_appareil(
    evaluer, a_l_aveugle, session, push
):
    offre = a_l_aveugle(evaluer("Pixelia", score=40.0))
    push.echouer("https://push.example/a", OSError("réseau"))
    envoyer_alerte_immediate(session, push, offre, horloge=LE_4_DECEMBRE)
    session.commit()
    assert offre not in offres_presentees(session)

    marche = PushFactice()
    envoyer_alerte_immediate(session, marche, offre, horloge=LE_4_DECEMBRE)
    session.commit()
    envoyer_alerte_immediate(session, marche, offre, horloge=LE_4_DECEMBRE)

    assert len(marche.envoyees) == 1


def test_une_offre_d_alerte_devoilee_ne_recoit_jamais_d_alerte_immediate(
    evaluer, a_l_aveugle, session, push
):
    from assistant_emploi.evaluation.golden_set import devoiler

    offre = a_l_aveugle(evaluer("Pixelia", score=91.0, alerte=True))
    devoiler(session, offre, LE_4_DECEMBRE)  # L'utilisateur vient de voir le score au Tri
    session.commit()

    resultat = envoyer_alerte_immediate(session, push, offre, horloge=LE_4_DECEMBRE)

    assert resultat is None
    assert push.envoyees == []


@pytest.mark.parametrize("devoilee", [False, True])
def test_une_offre_tirage_ne_declenche_aucune_notification_meme_devoilee(
    evaluer, a_l_aveugle, session, push, devoilee
):
    from assistant_emploi.evaluation.golden_set import devoiler

    haute = a_l_aveugle(evaluer("Pixelia", score=91.0, alerte=True), "tirage")
    basse = a_l_aveugle(evaluer("Cobaltix", verdict="passer", score=12.0), "tirage")
    if devoilee:
        for offre in (haute, basse):
            devoiler(session, offre, LE_4_DECEMBRE)  # L'utilisateur vient de voir le score au Tri
        session.commit()

    resultats = [
        envoyer_alerte_immediate(session, push, offre, horloge=LE_4_DECEMBRE)
        for offre in (haute, basse)
    ]

    assert resultats == [None, None]
    assert push.envoyees == []


@pytest.mark.parametrize("deja", ["presentee", "decidee", "candidatee"])
def test_une_offre_deja_vue_par_l_utilisateur_n_a_plus_d_alerte(evaluer, session, push, deja):
    """L'Offre gardée d'une fusion (#153) hérite d'une présentation, d'une
    décision ou d'une Candidature alors que sa
    première Adéquation est encore en file : ce n'est plus une nouvelle."""
    offre = evaluer("Pixelia", score=91.0, alerte=True)
    quand = datetime(2026, 12, 3, 9, tzinfo=UTC)
    session.add(
        {
            "presentee": PresentationOffre(offre_id=offre, presentee_le=quand, par="digest"),
            "decidee": OffreTriee(offre_id=offre, decision="ecartee", decidee_le=quand),
            "candidatee": CandidatureEnCache(
                dossier="Pixelia_2026-12-03", offre_id=offre, etat="en_preparation",
                entreprise="Pixelia", entreprise_normalisee="pixelia", intitule="Ingénieur data",
            ),
        }[deja]
    )  # fmt: skip
    session.flush()

    assert envoyer_alerte_immediate(session, push, offre, horloge=LE_4_DECEMBRE) is None
    assert push.envoyees == []
