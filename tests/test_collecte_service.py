import re
from datetime import UTC, date, datetime, timedelta

import pytest
from conftest import en_utc
from sqlalchemy import event, inspect
from sqlalchemy.orm import Session

from assistant_emploi.collecte.models import Apparition, OffreCanonique
from assistant_emploi.collecte.service import InformationsManquantes, enregistrer_offre
from assistant_emploi.collecte.vocabulaire import ChampsCollectes

T0 = datetime(2026, 12, 2, 9, 0, tzinfo=UTC)


def test_une_offre_inconnue_cree_une_offre_canonique_et_une_apparition(session, compter):
    result = enregistrer_offre(
        session,
        source="welcome-to-the-jungle",
        entreprise="Acme",
        titre="Data Engineer",
        ville="Paris",
        url="https://www.welcometothejungle.com/fr/companies/acme/jobs/data-engineer",
        vue_le=T0,
    )
    session.commit()

    assert result.creee is True
    assert compter(OffreCanonique) == 1
    assert compter(Apparition) == 1
    assert result.apparition.source == "welcome-to-the-jungle"
    assert result.apparition.offre_id == result.offre.id


def test_l_identifiant_de_compte_d_une_url_thales_n_est_pas_stocke(session):
    offre = "https://careers.thalesgroup.com/fr/fr/job/R0900001/Data-Scientist-F-H"

    apparition = enregistrer_offre(
        session,
        entreprise="Thales",
        titre="Data Scientist",
        url=offre + "?utm_source=x&userId=fictif",
        vue_le=T0,
    ).apparition
    session.commit()

    assert (apparition.source, apparition.url, apparition.url_normalisee) == (
        "thales",
        offre,
        offre,
    )


def test_la_meme_offre_sur_une_autre_source_ajoute_une_apparition(session, compter):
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
    assert compter(OffreCanonique) == 1
    assert compter(Apparition) == 2
    assert en_utc(seconde.offre.derniere_vue_le) == T0 + timedelta(days=2)


def test_une_offre_hors_fenetre_est_une_nouvelle_offre_canonique(session, compter):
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

    assert compter(OffreCanonique) == 2


def test_un_id_ats_vu_par_deux_sources_est_dedoublonne_meme_si_le_titre_differe(session, compter):
    enregistrer_offre(
        session,
        source="linkedin",
        entreprise="Acme",
        titre="Data Engineer",
        vue_le=T0,
        url="https://boards.greenhouse.io/acme/jobs/4012345006",
    )
    result = enregistrer_offre(
        session,
        source="indeed",
        entreprise="Acme SAS",
        titre="Ingénieur données",
        vue_le=T0,
        url="https://job-boards.greenhouse.io/acme/jobs/4012345006?gh_src=x",
    )
    session.commit()

    assert result.creee is False
    assert compter(OffreCanonique) == 1
    assert compter(Apparition) == 2


def test_une_url_connue_sans_autres_informations_ajoute_une_apparition(session, compter):
    premiere = enregistrer_offre(
        session,
        source="linkedin",
        entreprise="Acme",
        titre="Data Engineer",
        vue_le=T0,
        url="https://www.linkedin.com/jobs/view/3912345678/",
    )

    result = enregistrer_offre(
        session,
        source="manuel",
        url="https://fr.linkedin.com/jobs/view/3912345678?trk=x",
        vue_le=T0,
    )
    session.commit()

    assert result.creee is False
    assert result.offre.id == premiere.offre.id
    assert compter(OffreCanonique) == 1
    assert compter(Apparition) == 2


def test_une_url_inconnue_sans_entreprise_ni_titre_est_refusee(session, compter):
    with pytest.raises(InformationsManquantes):
        enregistrer_offre(
            session, source="manuel", url="https://www.example.com/careers/1", vue_le=T0
        )


def test_la_meme_url_dun_site_inconnu_ajoute_une_apparition(session, compter):
    url = "https://www.example.com/careers/1"
    first = enregistrer_offre(
        session, source="manuel", url=url, entreprise="Acme", titre="Data Engineer", vue_le=T0
    )

    second = enregistrer_offre(
        session, source="manuel", url=url + "?utm_source=mail#postuler", vue_le=T0
    )
    session.commit()

    assert second.creee is False
    assert second.offre.id == first.offre.id
    assert compter(Apparition) == 2


def test_un_vue_le_naif_est_refuse(session):
    with pytest.raises(ValueError, match="fuseau"):
        enregistrer_offre(
            session,
            source="linkedin",
            entreprise="Acme",
            titre="Data Engineer",
            vue_le=datetime(2026, 12, 2, 9, 0),
        )


def test_une_insertion_concurrente_du_meme_id_ats_ajoute_une_apparition(session, engine, compter):
    url = "https://boards.greenhouse.io/acme/jobs/4012345006"

    deja_insere = []

    def concurrent(session_, *_):
        # Un autre worker insère la même Offre entre notre lecture et notre écriture.
        if deja_insere:
            return
        deja_insere.append(True)
        with Session(engine) as autre:
            autre.add(
                OffreCanonique(
                    entreprise="Acme",
                    titre="Data Engineer",
                    cle_ats="greenhouse:acme:4012345006",
                    creee_le=T0,
                    derniere_vue_le=T0,
                )
            )
            autre.commit()

    event.listen(session, "before_flush", concurrent)

    result = enregistrer_offre(
        session, source="linkedin", entreprise="Acme", titre="Data Engineer", url=url, vue_le=T0
    )
    session.commit()

    assert result.creee is False
    assert compter(OffreCanonique) == 1
    assert compter(Apparition) == 1


def test_la_deduplication_ne_charge_pas_toutes_les_offres(session, engine):
    for numero in range(20):
        enregistrer_offre(
            session,
            source="linkedin",
            entreprise=f"Entreprise {numero}",
            titre="Data Engineer",
            ville="Paris",
            url=f"https://www.linkedin.com/jobs/view/{1000 + numero}/",
            vue_le=T0,
        )
    session.commit()
    requetes: list[str] = []

    def espionner(_conn, _cursor, statement, *_):
        requetes.append(statement)

    event.listen(engine, "before_cursor_execute", espionner)
    enregistrer_offre(
        session,
        source="indeed",
        entreprise="Entreprise 3",
        titre="Data Engineer",
        ville="Paris",
        vue_le=T0,
    )

    selects = [r for r in requetes if r.lstrip().upper().startswith("SELECT")]
    assert len(selects) <= 4  # dont les alias d'Entreprise cible


def test_la_deduplication_ne_relit_pas_le_texte_des_apparitions(session, engine):
    # Le polling repousse la dernière vue de chaque Offre encore publiée : toutes restent dans la
    # fenêtre, et relire leurs textes à chaque Offre vue faisait ~40 Mo par Offre sur aspire.
    enregistrer_offre(
        session,
        source="greenhouse",
        entreprise="Acme",
        titre="Data Engineer",
        ville="Paris",
        url="https://boards.greenhouse.io/acme/jobs/4012345006",
        texte="Un long texte d'ATS. " * 1000,
        vue_le=T0,
    )
    session.commit()
    requetes: list[str] = []

    def espionner(_conn, _cursor, statement, *_):
        requetes.append(statement)

    event.listen(engine, "before_cursor_execute", espionner)
    resultat = enregistrer_offre(
        session,
        source="linkedin",
        entreprise="Acme",
        titre="Data Engineer",
        ville="Paris",
        url="https://www.linkedin.com/jobs/view/4242/",
        vue_le=T0 + timedelta(days=1),
    )

    assert resultat.creee is False
    selects = [r for r in requetes if r.lstrip().upper().startswith("SELECT")]
    assert [r for r in selects if re.search(r"\bapparition\.texte\b", r)] == []


def test_les_apparitions_d_une_offre_se_lisent_par_un_index(engine):
    index = inspect(engine).get_indexes("apparition")

    assert ["offre_id"] in [i["column_names"] for i in index]


def _vue(session, jours, source, **champs):
    return enregistrer_offre(
        session,
        source=source,
        entreprise="Acme",
        titre="Data Engineer",
        ville="Paris",
        vue_le=T0 + timedelta(days=jours),
        **champs,
    )


def test_une_nouvelle_apparition_complete_le_contrat_et_le_teletravail_inconnus(session):
    premiere = _vue(session, 0, "linkedin")
    seconde = _vue(session, 1, "indeed", collectes=ChampsCollectes("cdi", "hybride"))
    session.commit()

    assert seconde.offre.id == premiere.offre.id
    assert (seconde.offre.contrat, seconde.offre.teletravail) == ("cdi", "hybride")


def test_une_nouvelle_apparition_n_ecrase_pas_une_valeur_connue(session):
    _vue(session, 0, "linkedin", collectes=ChampsCollectes(contrat="cdi"))
    seconde = _vue(session, 1, "indeed", collectes=ChampsCollectes("cdd", "full_remote"))
    session.commit()

    assert (seconde.offre.contrat, seconde.offre.teletravail) == ("cdi", "full_remote")


def test_une_apparition_sans_contrat_ni_teletravail_ne_les_efface_pas(session):
    _vue(session, 0, "linkedin", collectes=ChampsCollectes("cdi", "sur_site"))
    seconde = _vue(session, 1, "indeed")
    session.commit()

    assert (seconde.offre.contrat, seconde.offre.teletravail) == ("cdi", "sur_site")


def test_la_date_de_publication_va_sur_l_apparition_et_l_offre_garde_la_plus_ancienne(session):
    premiere = enregistrer_offre(
        session,
        source="indeed",
        entreprise="Acme",
        titre="Data Engineer",
        ville="Paris",
        url="https://fr.indeed.com/viewjob?jk=a1b2c3d4e5f60001",
        vue_le=T0,
        publiee_le=date(2026, 12, 1),
    )
    sans_date = enregistrer_offre(
        session,
        source="linkedin",
        entreprise="Acme",
        titre="Data Engineer",
        ville="Paris",
        url="https://www.linkedin.com/jobs/view/4000000001/",
        vue_le=T0 + timedelta(hours=1),
    )
    plus_ancienne = enregistrer_offre(
        session,
        source="indeed",
        entreprise="Acme",
        titre="Data Engineer",
        ville="Paris",
        url="https://fr.indeed.com/viewjob?jk=a1b2c3d4e5f60001",
        vue_le=T0 + timedelta(days=1),
        publiee_le=date(2026, 11, 28),
    )
    session.commit()

    assert premiere.apparition.publiee_le == date(2026, 12, 1)
    assert sans_date.apparition.publiee_le is None
    assert plus_ancienne.offre.id == premiere.offre.id
    assert plus_ancienne.offre.publiee_le == date(
        2026, 11, 28
    )  # la plus ancienne de ses Apparitions


def test_une_offre_sans_aucune_date_de_publication_n_en_a_pas(session):
    resultat = enregistrer_offre(
        session, source="manuel", entreprise="Acme", titre="Data Engineer", vue_le=T0
    )

    assert resultat.offre.publiee_le is None


def test_la_premiere_candidate_refusee_par_le_garde_meme_source_la_seconde_est_retenue(session):
    def voir(source, url):
        resultat = enregistrer_offre(
            session,
            source=source,
            entreprise="Acme",
            titre="Data Engineer",
            ville="Paris",
            url=url,
            vue_le=T0,
        )
        session.commit()
        return resultat.offre.id

    hellowork = "https://www.hellowork.com/fr-fr/emplois/{}.html"
    france_travail = "https://candidat.francetravail.fr/offres/recherche/detail/{}"
    premiere = voir("hellowork", hellowork.format(1))
    assert voir("francetravail", france_travail.format(2)) == premiere  # Sources différentes
    seconde = voir("francetravail", france_travail.format(3))  # 2e ID France Travail : à part
    assert seconde != premiere

    # Un autre ID HelloWork : la 1re candidate (déjà un ID HelloWork) est refusée, la 2e retenue.
    assert voir("hellowork", hellowork.format(4)) == seconde


def test_l_apparition_d_un_texte_partiel_le_garde_marque_et_celle_d_un_texte_complet_ne_l_est_pas(
    session,
):
    partielle = enregistrer_offre(
        session,
        source="francetravail",
        entreprise="Acme",
        titre="Data Engineer",
        ville="Paris",
        texte="Vous construirez des pipelines...",
        texte_partiel=True,
        vue_le=T0,
    )
    complete = enregistrer_offre(
        session,
        source="linkedin",
        entreprise="Acme",
        titre="Data Engineer",
        ville="Paris",
        texte="Texte entier de l'annonce.",
        vue_le=T0 + timedelta(days=1),
    )
    session.commit()

    assert partielle.apparition.texte_partiel is True
    assert complete.apparition.texte_partiel is False


def _avec_textes(session, *textes: tuple[str | None, bool]) -> OffreCanonique:
    for i, (texte, partiel) in enumerate(textes):
        resultat = enregistrer_offre(
            session,
            source=f"source-{i}",
            entreprise="Acme",
            titre="Data Engineer",
            ville="Paris",
            texte=texte,
            texte_partiel=partiel,
            vue_le=T0 + timedelta(days=i),
        )
    session.commit()
    return resultat.offre


def test_un_texte_complet_est_prefere_a_un_texte_partiel_meme_plus_long(session):
    offre = _avec_textes(
        session, ("Un extrait d'alerte assez long ...", True), ("Texte entier", False)
    )

    assert offre.texte_retenu == "Texte entier"
    assert offre.texte_retenu_partiel is False


def test_sans_texte_complet_le_plus_long_des_textes_partiels_est_retenu_et_marque_partiel(session):
    offre = _avec_textes(session, ("Court ...", True), ("Un extrait plus long ...", True))

    assert offre.texte_retenu == "Un extrait plus long ..."
    assert offre.texte_retenu_partiel is True


def test_entre_deux_textes_complets_le_plus_long_l_emporte(session):
    offre = _avec_textes(session, ("Court", False), ("Plus long que l'autre", False))

    assert offre.texte_retenu == "Plus long que l'autre"


def test_une_offre_sans_texte_ou_au_texte_blanc_n_en_retient_aucun(session):
    offre = _avec_textes(session, (None, False), ("   ", True))

    assert offre.texte_retenu is None
    assert offre.texte_retenu_partiel is False


def test_une_offre_sans_ville_prend_la_ville_de_la_premiere_apparition_qui_en_a_une(session):
    def voir(source, ville):
        resultat = enregistrer_offre(
            session,
            source=source,
            entreprise="Acme",
            titre="Data Engineer",
            ville=ville,
            vue_le=T0,
        )
        session.commit()
        return resultat.offre

    sans_ville = voir("wttj", "")
    assert voir("hellowork", "Paris").id == sans_ville.id
    assert sans_ville.ville == "Paris"
    # Une alerte à Lyon n'est plus rapprochée : l'Offre est désormais à Paris.
    assert voir("francetravail", "Lyon").id != sans_ville.id
