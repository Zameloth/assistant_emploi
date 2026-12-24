import asyncio
import datetime as dt

import pytest
from fastapi.testclient import TestClient
from mcp import Client

from assistant_emploi.depot.api import create_app
from assistant_emploi.depot.facade_mcp import CHEMIN_MCP, OUTILS_DE_REDACTION, creer_facade_mcp
from assistant_emploi.depot.factice import depot_factice
from assistant_emploi.depot.fichiers import OffreSuivie
from assistant_emploi.depot.port import NouvelleCandidature


@pytest.fixture
def service(persona, tmp_path):
    return depot_factice(persona, tmp_path)


@pytest.fixture
def facade(service):
    return creer_facade_mcp(service)


def _avec_client(facade, action):
    async def executer():
        async with Client(facade) as client:
            return await action(client)

    return asyncio.run(executer())


def test_la_facade_n_expose_que_des_lectures_et_l_ecriture_des_brouillons(facade):
    async def noms(client):
        return {outil.name for outil in (await client.list_tools()).tools}

    exposes = _avec_client(facade, noms)

    assert exposes == {
        "lire_profil",
        "lister_fiches_projet",
        "lire_fiche_projet",
        "lire_attentes",
        "lire_claude_md",
        "lire_suivi_candidature",
        "ecrire_variante_cv",
        "ecrire_lettre",
        "compiler_brouillons",
    }
    for nom in exposes - OUTILS_DE_REDACTION:
        assert nom.startswith(("lire_", "lister_")), nom


def _appeler(facade, outil, arguments=None):
    async def appel(client):
        return await client.call_tool(outil, arguments or {})

    return _avec_client(facade, appel)


def _texte(resultat) -> str:
    return "".join(bloc.text for bloc in resultat.content)


def test_la_facade_liste_et_donne_le_texte_d_une_fiche_projet(facade, persona):
    liste = _appeler(facade, "lister_fiches_projet").structured_content["result"]
    assert {
        "id": "detection_anomalies_capteurs",
        "titre": "Détection d'anomalies sur des capteurs industriels",
    } in liste

    texte = _texte(_appeler(facade, "lire_fiche_projet", {"id": "detection_anomalies_capteurs"}))

    assert texte == (persona / "projets" / "detection_anomalies_capteurs.md").read_text()


def test_une_fiche_projet_inconnue_est_une_erreur_d_outil(facade):
    resultat = _appeler(facade, "lire_fiche_projet", {"id": "inexistante"})

    assert resultat.is_error
    assert "Fiche projet inconnue : inexistante" in _texte(resultat)


def test_la_facade_donne_le_claude_md_du_depot(facade, persona):
    assert _texte(_appeler(facade, "lire_claude_md")) == (persona / "CLAUDE.md").read_text()


def test_la_facade_donne_les_attentes(facade):
    attentes = _appeler(facade, "lire_attentes").structured_content

    assert attentes["disponibilite"]


def test_les_descriptions_des_outils_ne_nomment_personne(facade):
    """Les descriptions partent chez le fournisseur avec les outils (#120) : ni le nom de
    l'utilisateur ni celui du persona."""

    async def descriptions(client):
        return [outil.description or "" for outil in (await client.list_tools()).tools]

    for description in _avec_client(facade, descriptions):
        for nom in ("Théo", "Camille", "Martin"):
            assert nom not in description


def test_la_facade_donne_le_profil_dans_la_langue_demandee(facade, persona):
    fr = _texte(_appeler(facade, "lire_profil"))
    en = _texte(_appeler(facade, "lire_profil", {"langue": "en"}))

    assert fr == (persona / "cv" / "fr_content.tex").read_text()
    assert en == (persona / "cv" / "eng_content.tex").read_text()


def test_la_facade_donne_le_suivi_d_une_candidature(facade):
    suivi = _appeler(
        facade, "lire_suivi_candidature", {"candidature": "Lumen-Analytics_2026-10-14"}
    ).structured_content

    assert suivi["offre"]["entreprise"] == "Lumen Analytics"
    assert suivi["etat"]


def test_la_facade_est_servie_en_http_sur_le_meme_service_que_l_api_interne(url_depot):
    async def lire():
        async with Client(f"{url_depot}/mcp") as client:
            return await client.call_tool("lire_claude_md", {})

    resultat = asyncio.run(lire())

    assert "Règles de style" in _texte(resultat)


def test_la_facade_accepte_le_host_du_service_sur_le_reseau_du_projet(persona, tmp_path):
    app = create_app(depot_factice(persona, tmp_path))
    corps = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {
            "protocolVersion": "2025-06-18",
            "capabilities": {},
            "clientInfo": {"name": "test", "version": "0"},
        },
    }
    entetes = {"Accept": "application/json, text/event-stream", "Host": "depot:8000"}

    with TestClient(app) as client:
        reponse = client.post(CHEMIN_MCP, json=corps, headers=entetes)

    assert reponse.status_code == 200, reponse.text


def _en_preparation(service, entreprise="Pixelia"):
    return service.creer_candidature(
        NouvelleCandidature(
            offre=OffreSuivie(intitule="Ingénieur ML", entreprise=entreprise, source="LinkedIn"),
            date=dt.date(2026, 12, 4),
        )
    )


def test_l_agent_ecrit_la_variante_cv_et_la_lettre_en_brouillon_par_la_facade(facade, service):
    dossier = _en_preparation(service)

    cv = _appeler(
        facade,
        "ecrire_variante_cv",
        {
            "candidature": dossier,
            "langue": "fr",
            "contenu": "fr_content",
            "jobtitle": "Ingénieure ML",
            "cvaccroche": "J'évalue des modèles.",
        },
    )
    lettre = _appeler(
        facade,
        "ecrire_lettre",
        {"candidature": dossier, "macros": {"entreprise": "Pixelia", "motivation": "Motivation."}},
    )

    assert not cv.is_error and not lettre.is_error
    assert _texte(cv) == "cv/cv_fr_pixelia.tex"
    assert _texte(lettre) == "lettre_motivation/lettre_pixelia.tex"
    brouillons = service.brouillons(dossier)
    assert "\\def\\cvaccroche{J'évalue des modèles.}" in brouillons.cv.tex
    assert "\\def\\motivation{Motivation.}" in brouillons.lettre.tex


def test_une_ecriture_refusee_est_une_erreur_d_outil_que_l_agent_peut_corriger(facade, service):
    dossier = _en_preparation(service)

    inconnue = _appeler(
        facade,
        "ecrire_lettre",
        {"candidature": "Inexistante_2026-12-04", "macros": {"motivation": "M."}},
    )
    desequilibree = _appeler(
        facade, "ecrire_lettre", {"candidature": dossier, "macros": {"motivation": "M. }"}}
    )

    assert inconnue.is_error and "Candidature inconnue" in _texte(inconnue)
    assert desequilibree.is_error and "accolades" in _texte(desequilibree)
    assert service.brouillons(dossier).lettre is None


def test_compiler_les_brouillons_par_la_facade_rend_un_resultat_par_document(facade, service):
    dossier = _en_preparation(service)

    resultats = _appeler(facade, "compiler_brouillons", {"candidature": dossier})

    assert [r["document"] for r in resultats.structured_content["result"]] == ["lettre", "cv"]
    assert not any(r["reussie"] for r in resultats.structured_content["result"])
