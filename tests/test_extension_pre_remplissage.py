"""« Pré-remplir » par l'extension (#127) : l'extension construite, chargée dans un vrai Chromium
headless, remplit une page Greenhouse enregistrée, servie à sa vraie adresse, et l'app en tire le
même bilan que par l'adaptateur CDP de `pilote`.

Le test joue la SPA et l'app : il passe les inventaires aux fonctions du plan, et le plan au
panneau. L'extension a accès à tous les sites : seule sa liste blanche la retient."""

import asyncio
import base64
import json
from pathlib import Path

import pytest
from chromium_support import Navigateur, evaluer, navigateur_headless
from extension_support import DOSSIER, Panneau, construire, ouvrir_panneau

from assistant_emploi.navigateur.cdp import CdpWebSocket
from assistant_emploi.navigateur.pre_remplissage import (
    Adaptateur,
    Ashby,
    ChampDuFormulaire,
    Greenhouse,
    Lever,
    PreRemplissage,
    ReponseAPlacer,
    ValeursDuDossier,
    bilan_final,
    fichiers_a_joindre,
    textes_a_saisir,
)

PAGE = "greenhouse-enregistree.html"
GREENHOUSE = f"https://job-boards.greenhouse.io/{PAGE}"
PDF = b"%PDF-1.4\n\xe2\xe3\xcf\xd3\n%%EOF\n"


class GreenhouseRapide(Greenhouse):
    """L'analyse simulée du CV de la page enregistrée prend 200 ms."""

    attente_apres_fichiers = 0.6


class AshbyRapide(Ashby):
    attente_apres_fichiers = 0.6


class LeverRapide(Lever):
    attente_apres_fichiers = 0.6


@pytest.fixture(scope="module")
def construite(tmp_path_factory) -> Path:
    return construire(tmp_path_factory.mktemp("extension"), ["<all_urls>"])


@pytest.fixture(scope="module")
def chromium(construite):
    with navigateur_headless(construite) as navigateur:
        yield navigateur


@pytest.fixture
def panneau(chromium: Navigateur, construite) -> Panneau:
    return ouvrir_panneau(chromium, construite)


@pytest.fixture
def valeurs(tmp_path) -> ValeursDuDossier:
    cv, lettre = tmp_path / "CV Camille.pdf", tmp_path / "Lettre Camille.pdf"
    for pdf in (cv, lettre):
        pdf.write_bytes(PDF)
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


def _champs(bruts: list[dict]) -> list[ChampDuFormulaire]:
    return [ChampDuFormulaire.model_validate(champ) for champ in bruts]


async def _pre_remplir(
    panneau: Panneau,
    valeurs: ValeursDuDossier,
    *,
    adaptateur: Adaptateur | None = None,
    pendant_le_plan=None,
) -> PreRemplissage:
    """`pendant_le_plan` : ce que l'utilisateur fait entre l'inventaire et les fichiers."""
    adaptateur = adaptateur or GreenhouseRapide()

    async def remplir(fichiers=(), consignes=()) -> list[ChampDuFormulaire]:
        plan = {
            "fichiers": [
                {
                    "index": f.index,
                    "nom": Path(f.chemin).name,
                    "contenu": base64.b64encode(Path(f.chemin).read_bytes()).decode(),
                }
                for f in fichiers
            ],
            "attente": adaptateur.attente_apres_fichiers,
            "consignes": [{"index": c.index, "valeur": c.valeur} for c in consignes],
        }
        recu = await panneau.demander(
            {"type": "remplir", "dossier": DOSSIER, "plan": plan}, "remplissage"
        )
        assert recu["erreur"] is None
        return _champs(recu["champs"])

    recu = await panneau.demander({"type": "inventorier", "dossier": DOSSIER}, "inventaire")
    assert recu["erreur"] is None
    inventaire = recu["inventaire"]
    avant = _champs(inventaire["champs"])
    if pendant_le_plan is not None:
        await pendant_le_plan()
    fichiers = fichiers_a_joindre(adaptateur, avant, valeurs)
    champs = await remplir(fichiers=fichiers)
    consignes = textes_a_saisir(adaptateur, avant, champs, valeurs)
    apres = await remplir(consignes=consignes)
    etats = bilan_final(avant, apres, consignes=consignes, fichiers=fichiers)
    marques = [{"index": e.index, "etat": e.etat} for e in etats]
    ordre = {"type": "marquer", "dossier": DOSSIER, "etats": marques}
    await evaluer(panneau.navigateur, panneau.spa, f"parent.postMessage({json.dumps(ordre)}, '*')")
    await asyncio.sleep(0.3)
    return PreRemplissage(url=inventaire["page"], ats=adaptateur.nom, champs=etats)


ESPION = """
window.__evenements = [];
for (const type of [
  "submit", "reset", "click", "dblclick", "mousedown", "pointerdown", "keydown", "keypress",
  "focusin", "beforeunload", "pagehide", "hashchange", "popstate",
]) {
  window.addEventListener(type, (e) => window.__evenements.push(type), true);
}
"""
ETAT = """(async () => JSON.stringify({
  valeurs: Object.fromEntries(
    [...document.querySelectorAll("input[id], textarea[id]")]
      .filter((c) => c.type !== "file").map((c) => [c.id, c.value])
  ),
  fichiers: Object.fromEntries(await Promise.all(
    [...document.querySelectorAll("input[type=file]")].map(
      async (c) => [c.id, await Promise.all([...c.files].map(
        async (f) => [f.name, f.type, [...new Uint8Array(await f.arrayBuffer())]]
      ))]
    )
  )),
  contours: [...document.querySelectorAll("*")]
    .filter((c) => c.style.outlineColor).map((c) => [c.id, c.style.outline]),
}))()"""


def _etat(navigateur: Navigateur, onglet: str) -> dict:
    return json.loads(asyncio.run(evaluer(navigateur, onglet, ETAT)))


SAISIES = (
    "document.getElementById('last_name').value = 'Martin-Durand';"
    "document.getElementById('question_4000104').value = 'Lumen Analytics';"
)


@pytest.mark.parametrize("deja_saisi", ["", SAISIES], ids=["vide", "en-partie-saisi"])
def test_le_bilan_et_la_page_sont_les_memes_que_par_le_pilote(panneau, valeurs, deja_saisi):
    navigateur = panneau.navigateur

    async def par_l_extension():
        onglet = await panneau.ouvrir(GREENHOUSE)
        await evaluer(navigateur, onglet, ESPION + deja_saisi)
        requetes = len(navigateur.requetes)
        bilan = await _pre_remplir(panneau, valeurs)
        await asyncio.sleep(0.3)  # une soumission ou une navigation aurait le temps d'arriver
        evenements = await evaluer(navigateur, onglet, "window.__evenements")
        return onglet, bilan, evenements, navigateur.requetes[requetes:]

    onglet, extension, evenements, requetes = asyncio.run(par_l_extension())
    page_extension = _etat(navigateur, onglet)

    async def par_le_pilote():
        await evaluer(navigateur, onglet, "location.reload()")
        await asyncio.sleep(0.5)
        await evaluer(navigateur, onglet, deja_saisi or "0")
        pilote = CdpWebSocket(
            "127.0.0.1", navigateur.port_cdp, reconnaitre=lambda url: GreenhouseRapide()
        )
        return await pilote.pre_remplir(onglet, valeurs)

    pilote = asyncio.run(par_le_pilote())
    page_pilote = _etat(navigateur, onglet)

    assert extension == pilote
    assert page_extension == page_pilote
    assert {c.etat for c in extension.champs} >= {"rempli", "a_verifier", "obligatoire_non_rempli"}
    assert ("deja_saisi" in {c.etat for c in extension.champs}) == bool(deja_saisi)
    assert page_extension["contours"]
    # Le CV et la lettre sont retenus par le formulaire, octet pour octet.
    assert page_extension["fichiers"] == {
        "resume": [["CV Camille.pdf", "application/pdf", list(PDF)]],
        "cover_letter": [["Lettre Camille.pdf", "application/pdf", list(PDF)]],
    }
    # Ni soumission, ni clic, ni navigation, ni requête de la page.
    assert (evenements, requetes) == ([], [])


CONTENU = """JSON.stringify({
  valeurs: [...document.querySelectorAll("input:not([type=file]), textarea, select")]
    .map((c) => [c.name || c.id, c.value, Boolean(c.checked)]),
  fichiers: [...document.querySelectorAll("input[type=file]")]
    .map((c) => [c.name || c.id, [...c.files].map((f) => f.name)]),
  contours: [...document.querySelectorAll("*")]
    .filter((c) => c.style.outlineColor).map((c) => [c.tagName, c.className, c.style.outline]),
})"""


@pytest.mark.parametrize(
    ("hote", "page", "adaptateur", "cv"),
    [
        ("jobs.ashbyhq.com", "ashby-enregistree.html", AshbyRapide, "_systemfield_resume"),
        ("jobs.lever.co", "lever-enregistree.html", LeverRapide, "resume"),
    ],
    ids=["ashby", "lever"],
)
def test_ashby_et_lever_se_remplissent_comme_par_le_pilote(
    panneau, valeurs, hote, page, adaptateur, cv
):
    navigateur = panneau.navigateur

    async def par_l_extension():
        onglet = await panneau.ouvrir(navigateur.url_https(hote, page))
        await evaluer(navigateur, onglet, ESPION)
        requetes = len(navigateur.requetes)
        bilan = await _pre_remplir(panneau, valeurs, adaptateur=adaptateur())
        await asyncio.sleep(0.3)  # une soumission ou une navigation aurait le temps d'arriver
        evenements = await evaluer(navigateur, onglet, "window.__evenements")
        contenu = json.loads(await evaluer(navigateur, onglet, CONTENU))
        return onglet, bilan, contenu, evenements, navigateur.requetes[requetes:]

    onglet, extension, page_extension, evenements, requetes = asyncio.run(par_l_extension())

    async def par_le_pilote():
        await evaluer(navigateur, onglet, "location.reload()")
        await asyncio.sleep(0.5)
        pilote = CdpWebSocket(
            "127.0.0.1", navigateur.port_cdp, reconnaitre=lambda url: adaptateur()
        )
        bilan = await pilote.pre_remplir(onglet, valeurs)
        return bilan, json.loads(await evaluer(navigateur, onglet, CONTENU))

    pilote, page_pilote = asyncio.run(par_le_pilote())

    assert extension == pilote
    assert page_extension == page_pilote
    assert [cv, ["CV Camille.pdf"]] in page_extension["fichiers"]
    assert {c.etat for c in extension.champs} == {"rempli", "a_verifier", "obligatoire_non_rempli"}
    assert (evenements, requetes) == ([], [])


RETIRE_LE_CHAMP = """
document.getElementById("resume").addEventListener("change", (e) => {
  const nom = e.target.files[0].name;
  const recu = document.createElement("p");
  recu.textContent = %s;
  setTimeout(() => e.target.parentElement.replaceChildren(recu), 100);
});
"""


@pytest.mark.parametrize(
    ("affiche", "etat"),
    [("nom", "rempli"), ("'Échec de l\\'envoi'", "obligatoire_non_rempli")],
    ids=["nom-affiche", "nom-absent"],
)
def test_un_cv_dont_la_page_retire_le_champ_se_juge_au_nom_affiche(panneau, valeurs, affiche, etat):
    """Les vrais Greenhouse et Workday retirent l'`input[type=file]` après la pose (ADR 0006)."""

    async def scenario():
        onglet = await panneau.ouvrir(GREENHOUSE)
        await evaluer(panneau.navigateur, onglet, RETIRE_LE_CHAMP % affiche)
        return onglet, await _pre_remplir(panneau, valeurs)

    onglet, bilan = asyncio.run(scenario())

    assert ("Resume/CV*", etat) in [(c.libelle, c.etat) for c in bilan.champs]
    assert "resume" not in _etat(panneau.navigateur, onglet)["fichiers"]


def test_un_second_pre_remplissage_garde_le_cv_dont_le_champ_est_retire(panneau, valeurs):
    async def scenario():
        onglet = await panneau.ouvrir(GREENHOUSE)
        await evaluer(panneau.navigateur, onglet, RETIRE_LE_CHAMP % "nom")
        await _pre_remplir(panneau, valeurs)
        return await _pre_remplir(panneau, valeurs)

    bilan = asyncio.run(scenario())

    assert ("Resume/CV*", "deja_saisi") in [(c.libelle, c.etat) for c in bilan.champs]


JOINT_SON_CV = """
const transfert = new DataTransfer();
transfert.items.add(new File(["autre"], "Mon CV.pdf", { type: "application/pdf" }));
document.getElementById("resume").files = transfert.files;
"""


def test_un_cv_que_l_utilisateur_joint_pendant_le_plan_n_est_pas_remplace(panneau, valeurs):
    async def scenario():
        onglet = await panneau.ouvrir(GREENHOUSE)

        async def joindre():
            await evaluer(panneau.navigateur, onglet, JOINT_SON_CV)

        return onglet, await _pre_remplir(panneau, valeurs, pendant_le_plan=joindre)

    onglet, bilan = asyncio.run(scenario())

    [cv] = _etat(panneau.navigateur, onglet)["fichiers"]["resume"]
    assert cv[0] == "Mon CV.pdf"
    assert ("Resume/CV*", "deja_saisi") in [(c.libelle, c.etat) for c in bilan.champs]


@pytest.mark.parametrize(
    "hote", ["www.linkedin.com", "fr.indeed.com", "www.hellowork.com", "jobs.smartrecruiters.com"]
)
def test_rien_n_est_ecrit_hors_de_la_liste_blanche(panneau, hote):
    """La même page, à une autre adresse."""
    navigateur = panneau.navigateur
    html = "document.documentElement.outerHTML"
    plan = {"fichiers": [], "attente": 0, "consignes": [{"index": 0, "valeur": "Camille"}]}

    async def scenario():
        onglet = await panneau.ouvrir(navigateur.url_https(hote, PAGE))
        avant = await evaluer(navigateur, onglet, html)
        inventaire = await panneau.demander(
            {"type": "inventorier", "dossier": DOSSIER}, "inventaire"
        )
        remplissage = await panneau.demander(
            {"type": "remplir", "dossier": DOSSIER, "plan": plan}, "remplissage"
        )
        return onglet, inventaire, remplissage, avant, await evaluer(navigateur, onglet, html)

    onglet, inventaire, remplissage, avant, apres = asyncio.run(scenario())

    assert "vue Envoi" in inventaire["erreur"]
    assert (inventaire["inventaire"], remplissage["champs"]) == (None, None)
    assert apres == avant
    assert set(_etat(navigateur, onglet)["valeurs"].values()) == {""}
