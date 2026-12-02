from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import func, select

from assistant_emploi.collecte.models import Apparition, OffreCanonique
from assistant_emploi.collecte.service import InformationsManquantes, enregistrer_offre

T0 = datetime(2026, 12, 2, 9, 0, tzinfo=UTC)


def compter(session, modele) -> int:
    return session.scalar(select(func.count()).select_from(modele))


def test_une_offre_inconnue_cree_une_offre_canonique_et_une_apparition(session):
    resultat = enregistrer_offre(
        session,
        source="welcome-to-the-jungle",
        entreprise="Acme",
        titre="Data Engineer",
        ville="Paris",
        url="https://www.welcometothejungle.com/fr/companies/acme/jobs/data-engineer",
        vue_le=T0,
    )
    session.commit()

    assert resultat.creee is True
    assert compter(session, OffreCanonique) == 1
    assert compter(session, Apparition) == 1
    assert resultat.apparition.source == "welcome-to-the-jungle"
    assert resultat.apparition.offre_id == resultat.offre.id


def test_la_meme_offre_sur_une_autre_source_ajoute_une_apparition(session):
    premiere = enregistrer_offre(
        session,
        source="linkedin",
        entreprise="Acme",
        titre="Data Engineer",
        ville="Paris",
        vue_le=T0,
    )
    seconde = enregistrer_offre(
        session,
        source="indeed",
        entreprise="ACME SAS",
        titre="Data Engineer (H/F)",
        ville="Paris 9e",
        vue_le=T0 + timedelta(days=2),
    )
    session.commit()

    assert seconde.creee is False
    assert seconde.offre.id == premiere.offre.id
    assert compter(session, OffreCanonique) == 1
    assert compter(session, Apparition) == 2
    # SQLite rend des datetimes naïfs.
    assert seconde.offre.derniere_vue_le.replace(tzinfo=UTC) == T0 + timedelta(days=2)


def test_une_offre_hors_fenetre_est_une_nouvelle_offre_canonique(session):
    enregistrer_offre(
        session,
        source="linkedin",
        entreprise="Acme",
        titre="Data Engineer",
        ville="Paris",
        vue_le=T0,
    )
    enregistrer_offre(
        session,
        source="indeed",
        entreprise="Acme",
        titre="Data Engineer",
        ville="Paris",
        vue_le=T0 + timedelta(days=60),
    )
    session.commit()

    assert compter(session, OffreCanonique) == 2


def test_un_id_ats_vu_par_deux_sources_est_dedoublonne_meme_si_le_titre_differe(session):
    enregistrer_offre(
        session,
        source="linkedin",
        entreprise="Acme",
        titre="Data Engineer",
        vue_le=T0,
        url="https://boards.greenhouse.io/acme/jobs/4012345006",
    )
    resultat = enregistrer_offre(
        session,
        source="indeed",
        entreprise="Acme SAS",
        titre="Ingénieur données",
        vue_le=T0,
        url="https://job-boards.greenhouse.io/acme/jobs/4012345006?gh_src=x",
    )
    session.commit()

    assert resultat.creee is False
    assert compter(session, OffreCanonique) == 1
    assert compter(session, Apparition) == 2


def test_une_url_connue_sans_autres_informations_ajoute_une_apparition(session):
    premiere = enregistrer_offre(
        session,
        source="linkedin",
        entreprise="Acme",
        titre="Data Engineer",
        vue_le=T0,
        url="https://www.linkedin.com/jobs/view/3912345678/",
    )

    resultat = enregistrer_offre(
        session,
        source="manuel",
        url="https://fr.linkedin.com/jobs/view/3912345678?trk=x",
        vue_le=T0,
    )
    session.commit()

    assert resultat.creee is False
    assert resultat.offre.id == premiere.offre.id
    assert compter(session, OffreCanonique) == 1
    assert compter(session, Apparition) == 2


def test_une_url_inconnue_sans_entreprise_ni_titre_est_refusee(session):
    with pytest.raises(InformationsManquantes):
        enregistrer_offre(
            session, source="manuel", url="https://www.example.com/careers/1", vue_le=T0
        )
