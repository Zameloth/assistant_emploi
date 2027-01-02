"""« Pré-remplir » sur Ashby et Lever (#96) : l'adaptateur CDP réel remplit le formulaire d'une page
enregistrée, servie localement à un vrai Chromium headless, sans jamais le soumettre ni quitter la
page. Le socle est testé sur Greenhouse (`test_navigateur_remplissage.py`)."""

import asyncio
import json

import pytest
from chromium_support import (
    Navigateur,
    evaluer,
    fermer_les_onglets,
    navigateur_headless,
    ouvrir,
)

from assistant_emploi.navigateur.cdp import CdpWebSocket
from assistant_emploi.navigateur.pre_remplissage import (
    Ashby,
    Lever,
    PreRemplissage,
    ReponseAPlacer,
    ValeursDuDossier,
)

CARTES = "00000000-0000-4000-8000-0000000002"
CHAMPS_ASHBY = "00000000-0000-4000-8000-0000000001"


class AshbyRapide(Ashby):
    """La page enregistrée affiche le fichier reçu après 100 ms."""

    attente_apres_fichiers = 0.4


class LeverRapide(Lever):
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
    cv, lettre = tmp_path / "CV Camille.pdf", tmp_path / "Lettre Camille.pdf"
    for pdf in (cv, lettre):
        pdf.write_bytes(b"%PDF-1.4\n%%EOF\n")
    return ValeursDuDossier(
        prenom="Camille",
        nom="Martin",
        email="camille@persona.example",
        telephone="+33 1 00 00 00 00",
        linkedin="https://www.linkedin.com/in/camille-persona",
        reponses=[
            ReponseAPlacer(
                question="Pourquoi souhaitez-vous rejoindre Pixelia ?",
                cle_ats=f"lever:{CARTES}02:00000000-0000-4000-8000-000000000299",
                texte="Pour la qualité de vos produits de données.",
                validee=True,
            ),
            # Lue par « Lire cette page » : sans clé d'ATS.
            ReponseAPlacer(
                question="Quel est votre employeur actuel ?",
                texte="Lumen Analytics",
                validee=True,
            ),
        ],
        cv=str(cv),
        lettre=str(lettre),
    )


ESPION = """
window.__evenements = [];
for (const type of [
  "submit", "reset", "click", "dblclick", "mousedown", "pointerdown", "keydown", "keypress",
  "focusin", "beforeunload", "pagehide", "hashchange", "popstate",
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
    [...document.querySelectorAll("input, textarea, select")]
      .filter((c) => !["file", "radio", "checkbox", "hidden"].includes(c.type) && c.value)
      .map((c) => [c.name || c.id || c.placeholder, c.value])
  ),
  coches: document.querySelectorAll("input:checked").length,
  fichiers: [...document.querySelectorAll("input[type=file]")]
    .map((c) => [c.name || c.id, [...c.files].map((f) => f.name)]),
  etat_de_l_application: window.__etat,
  contours: [...document.querySelectorAll("*")]
    .filter((c) => c.style.outlineColor).map((c) => c.className),
})"""


def _etat(navigateur: Navigateur, onglet: str) -> dict:
    return json.loads(asyncio.run(evaluer(navigateur, onglet, ETAT)))


def _remplir(navigateur, adaptateur, valeurs) -> PreRemplissage:
    cdp = CdpWebSocket("127.0.0.1", navigateur.port_cdp, reconnaitre=lambda url: adaptateur())
    resultat = asyncio.run(cdp.pre_remplir(None, valeurs))
    asyncio.run(asyncio.sleep(0.5))  # une soumission ou une navigation aurait le temps d'arriver
    return resultat


def _verifier_sans_soumission(navigateur, page, etat, requetes_avant):
    assert etat["evenements"] == []
    assert (etat["url"], etat["historique"], etat["navigations"]) == (navigateur.url(page), 2, 1)
    assert len(navigateur.requetes) == requetes_avant


def test_remplit_la_page_ashby_sans_soumettre_ni_naviguer(navigateur, valeurs):
    page = "ashby-enregistree.html"
    onglet = asyncio.run(ouvrir(navigateur, page, script_avant=ESPION))
    requetes_avant = len(navigateur.requetes)

    resultat = _remplir(navigateur, AshbyRapide, valeurs)
    etat = _etat(navigateur, onglet)

    _verifier_sans_soumission(navigateur, page, etat, requetes_avant)
    assert resultat.ats == "ashby"
    assert etat["valeurs"] == {
        "_systemfield_name": "Camille Martin",
        "_systemfield_email": "camille@persona.example",
        f"{CHAMPS_ASHBY}02": "+33 1 00 00 00 00",
        f"{CHAMPS_ASHBY}03": "https://www.linkedin.com/in/camille-persona",
        f"{CHAMPS_ASHBY}04": "Lumen Analytics",
        f"{CHAMPS_ASHBY}07": "Pour la qualité de vos produits de données.",
    }
    assert etat["etat_de_l_application"] == etat["valeurs"]
    # « Autofill from resume », sans name ni id, ne reçoit rien.
    assert etat["fichiers"] == [
        ["", []],
        ["_systemfield_resume", ["CV Camille.pdf"]],
        [f"{CHAMPS_ASHBY}01", ["Lettre Camille.pdf"]],
    ]
    assert etat["coches"] == 0
    assert [(c.libelle, c.etat) for c in resultat.champs] == [
        ("Name", "rempli"),
        ("Email", "rempli"),
        ("Resume", "rempli"),
        ("Cover Letter", "rempli"),
        ("Phone Number", "rempli"),
        ("LinkedIn Profile", "rempli"),
        ("Quel est votre employeur actuel ?", "rempli"),
        ("Où souhaitez-vous travailler ?", "obligatoire_non_rempli"),
        ("Quand pouvez-vous commencer ?", "obligatoire_non_rempli"),
        ("Avez-vous besoin d'un visa pour travailler en France ?", "obligatoire_non_rempli"),
        ("Pourquoi souhaitez-vous rejoindre Pixelia ?", "a_verifier"),
        ("Comment avez-vous connu Pixelia ?", "obligatoire_non_rempli"),
        # Deux questions dont la case a le même name.
        ("Règlement du recrutement", "obligatoire_non_rempli"),
        ("Exactitude des réponses", "obligatoire_non_rempli"),
    ]
    # Une question aux options masquées est entourée par son groupe.
    assert "ashby-application-form-input-radio-group" in etat["contours"]
    assert any("input-yesno" in classe for classe in etat["contours"])


AUTOFILL = """
const transfert = new DataTransfer();
transfert.items.add(new File(["cv"], "Mon CV.pdf", { type: "application/pdf" }));
const autofill = document.querySelector(".ashby-application-form-autofill-input-root input");
autofill.files = transfert.files;
autofill.dispatchEvent(new Event("change", { bubbles: true }));
document.querySelector("[data-option=no]").setAttribute("aria-pressed", "true");
"""


def test_ashby_garde_ce_que_l_utilisateur_a_deja_rempli(navigateur, valeurs):
    """Il a utilisé « Autofill from resume » (le CV n'est alors qu'affiché, son `input` est vide)
    et répondu « No »."""
    onglet = asyncio.run(ouvrir(navigateur, "ashby-enregistree.html"))
    asyncio.run(evaluer(navigateur, onglet, AUTOFILL))
    asyncio.run(asyncio.sleep(0.3))

    resultat = _remplir(navigateur, AshbyRapide, valeurs)
    etat = _etat(navigateur, onglet)

    assert etat["valeurs"]["_systemfield_name"] == "Analyse DuCV"
    assert ["_systemfield_resume", []] in etat["fichiers"]
    etats = {c.libelle: c.etat for c in resultat.champs}
    assert etats["Name"] == etats["Resume"] == "deja_saisi"
    assert etats["Avez-vous besoin d'un visa pour travailler en France ?"] == "deja_saisi"
    assert etats["Phone Number"] == "rempli"


def test_remplit_la_page_lever_sans_soumettre_ni_naviguer(navigateur, valeurs):
    page = "lever-enregistree.html"
    onglet = asyncio.run(ouvrir(navigateur, page, script_avant=ESPION))
    requetes_avant = len(navigateur.requetes)

    resultat = _remplir(navigateur, LeverRapide, valeurs)
    etat = _etat(navigateur, onglet)

    _verifier_sans_soumission(navigateur, page, etat, requetes_avant)
    assert resultat.ats == "lever"
    places = {
        "name": "Camille Martin",
        "email": "camille@persona.example",
        "phone": "+33 1 00 00 00 00",
        "urls[LinkedIn]": "https://www.linkedin.com/in/camille-persona",
        f"cards[{CARTES}01][field1]": "Lumen Analytics",
        f"cards[{CARTES}02][field0]": "Pour la qualité de vos produits de données.",
    }
    assert etat["etat_de_l_application"] == places
    # Le reste vient de l'analyse du CV par Lever, passée avant les valeurs du Dossier.
    assert etat["valeurs"] == places | {
        "location": "Paris, France",
        "org": "Employeur du CV",
        "urls[GitHub]": "https://github.com/du-cv",
    }
    assert etat["fichiers"] == [["resume", ["CV Camille.pdf"]]]
    assert etat["coches"] == 0
    assert [(c.libelle, c.etat) for c in resultat.champs] == [
        ("Resume/CV ✱", "rempli"),
        ("Full name✱", "rempli"),
        ("Email✱", "rempli"),
        ("Phone", "rempli"),
        # Écrits par l'analyse du CV, pas par le Dossier.
        ("Current location ✱", "a_verifier"),
        ("Current company", "a_verifier"),
        ("LinkedIn URL", "rempli"),
        ("GitHub URL", "a_verifier"),
        ("Quelles langues parlez-vous ?✱", "obligatoire_non_rempli"),
        ("Quel est votre employeur actuel ?", "rempli"),
        ("Avez-vous besoin d'un visa pour travailler en France ?✱", "obligatoire_non_rempli"),
        ("Pourquoi souhaitez-vous rejoindre Pixelia ?✱", "a_verifier"),
        ("Comment avez-vous connu cette Offre ?✱", "obligatoire_non_rempli"),
    ]


def test_une_analyse_du_cv_en_retard_n_ecrase_pas_les_valeurs_du_dossier(navigateur, valeurs):
    """Lever n'écrase pas un champ dont il a vu le `change`, que chaque saisie émet."""
    onglet = asyncio.run(
        ouvrir(navigateur, "lever-enregistree.html", script_avant="window.__duree_analyse = 1000;")
    )

    _remplir(navigateur, LeverRapide, valeurs)
    asyncio.run(asyncio.sleep(0.6))
    etat = _etat(navigateur, onglet)

    assert etat["valeurs"]["org"] == "Employeur du CV"  # l'analyse a bien eu lieu
    assert etat["valeurs"]["name"] == "Camille Martin"
    assert etat["valeurs"]["phone"] == "+33 1 00 00 00 00"


def test_le_lieu_lever_choisi_par_l_utilisateur_survit_a_l_analyse_du_cv(navigateur, valeurs):
    onglet = asyncio.run(ouvrir(navigateur, "lever-enregistree.html"))
    lyon = '{"name":"Lyon, France"}'
    choisir = (
        "champ('location').value = 'Lyon, France';"
        f"champ('selectedLocation').value = {json.dumps(lyon)};"
    )
    asyncio.run(evaluer(navigateur, onglet, choisir))

    resultat = _remplir(navigateur, LeverRapide, valeurs)

    assert _etat(navigateur, onglet)["valeurs"]["location"] == "Lyon, France"
    cache = asyncio.run(evaluer(navigateur, onglet, "champ('selectedLocation').value"))
    assert cache == lyon
    assert ("Current location ✱", "deja_saisi") in [(c.libelle, c.etat) for c in resultat.champs]


def test_lever_signale_un_cv_absent_du_dossier(navigateur, valeurs):
    asyncio.run(ouvrir(navigateur, "lever-enregistree.html"))

    resultat = _remplir(navigateur, LeverRapide, valeurs.model_copy(update={"cv": None}))

    etats = {c.libelle: c.etat for c in resultat.champs}
    assert etats["Resume/CV ✱"] == "obligatoire_non_rempli"
    assert etats["Current location ✱"] == "obligatoire_non_rempli"
