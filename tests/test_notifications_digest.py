"""Le Digest : une notification par jour, « N Offres à regarder », les meilleures Offres en
corps ; aucune notification un jour sans Offre à regarder.

Le seam est `notifications.digest.envoyer_digest`, devant le port `Push` factice ; les Offres
viennent de la base (`evaluer`), jamais d'un mock.
"""

import datetime as dt
from datetime import UTC, datetime

import pytest

from assistant_emploi.horloge import PARIS, HorlogeReglable
from assistant_emploi.notifications.digest import (
    SectionsDigest,
    compter_digests_envoyes,
    envoyer_digest,
)
from assistant_emploi.notifications.factice import PushFactice
from assistant_emploi.notifications.port import Destinataire
from assistant_emploi.notifications.service import abonner
from assistant_emploi.suivi.models import CandidatureEnCache
from assistant_emploi.suivi.tri import ecarter, lire_tri

LE_4_DECEMBRE = HorlogeReglable(datetime(2026, 12, 4, 8, tzinfo=PARIS))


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


def test_le_digest_titre_le_nombre_d_offres_et_cite_les_trois_meilleures(evaluer, session, push):
    evaluer("Pixelia", score=64.0)
    evaluer("Cobaltix", score=88.0)
    evaluer("Verdalia", score=71.0)
    evaluer("Lumidoc", score=52.0)

    envoyer_digest(session, push, horloge=LE_4_DECEMBRE)

    [envoi] = push.envoyees
    assert envoi.notification.titre == "4 Offres à regarder"
    assert envoi.notification.corps.splitlines() == [
        "88 · Ingénieur data · Cobaltix",
        "71 · Ingénieur data · Verdalia",
        "64 · Ingénieur data · Pixelia",
    ]
    assert envoi.notification.url == "/tri"


def test_les_offres_passer_eliminees_ou_deja_triees_ne_sont_pas_a_regarder(evaluer, session, push):
    evaluer("Pixelia", score=70.0)
    evaluer("Cobaltix", verdict="passer", score=20.0)
    evaluer("Verdalia", elimination="pre_tri")
    ecartee = evaluer("Lumidoc", score=90.0)
    ecarter(session, ecartee, LE_4_DECEMBRE, note="trop loin")
    session.commit()

    envoyer_digest(session, push, horloge=LE_4_DECEMBRE)

    [envoi] = push.envoyees
    assert envoi.notification.titre == "1 Offre à regarder"
    assert envoi.notification.corps == "70 · Ingénieur data · Pixelia"


def test_un_jour_sans_offre_a_regarder_aucune_notification_ne_part(evaluer, session, push):
    evaluer("Cobaltix", verdict="passer", score=20.0)
    evaluer("Verdalia", elimination="pre_tri")

    resultat = envoyer_digest(session, push, horloge=LE_4_DECEMBRE)

    assert push.envoyees == []
    assert resultat is None


def test_chaque_digest_envoye_est_compte_pour_le_slo(evaluer, session, push):
    evaluer("Pixelia")
    assert compter_digests_envoyes(session) == 0

    envoyer_digest(session, push, horloge=LE_4_DECEMBRE)
    session.commit()
    evaluer("Cobaltix")
    envoyer_digest(session, push, horloge=HorlogeReglable(datetime(2026, 12, 5, 8, tzinfo=PARIS)))
    session.commit()

    assert compter_digests_envoyes(session) == 2


def test_un_seul_digest_par_jour_meme_si_la_tache_repasse(evaluer, session, push):
    evaluer("Pixelia")

    envoyer_digest(session, push, horloge=LE_4_DECEMBRE)
    session.commit()
    deuxieme = envoyer_digest(session, push, horloge=LE_4_DECEMBRE)

    assert deuxieme is None
    assert len(push.envoyees) == 1
    assert compter_digests_envoyes(session) == 1


def test_un_digest_qui_n_atteint_aucun_appareil_n_est_pas_compte_et_peut_etre_renvoye(
    evaluer, session, push
):
    evaluer("Pixelia")
    push.echouer("https://push.example/a", OSError("réseau"))

    envoyer_digest(session, push, horloge=LE_4_DECEMBRE)
    session.commit()

    assert compter_digests_envoyes(session) == 0


def test_un_module_ajoute_des_lignes_complementaires_apres_les_offres(evaluer, session, push):
    evaluer("Pixelia", score=70.0)
    sections = SectionsDigest()
    jours_demandes = []

    def candidatures_en_attente(session, jour):
        jours_demandes.append(jour)
        return ["2 Candidatures en attente"]

    sections.ajouter(candidatures_en_attente)
    sections.ajouter(lambda session, jour: ["1 Entreprise cible ajoutée", "Lumidoc"])

    envoyer_digest(session, push, horloge=LE_4_DECEMBRE, sections=sections)

    [envoi] = push.envoyees
    assert envoi.notification.corps.splitlines() == [
        "70 · Ingénieur data · Pixelia",
        "2 Candidatures en attente",
        "1 Entreprise cible ajoutée",
        "Lumidoc",
    ]
    assert jours_demandes == [LE_4_DECEMBRE.aujourd_hui()]


def test_des_lignes_complementaires_ne_declenchent_pas_un_digest_sans_offre(session, push):
    sections = SectionsDigest()
    sections.ajouter(lambda session, jour: ["2 Candidatures en attente"])

    resultat = envoyer_digest(session, push, horloge=LE_4_DECEMBRE, sections=sections)

    assert (resultat, push.envoyees) == (None, [])


def test_une_section_en_panne_n_empeche_pas_le_digest(evaluer, session, push):
    evaluer("Pixelia", score=70.0)
    sections = SectionsDigest()

    def en_panne(session, jour):
        raise RuntimeError("section cassée")

    sections.ajouter(en_panne)
    sections.ajouter(lambda session, jour: ["1 Entreprise cible ajoutée"])

    envoyer_digest(session, push, horloge=LE_4_DECEMBRE, sections=sections)

    [envoi] = push.envoyees
    assert envoi.notification.corps.splitlines() == [
        "70 · Ingénieur data · Pixelia",
        "1 Entreprise cible ajoutée",
    ]


def test_une_offre_chez_une_entreprise_deja_candidatee_le_rappelle_dans_le_digest(
    evaluer, session, push
):
    evaluer("Cobaltix", score=88.0)
    evaluer("Pixelia", score=70.0)
    session.add(
        CandidatureEnCache(
            dossier="Cobaltix_2026-11-02",
            etat="envoyee",
            entreprise="Cobaltix",
            entreprise_normalisee="cobaltix",
            intitule="Data Analyst",
            creee_le=dt.date(2026, 11, 1),
            envoyee_le=dt.date(2026, 11, 2),
        )
    )
    session.commit()

    envoyer_digest(session, push, horloge=LE_4_DECEMBRE)

    [envoi] = push.envoyees
    assert envoi.notification.corps.splitlines() == [
        "88 · Ingénieur data · Cobaltix · déjà candidaté le 02/11 (envoyée)",
        "70 · Ingénieur data · Pixelia",
    ]


LE_5_DECEMBRE = HorlogeReglable(datetime(2026, 12, 5, 8, tzinfo=PARIS))


def test_une_offre_deja_presentee_par_un_digest_n_y_revient_pas(evaluer, session, push):
    evaluer("Pixelia", score=70.0)
    envoyer_digest(session, push, horloge=LE_4_DECEMBRE)
    session.commit()
    evaluer("Cobaltix", score=60.0)

    envoyer_digest(session, push, horloge=LE_5_DECEMBRE)

    lendemain = push.envoyees[1].notification
    assert lendemain.titre == "1 Offre à regarder"
    assert lendemain.corps == "60 · Ingénieur data · Cobaltix"


def test_un_jour_sans_nouvelle_offre_aucun_digest_ne_part_mais_la_pile_du_tri_reste_entiere(
    evaluer, session, push
):
    evaluer("Pixelia", score=70.0)
    envoyer_digest(session, push, horloge=LE_4_DECEMBRE)
    session.commit()

    resultat = envoyer_digest(session, push, horloge=LE_5_DECEMBRE)

    assert resultat is None
    assert len(push.envoyees) == 1
    assert compter_digests_envoyes(session) == 1
    assert [o.offre.entreprise for o in lire_tri(session).pile] == ["Pixelia"]


def test_un_digest_qui_n_atteint_aucun_appareil_ne_presente_pas_ses_offres(evaluer, session, push):
    evaluer("Pixelia", score=70.0)
    push.echouer("https://push.example/a", OSError("réseau"))
    envoyer_digest(session, push, horloge=LE_4_DECEMBRE)
    session.commit()

    retour = PushFactice()
    envoyer_digest(session, retour, horloge=LE_4_DECEMBRE)

    assert retour.envoyees[0].notification.titre == "1 Offre à regarder"


def test_le_digest_garde_les_meilleures_offres_et_compte_celles_a_labelliser_sans_score(
    evaluer, a_l_aveugle, session, push
):
    evaluer("Cobaltix", score=88.0)
    evaluer("Verdalia", score=71.0)
    a_l_aveugle(evaluer("Pixelia", score=41.0))
    a_l_aveugle(evaluer("Lumidoc", verdict="passer", score=20.0))

    envoyer_digest(session, push, horloge=LE_4_DECEMBRE)

    [envoi] = push.envoyees
    assert envoi.notification.titre == "4 Offres à regarder"
    assert envoi.notification.corps.splitlines() == [
        "88 · Ingénieur data · Cobaltix",
        "71 · Ingénieur data · Verdalia",
        "+ 2 Offres à labelliser",
    ]


def test_le_digest_ignore_les_offres_tirage_a_l_aveugle_ou_devoilees(
    evaluer, a_l_aveugle, session, push
):
    from assistant_emploi.evaluation.golden_set import devoiler

    evaluer("Cobaltix", score=88.0)
    a_l_aveugle(evaluer("Pixelia", score=41.0), "tirage")
    devoilee = a_l_aveugle(evaluer("Lumidoc", verdict="passer", score=20.0), "tirage")
    devoiler(session, devoilee, LE_4_DECEMBRE)
    session.commit()

    envoyer_digest(session, push, horloge=LE_4_DECEMBRE)

    [envoi] = push.envoyees
    assert envoi.notification.titre == "1 Offre à regarder"
    assert envoi.notification.corps.splitlines() == ["88 · Ingénieur data · Cobaltix"]


def test_un_digest_sans_autre_offre_que_des_offres_tirage_n_est_pas_envoye(
    evaluer, a_l_aveugle, session, push
):
    a_l_aveugle(evaluer("Pixelia", score=41.0), "tirage")

    assert envoyer_digest(session, push, horloge=LE_4_DECEMBRE) is None
    assert push.envoyees == []
