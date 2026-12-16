"""Enrichissement d'une Offre dont l'URL révèle un ATS supporté."""

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
from conftest import en_utc

from assistant_emploi.collecte.ats import (
    ClientEnregistre,
    ErreurAts,
    Greenhouse,
    Lever,
    OffreAts,
    Reponse,
)
from assistant_emploi.collecte.ats.enrichissement import (
    appliquer_enrichissement,
    enrichir_par_lien,
    recuperer_par_lien,
)
from assistant_emploi.collecte.models import Apparition
from assistant_emploi.collecte.service import enregistrer_offre
from assistant_emploi.collecte.vocabulaire import ChampsCollectes

FIXTURES = Path(__file__).parent / "fixtures" / "ats"
T0 = datetime(2026, 12, 2, 9, 0, tzinfo=UTC)
URL_GREENHOUSE = "https://job-boards.greenhouse.io/exemple-robotique/jobs/2106255280"
API_GREENHOUSE = "https://boards-api.greenhouse.io/v1/boards/exemple-robotique/jobs/2106255280"


def _json(nom: str):
    return json.loads((FIXTURES / nom).read_text(encoding="utf-8"))


def _greenhouse():
    client = ClientEnregistre({API_GREENHOUSE: Reponse(200, _json("greenhouse_offre.json"))})
    return {"greenhouse": Greenhouse(client)}, client


def _offre_par_url(session, url, **kwargs):
    resultat = enregistrer_offre(
        session, entreprise="Exemple Robotique", titre="Ingénieur IA", url=url, vue_le=T0, **kwargs
    )
    session.commit()
    return resultat.offre


class _AtsFactice:
    """Un ATS qui rend une Offre fixe, et note ce que la session contenait au moment de l'appel."""

    nom = "greenhouse"

    def __init__(self, session=None, **champs):
        self._session = session
        self.en_attente_pendant_l_appel = None
        self._offre = OffreAts(
            cle_ats="greenhouse:exemple-robotique:2106255280",
            intitule="Ingénieur IA",
            entreprise="Exemple Robotique",
            lieu=champs.get("lieu", "Paris, France"),
            contrat="cdi",
            teletravail="hybride",
            texte="Texte complet de l'Offre.",
            langue="fr",
            url_candidature=URL_GREENHOUSE,
        )

    def recuperer(self, slug, id_offre, *, entreprise=None):
        if self._session is not None:
            self.en_attente_pendant_l_appel = (len(self._session.new), len(self._session.dirty))
        return self._offre

    def lister(self, slug, *, entreprise=None):
        return [self._offre]


def test_une_offre_dont_l_url_revele_un_ats_recoit_son_texte_complet_et_sa_ville(session):
    offre = _offre_par_url(session, URL_GREENHOUSE)
    registre, _ = _greenhouse()

    enrichie = enrichir_par_lien(session, offre, registre, vue_le=T0)
    session.commit()

    (apparition,) = offre.apparitions
    assert apparition.texte == enrichie.texte
    assert "Déployer en production" in apparition.texte
    assert offre.ville == "Paris"  # et non « Paris, France »
    # L'appelant récupère aussi le contrat, le télétravail et la langue.
    assert (enrichie.contrat, enrichie.teletravail, enrichie.langue) == (None, None, "fr")


def test_le_texte_complet_de_l_ats_remet_le_caractere_partiel_de_l_apparition_a_faux(session):
    offre = _offre_par_url(session, URL_GREENHOUSE, texte="Un extrait...", texte_partiel=True)
    registre, _ = _greenhouse()

    enrichir_par_lien(session, offre, registre, vue_le=T0)
    session.commit()

    (apparition,) = offre.apparitions
    assert apparition.texte_partiel is False
    assert offre.texte_retenu_partiel is False


def test_l_enrichissement_complete_le_contrat_et_le_teletravail_sans_ecraser(session):
    offre = _offre_par_url(session, URL_GREENHOUSE, collectes=ChampsCollectes(contrat="cdd"))
    ats = _AtsFactice()  # l'ATS dit cdi et hybride

    enrichir_par_lien(session, offre, {"greenhouse": ats}, vue_le=T0)
    session.commit()

    assert (offre.contrat, offre.teletravail) == ("cdd", "hybride")


def test_enrichir_deux_fois_ne_cree_pas_d_apparition_en_double(session, compter):
    offre = _offre_par_url(session, URL_GREENHOUSE, source="alerte-email")
    registre, _ = _greenhouse()

    enrichir_par_lien(session, offre, registre, vue_le=T0)
    session.commit()
    apres_le_premier = len(offre.apparitions)
    enrichir_par_lien(session, offre, registre, vue_le=T0)
    session.commit()

    assert apres_le_premier == 2
    assert len(offre.apparitions) == apres_le_premier
    assert compter(Apparition) == 2
    assert [a.source for a in offre.apparitions] == ["alerte-email", "greenhouse"]
    assert offre.apparitions[0].texte is None
    assert "Déployer en production" in offre.apparitions[1].texte


def test_une_offre_vue_par_son_url_d_ats_n_ajoute_pas_d_apparition(session):
    offre = _offre_par_url(session, URL_GREENHOUSE)
    registre, _ = _greenhouse()

    enrichir_par_lien(session, offre, registre, vue_le=T0)
    enrichir_par_lien(session, offre, registre, vue_le=T0)

    assert [a.source for a in offre.apparitions] == ["greenhouse"]


def test_l_appel_a_l_ats_precede_toute_ecriture_en_session(session):
    offre = _offre_par_url(session, URL_GREENHOUSE, source="alerte-email")
    ats = _AtsFactice(session)

    enrichir_par_lien(session, offre, {"greenhouse": ats}, vue_le=T0)

    assert ats.en_attente_pendant_l_appel == (0, 0)


def test_une_erreur_de_l_ats_n_ecrit_rien(session, compter):
    class Panne(_AtsFactice):
        def recuperer(self, slug, id_offre, *, entreprise=None):
            raise ErreurAts("503")

    offre = _offre_par_url(session, URL_GREENHOUSE, source="alerte-email")

    with pytest.raises(ErreurAts):
        enrichir_par_lien(session, offre, {"greenhouse": Panne()}, vue_le=T0)

    assert compter(Apparition) == 1
    assert not session.new and not session.dirty


def test_la_ville_n_est_reprise_que_si_le_lieu_est_sans_ambiguite(session):
    multiple = _offre_par_url(session, URL_GREENHOUSE)
    ats = _AtsFactice(lieu="Paris, Île-de-France, France ; Lyon")

    enrichir_par_lien(session, multiple, {"greenhouse": ats}, vue_le=T0)

    assert multiple.ville == ""

    connue = enregistrer_offre(
        session,
        entreprise="Autre",
        titre="Poste",
        ville="Nantes",
        url=URL_GREENHOUSE + "1",
        vue_le=T0,
    ).offre
    enrichir_par_lien(session, connue, {"greenhouse": _AtsFactice()}, vue_le=T0)

    assert connue.ville == "Nantes"


def test_vue_le_sans_fuseau_est_lu_comme_de_l_utc(session):
    offre = _offre_par_url(session, URL_GREENHOUSE, source="alerte-email")
    registre, _ = _greenhouse()

    enrichir_par_lien(session, offre, registre, vue_le=datetime(2026, 12, 3, 8, 0))
    session.commit()

    assert en_utc(offre.apparitions[1].vue_le) == datetime(2026, 12, 3, 8, 0, tzinfo=UTC)


def test_les_deux_temps_sont_utilisables_separement(session):
    offre = _offre_par_url(session, URL_GREENHOUSE, source="alerte-email")
    registre, client = _greenhouse()

    trouvee = recuperer_par_lien(URL_GREENHOUSE, registre, entreprise=offre.entreprise)
    assert client.appels == [API_GREENHOUSE]
    assert not session.new and not session.dirty

    appliquer_enrichissement(session, offre, URL_GREENHOUSE, trouvee, vue_le=T0)

    assert [a.source for a in offre.apparitions] == ["alerte-email", "greenhouse"]


def test_une_url_sans_ats_supporte_ne_declenche_aucun_appel(session):
    registre, client = _greenhouse()
    linkedin = _offre_par_url(session, "https://www.linkedin.com/jobs/view/123456789")
    workday = enregistrer_offre(
        session,
        entreprise="Grand Groupe",
        titre="Ingénieur",
        url="https://grand.wd3.myworkdayjobs.com/fr-FR/site/job/Paris/Ingenieur_REQ-1",
        vue_le=T0,
    ).offre
    sans_url = enregistrer_offre(session, entreprise="Autre", titre="Poste", vue_le=T0).offre

    resultats = [
        enrichir_par_lien(session, o, registre, vue_le=T0) for o in (linkedin, workday, sans_url)
    ]

    assert resultats == [None, None, None]
    assert client.appels == []


def test_une_offre_retiree_de_l_ats_reste_inchangee(session):
    offre = _offre_par_url(session, URL_GREENHOUSE)
    client = ClientEnregistre({API_GREENHOUSE: Reponse(404)})

    assert enrichir_par_lien(session, offre, {"greenhouse": Greenhouse(client)}, vue_le=T0) is None
    assert offre.apparitions[0].texte is None


def test_une_offre_lever_de_l_instance_ue_est_retrouvee(session):
    offre_ue = _json("lever_eu_offre.json")
    ue = offre_ue["id"]
    offre = _offre_par_url(session, f"https://jobs.eu.lever.co/cadence-exemple/{ue}")
    client = ClientEnregistre(
        {
            f"https://api.lever.co/v0/postings/cadence-exemple/{ue}": Reponse(404),
            f"https://api.eu.lever.co/v0/postings/cadence-exemple/{ue}": Reponse(200, offre_ue),
        }
    )

    enrichie = enrichir_par_lien(session, offre, {"lever": Lever(client)}, vue_le=T0)

    assert enrichie.intitule == "Database Engineer"
    assert offre.apparitions[0].texte == enrichie.texte
