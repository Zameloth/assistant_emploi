"""Enrichissement d'une Offre dont l'URL révèle un ATS supporté."""

import json
from datetime import UTC, datetime
from pathlib import Path

from assistant_emploi.collecte.ats import ClientEnregistre, Greenhouse, Lever, Reponse
from assistant_emploi.collecte.ats.enrichissement import enrichir_par_lien
from assistant_emploi.collecte.models import Apparition
from assistant_emploi.collecte.service import enregistrer_offre

FIXTURES = Path(__file__).parent / "fixtures" / "ats"
T0 = datetime(2026, 12, 2, 9, 0, tzinfo=UTC)
URL_GREENHOUSE = "https://job-boards.greenhouse.io/exemple-robotique/jobs/4001001"
API_GREENHOUSE = "https://boards-api.greenhouse.io/v1/boards/exemple-robotique/jobs/4001001"


def _json(nom: str):
    return json.loads((FIXTURES / nom).read_text(encoding="utf-8"))


def _offre_manuelle(session, url, **kwargs):
    resultat = enregistrer_offre(
        session, entreprise="Exemple Robotique", titre="Ingénieur IA", url=url, vue_le=T0, **kwargs
    )
    session.commit()
    return resultat.offre


def test_une_offre_dont_l_url_revele_un_ats_recoit_son_texte_complet(session):
    offre = _offre_manuelle(session, URL_GREENHOUSE)
    client = ClientEnregistre({API_GREENHOUSE: Reponse(200, _json("greenhouse_offre.json"))})

    enrichie = enrichir_par_lien(session, offre, {"greenhouse": Greenhouse(client)}, vue_le=T0)
    session.commit()

    (apparition,) = offre.apparitions
    assert enrichie.intitule == "Ingénieur IA (H/F)"
    assert apparition.texte == enrichie.texte
    assert "Déployer en production" in apparition.texte
    assert offre.ville == "Paris, France"


def test_une_offre_vue_ailleurs_gagne_une_apparition_sur_son_ats(session, compter):
    offre = _offre_manuelle(session, URL_GREENHOUSE, source="alerte-email")
    client = ClientEnregistre({API_GREENHOUSE: Reponse(200, _json("greenhouse_offre.json"))})

    enrichir_par_lien(session, offre, {"greenhouse": Greenhouse(client)}, vue_le=T0)
    session.commit()

    assert [a.source for a in offre.apparitions] == ["alerte-email", "greenhouse"]
    assert offre.apparitions[0].texte is None
    assert "Déployer en production" in offre.apparitions[1].texte
    assert compter(Apparition) == 2


def test_une_url_sans_ats_supporte_ne_declenche_aucun_appel(session):
    client = ClientEnregistre({})
    registre = {"greenhouse": Greenhouse(client)}
    linkedin = _offre_manuelle(session, "https://www.linkedin.com/jobs/view/123456789")
    workday = enregistrer_offre(
        session,
        entreprise="Grand Groupe",
        titre="Ingénieur",
        url="https://grand.wd3.myworkdayjobs.com/fr-FR/site/job/Paris/Ingenieur_REQ-1",
        vue_le=T0,
    ).offre
    sans_url = enregistrer_offre(session, entreprise="Autre", titre="Poste", vue_le=T0).offre

    assert [
        enrichir_par_lien(session, o, registre, vue_le=T0) for o in (linkedin, workday, sans_url)
    ] == [
        None,
        None,
        None,
    ]
    assert client.appels == []


def test_une_offre_retiree_de_l_ats_reste_inchangee(session):
    offre = _offre_manuelle(session, URL_GREENHOUSE)
    client = ClientEnregistre({API_GREENHOUSE: Reponse(404)})

    assert enrichir_par_lien(session, offre, {"greenhouse": Greenhouse(client)}, vue_le=T0) is None
    assert offre.apparitions[0].texte is None


def test_une_offre_lever_de_l_instance_ue_est_retrouvee(session):
    id_offre = "0a1b2c3d-1111-4a5b-8c9d-aaaaaaaaaaa1"
    offre = _offre_manuelle(session, f"https://jobs.eu.lever.co/lumen-exemple/{id_offre}")
    client = ClientEnregistre(
        {
            f"https://api.lever.co/v0/postings/lumen-exemple/{id_offre}": Reponse(404),
            f"https://api.eu.lever.co/v0/postings/lumen-exemple/{id_offre}": Reponse(
                200, _json("lever_offre_ue.json")
            ),
        }
    )

    enrichie = enrichir_par_lien(session, offre, {"lever": Lever(client)}, vue_le=T0)

    assert enrichie.intitule == "Ingénieur MLOps"
    assert "Automatiser les déploiements" in offre.apparitions[0].texte


def test_le_registre_couvre_les_ats_que_l_analyseur_d_url_reconnait():
    from assistant_emploi.collecte.ats import registre_ats
    from assistant_emploi.collecte.url import _ATS

    registre = registre_ats(ClientEnregistre({}))

    # Workday n'est pas un ATS à API publique : il passe par le CXS (autre ticket).
    assert set(registre) == {nom for nom, _ in _ATS} - {"workday"}
    assert all(ats.nom == nom for nom, ats in registre.items())
