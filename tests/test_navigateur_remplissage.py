"""« Pré-remplir » (#95) : l'adaptateur CDP réel remplit le formulaire d'une page Greenhouse
enregistrée, servie localement à un vrai Chromium headless, sans jamais le soumettre ni quitter
la page."""

import asyncio
import json

import pytest
from chromium_support import (
    Navigateur,
    evaluer,
    fermer_les_onglets,
    navigateur_headless,
    ouvrir,
    taper,
)

from assistant_emploi.navigateur.cdp import CdpWebSocket
from assistant_emploi.navigateur.port import AucunePageOuverte
from assistant_emploi.navigateur.pre_remplissage import (
    AtsInconnu,
    Greenhouse,
    ReponseAPlacer,
    ValeursDuDossier,
)

PAGE = "greenhouse-enregistree.html"


class GreenhouseRapide(Greenhouse):
    """L'analyse simulée du CV de la page enregistrée prend 200 ms."""

    attente_apres_fichiers = 0.6


@pytest.fixture(scope="module")
def chromium():
    with navigateur_headless() as navigateur:
        yield navigateur


@pytest.fixture
def navigateur(chromium: Navigateur) -> Navigateur:
    asyncio.run(fermer_les_onglets(chromium))
    return chromium


@pytest.fixture
def valeurs(tmp_path) -> ValeursDuDossier:
    cv = tmp_path / "CV Camille.pdf"
    lettre = tmp_path / "Lettre Camille.pdf"
    for pdf in (cv, lettre):
        pdf.write_bytes(b"%PDF-1.4\n%%EOF\n")
    return ValeursDuDossier(
        prenom="Camille",
        nom="Martin",
        email="camille@persona.example",
        telephone="+33 1 00 00 00 00",
        linkedin="https://www.linkedin.com/in/camille-persona",
        pretentions=48000,
        reponses=[
            ReponseAPlacer(
                question="Pourquoi souhaitez-vous rejoindre Pixelia ?",
                cle_ats="greenhouse:question_4000102",
                texte="Pour la qualité de vos produits de données.",
                validee=True,
            )
        ],
        cv=str(cv),
        lettre=str(lettre),
    )


def _cdp(navigateur: Navigateur, reconnaitre=lambda url: GreenhouseRapide()) -> CdpWebSocket:
    return CdpWebSocket("127.0.0.1", navigateur.port_cdp, reconnaitre=reconnaitre)


ESPION = """
window.__evenements = [];
for (const type of [
  "submit", "reset", "click", "dblclick", "mousedown", "pointerdown", "keydown", "keypress",
  "beforeunload", "pagehide", "hashchange", "popstate",
]) {
  window.addEventListener(type, (e) => window.__evenements.push(type), true);
}
"""
ETAT = """JSON.stringify({
  evenements: window.__evenements,
  url: location.href,
  historique: history.length,
  navigations: performance.getEntriesByType("navigation").length,
  valeurs: Object.fromEntries(
    [...document.querySelectorAll("input[id], textarea[id]")]
      .filter((c) => c.type !== "file").map((c) => [c.id, c.value])
  ),
  fichiers: Object.fromEntries(
    [...document.querySelectorAll("input[type=file]")]
      .map((c) => [c.id, [...c.files].map((f) => f.name)])
  ),
  etat_de_l_application: window.__etat,
  contours: Object.fromEntries(
    ["first_name", "question_4000102", "question_4000103"].map(
      (id) => [id, document.getElementById(id).style.outlineColor]
    )
  ),
})"""


def _etat(navigateur: Navigateur, onglet: str) -> dict:
    return json.loads(asyncio.run(evaluer(navigateur, onglet, ETAT)))


def test_remplit_la_page_greenhouse_sans_soumettre_ni_naviguer(navigateur, valeurs):
    onglet = asyncio.run(ouvrir(navigateur, PAGE, script_avant=ESPION))
    requetes_avant = len(navigateur.requetes)

    resultat = asyncio.run(_cdp(navigateur).pre_remplir(None, valeurs))
    asyncio.run(asyncio.sleep(0.5))  # une soumission ou une navigation aurait le temps d'arriver
    etat = _etat(navigateur, onglet)

    assert (resultat.url, resultat.ats) == (navigateur.url(PAGE), "greenhouse")
    assert etat["evenements"] == []
    assert (etat["url"], etat["historique"], etat["navigations"]) == (navigateur.url(PAGE), 2, 1)
    assert len(navigateur.requetes) == requetes_avant
    # Les valeurs du Dossier passent après l'analyse du CV, qui avait écrasé l'identité.
    assert etat["valeurs"] == {
        "first_name": "Camille",
        "last_name": "Martin",
        "email": "camille@persona.example",
        "country": "",
        "phone": "+33 1 00 00 00 00",
        "question_4000101": "https://www.linkedin.com/in/camille-persona",
        "question_4000102": "Pour la qualité de vos produits de données.",
        "question_4000103": "",
        "question_4000104": "",
        "question_4000105": "48000",
    }
    assert etat["fichiers"] == {
        "resume": ["CV Camille.pdf"],
        "cover_letter": ["Lettre Camille.pdf"],
    }
    # La page voit chaque saisie, comme si l'utilisateur l'avait tapée (événement `input`).
    assert etat["etat_de_l_application"]["question_4000102"] == valeurs.reponses[0].texte
    assert [(c.libelle, c.etat) for c in resultat.champs] == [
        ("First Name", "rempli"),
        ("Last Name", "rempli"),
        ("Email", "rempli"),
        ("Country", "obligatoire_non_rempli"),
        ("Phone", "rempli"),
        ("Resume/CV*", "rempli"),
        ("Cover Letter", "rempli"),
        ("LinkedIn Profile", "rempli"),
        ("Pourquoi souhaitez-vous rejoindre Pixelia ?", "a_verifier"),
        ("Avez-vous besoin d'un visa pour travailler en France ?", "obligatoire_non_rempli"),
        ("Quelles sont vos prétentions salariales (brut annuel) ?", "a_verifier"),
    ]
    # L'état est montré dans la page, par un contour coloré.
    contours = etat["contours"]
    assert contours["first_name"] and contours["question_4000102"]
    assert len({contours["first_name"], contours["question_4000102"]}) == 2


def test_un_champ_deja_saisi_par_theo_n_est_pas_ecrase(navigateur, valeurs):
    onglet = asyncio.run(ouvrir(navigateur, PAGE))
    asyncio.run(
        evaluer(
            navigateur,
            onglet,
            "document.getElementById('last_name').value = 'Martin-Durand';"
            "document.getElementById('question_4000104').value = 'Lumen Analytics'",
        )
    )

    resultat = asyncio.run(_cdp(navigateur).pre_remplir(None, valeurs))
    etat = _etat(navigateur, onglet)

    # Même après l'analyse du CV, qui l'écrase, la saisie de l'utilisateur est rétablie.
    assert etat["valeurs"]["last_name"] == "Martin-Durand"
    assert etat["valeurs"]["question_4000104"] == "Lumen Analytics"
    assert etat["valeurs"]["first_name"] == "Camille"
    assert ("Last Name", "deja_saisi") in [(c.libelle, c.etat) for c in resultat.champs]
    assert ("Quel est votre employeur actuel ?", "deja_saisi") in [
        (c.libelle, c.etat) for c in resultat.champs
    ]


class GreenhouseLent(Greenhouse):
    attente_apres_fichiers = 1.5


def test_une_saisie_de_theo_pendant_l_analyse_du_cv_n_est_pas_ecrasee(navigateur, valeurs):
    onglet = asyncio.run(ouvrir(navigateur, PAGE))

    async def scenario():
        remplissage = asyncio.create_task(
            _cdp(navigateur, reconnaitre=lambda url: GreenhouseLent()).pre_remplir(None, valeurs)
        )
        await asyncio.sleep(0.8)  # le CV est joint, l'adaptateur attend son analyse
        await taper(navigateur, onglet, "question_4000101", "https://example.com/mon-profil")
        return await remplissage

    resultat = asyncio.run(scenario())

    assert _etat(navigateur, onglet)["valeurs"]["question_4000101"] == (
        "https://example.com/mon-profil"
    )
    assert ("LinkedIn Profile", "deja_saisi") in [(c.libelle, c.etat) for c in resultat.champs]


def test_un_cv_deja_joint_n_est_pas_remplace(navigateur, valeurs, tmp_path):
    onglet = asyncio.run(ouvrir(navigateur, PAGE))
    autre = tmp_path / "Autre CV.pdf"
    autre.write_bytes(b"%PDF-1.4\n%%EOF\n")
    asyncio.run(_cdp(navigateur).pre_remplir(None, valeurs.model_copy(update={"lettre": None})))
    nouveau = valeurs.model_copy(update={"cv": str(autre)})

    resultat = asyncio.run(_cdp(navigateur).pre_remplir(None, nouveau))

    assert _etat(navigateur, onglet)["fichiers"]["resume"] == ["CV Camille.pdf"]
    assert ("Resume/CV*", "deja_saisi") in [(c.libelle, c.etat) for c in resultat.champs]


def test_une_page_d_un_ats_inconnu_n_est_pas_touchee(navigateur, valeurs):
    onglet = asyncio.run(ouvrir(navigateur, PAGE))

    with pytest.raises(AtsInconnu):
        asyncio.run(_cdp(navigateur, reconnaitre=lambda url: None).pre_remplir(None, valeurs))

    assert _etat(navigateur, onglet)["valeurs"]["first_name"] == ""


def test_sans_page_web_le_pre_remplissage_le_dit(navigateur, valeurs):
    with pytest.raises(AucunePageOuverte):
        asyncio.run(_cdp(navigateur).pre_remplir(None, valeurs))
