"""« Lire cette page » (#65) : l'adaptateur CDP réel lit les champs de formulaire de l'onglet
actif d'un vrai Chromium headless, sur des pages de formulaire enregistrées, sans rien y
déclencher."""

import asyncio

import pytest
from chromium_support import (
    ESPION,
    ETAT,
    Navigateur,
    evaluer,
    fermer_les_onglets,
    navigateur_headless,
    ouvrir,
)

from assistant_emploi.navigateur.cdp import CdpWebSocket
from assistant_emploi.redaction.questions_page import questions_de_la_page


@pytest.fixture(scope="module")
def chromium():
    with navigateur_headless() as navigateur:
        yield navigateur


@pytest.fixture
def navigateur(chromium: Navigateur) -> Navigateur:
    asyncio.run(fermer_les_onglets(chromium))
    return chromium


def _lire(navigateur: Navigateur, *pages: str):
    async def scenario():
        for page in pages:
            await ouvrir(navigateur, page)
        return await CdpWebSocket("127.0.0.1", navigateur.port_cdp).lire_page()

    return asyncio.run(scenario())


def _resume(page):
    """Les champs à saisir ; les choix ont leurs propres tests."""
    return [
        (c.balise, c.libelle, c.limite, c.obligatoire) for c in page.champs if c.balise != "choix"
    ]


def _choix(page):
    return [
        (c.libelle, c.options, c.multiple, c.obligatoire)
        for c in page.champs
        if c.balise == "choix"
    ]


def test_lit_les_champs_a_saisir_visibles_d_un_formulaire_facon_greenhouse(navigateur):
    page = _lire(navigateur, "greenhouse.html")

    assert page.url == navigateur.url("greenhouse.html")
    assert page.titre == "Candidature : Développeur Python chez Pixelia"
    assert _resume(page) == [
        ("input", "Prénom", None, True),
        ("input", "Nom", None, True),
        ("input", "Profil LinkedIn", None, False),
        ("textarea", "Pourquoi souhaitez-vous rejoindre Pixelia ?", None, True),
        ("input", "Quel est votre employeur actuel ?", None, False),
        ("textarea", "Décrivez un projet dont vous êtes fier.", 1000, True),
    ]
    prenom, _, _, pourquoi, *_ = page.champs
    assert (prenom.nom, prenom.identifiant, prenom.autocomplete) == (
        "first_name",
        "first_name",
        "given-name",
    )
    assert pourquoi.aide == "Quelques lignes suffisent."
    assert {c.document for c in page.champs} == {navigateur.url("greenhouse.html")}


def test_un_libelle_sans_label_est_le_texte_qui_precede_le_champ_facon_lever(navigateur):
    page = _lire(navigateur, "lever.html")

    assert _resume(page) == [
        ("input", "Nom complet✱", None, True),
        ("input", "Entreprise actuelle", None, False),
        ("textarea", "Qu'est-ce qui vous attire dans ce poste ?✱", None, True),
        ("input", "Parlez-nous d'un échec et de ce que vous en avez appris", None, False),
    ]
    attire, echec = page.champs[2:]
    assert attire.aide == "Maximum 500 caractères."
    assert echec.indication == "1 200 caractères maximum"


def test_lit_les_questions_d_ashby_sous_le_libelle_ou_le_pre_remplissage_les_cherche(navigateur):
    page = _lire(navigateur, "ashby-enregistree.html")

    libelles = {c.libelle: c.libelle_explicite for c in page.champs}
    assert libelles["Quel est votre employeur actuel ?"]
    assert libelles["Pourquoi souhaitez-vous rejoindre Pixelia ?"]
    # Un menu et une date, sans id : la question, pas la description qui la suit.
    assert libelles["Où souhaitez-vous travailler ?"]
    assert libelles["Quand pouvez-vous commencer ?"]
    assert ("Comment avez-vous connu Pixelia ?", ["Par un proche", "Sur un salon", "Autre"]) in [
        (libelle, options) for libelle, options, *_ in _choix(page)
    ]


def test_lit_aria_labelledby_l_editeur_riche_et_le_shadow_dom_facon_workday(navigateur):
    page = _lire(navigateur, "workday.html")

    assert _resume(page) == [
        ("input", "Adresse ligne 1", None, False),
        ("input", "Ville", None, False),
        ("textarea", "Comment votre expérience vous prépare-t-elle à ce rôle ?", None, True),
        ("editable", "Que pensez-vous apporter à l'équipe ?", None, False),
        ("textarea", "Qu'attendez-vous de votre prochain poste ?", 2000, True),
    ]


def test_lit_les_listes_et_les_groupes_de_boutons_ou_de_cases_avec_leurs_options(navigateur):
    page = _lire(navigateur, "choix.html")

    assert _resume(page) == []
    assert _choix(page) == [
        ("Comment avez-vous connu ce poste ?", ["LinkedIn", "Un ami"], False, True),
        ("Avez-vous besoin d'un visa ?", ["Oui", "Non"], False, True),
        ("Êtes-vous prêt à déménager ?", ["Oui", "Non"], False, True),
        ("Êtes-vous autorisé à travailler en France ?✱", ["Oui", "Non"], False, False),
        ("Vos langages", ["Python", "SQL"], True, False),
        ("Jours sur site ?", ["2", "3"], False, False),
        ("Temps partiel ?", ["Oui", "Non"], False, False),
        ("Votre niveau d'anglais ?", None, False, True),
        ("Quel rythme de télétravail souhaitez-vous ?", None, False, False),
    ]


def test_un_menu_ferme_de_greenhouse_donne_la_question_sans_ses_options(navigateur):
    page = _lire(navigateur, "greenhouse-enregistree.html")

    questions = asyncio.run(questions_de_la_page(page, _TrieurSimule())).a_choix

    assert [(q.question, q.obligatoire, q.choix.libelles) for q in questions] == [
        ("Avez-vous besoin d'un visa pour travailler en France ?", True, None)
    ]  # le menu « Country » du téléphone est un champ usuel


def test_lit_les_iframes_du_meme_site_et_d_un_autre_site(navigateur):
    page = _lire(navigateur, "page-carriere.html")

    assert page.titre == "Rejoignez Pixelia"
    assert sorted((c.libelle, c.limite, c.document) for c in page.champs) == [
        (
            "En quoi ce poste correspond-il à votre projet professionnel ? *",
            800,
            f"http://localhost:{navigateur.port_pages}/formulaire-integre.html",
        ),
        ("Un commentaire sur notre site carrière ?", None, navigateur.url("bandeau.html")),
    ]


def test_lit_l_onglet_actif_le_plus_recent(navigateur):
    page = _lire(navigateur, "lever.html", "greenhouse.html")

    assert page.url == navigateur.url("greenhouse.html")


@pytest.mark.parametrize(
    "page",
    [
        "greenhouse.html",
        "workday.html",
        "page-carriere.html",
        "choix.html",
        "ashby-enregistree.html",
    ],
)
def test_la_lecture_n_emet_ni_evenement_ni_navigation_ni_requete(navigateur, page):
    async def scenario():
        onglet = await ouvrir(navigateur, page, script_avant=ESPION)
        iframes = [c["id"] for c in navigateur.cibles() if c.get("parentId") == onglet]
        for iframe in iframes:  # une iframe d'un autre site est une cible à part
            await evaluer(navigateur, iframe, ESPION)
        cadres = [onglet, *iframes]
        avant = [await evaluer(navigateur, cadre, ETAT) for cadre in cadres]
        requetes_avant = len(navigateur.requetes)
        lue = await CdpWebSocket("127.0.0.1", navigateur.port_cdp).lire_page()
        await asyncio.sleep(0.3)
        apres = [await evaluer(navigateur, cadre, ETAT) for cadre in cadres]
        return lue, avant, apres, navigateur.requetes[requetes_avant:]

    lue, avant, apres, requetes = asyncio.run(scenario())

    assert lue.champs  # la lecture a bien eu lieu
    assert all('"evenements":[' in etat for etat in avant)  # l'espion est en place
    assert len(avant) == (2 if page == "page-carriere.html" else 1)
    assert apres == avant
    assert requetes == []


def test_un_libelle_devine_est_le_texte_le_plus_proche_et_le_dit(navigateur):
    page = _lire(navigateur, "pieges.html")

    assert [(c.libelle, c.libelle_explicite) for c in page.champs] == [
        ("Développeur Python Nous cherchons un développeur passionné.", False),
        ("Votre plus grande réussite ?", False),
        ("Votre plus grand échec ?", False),
    ]
    greenhouse = _lire(navigateur, "greenhouse.html")
    assert all(c.libelle_explicite for c in greenhouse.champs)


class _TrieurSimule:
    """L'étage `triage` simulé : garde les champs dont le libellé est une vraie question."""

    QUESTIONS = frozenset(
        {
            "Qu'est-ce qui vous attire dans ce poste ?✱",
            "Parlez-nous d'un échec et de ce que vous en avez appris",
            "Votre plus grand échec ?",
            "En quoi ce poste correspond-il à votre projet professionnel ? *",
        }
    )

    async def trier(self, champs):
        return [rang for rang, c in enumerate(champs) if c.libelle in self.QUESTIONS]


@pytest.mark.parametrize(
    ("page", "attendues"),
    [
        (
            "greenhouse.html",
            [
                ("Pourquoi souhaitez-vous rejoindre Pixelia ?", None, True),
                ("Décrivez un projet dont vous êtes fier.", 1000, True),
            ],
        ),
        (
            "lever.html",
            [
                ("Qu'est-ce qui vous attire dans ce poste ?", 500, True),
                ("Parlez-nous d'un échec et de ce que vous en avez appris", 1200, False),
            ],
        ),
        (
            "workday.html",
            [
                ("Comment votre expérience vous prépare-t-elle à ce rôle ?", None, True),
                ("Que pensez-vous apporter à l'équipe ?", None, False),
                ("Qu'attendez-vous de votre prochain poste ?", 2000, True),
            ],
        ),
        ("pieges.html", [("Votre plus grand échec ?", None, False)]),
        (
            "page-carriere.html",
            [("En quoi ce poste correspond-il à votre projet professionnel ?", 800, True)],
        ),
    ],
)
def test_des_pages_enregistrees_aux_questions_de_formulaire(navigateur, page, attendues):
    lue = _lire(navigateur, page)

    questions = asyncio.run(questions_de_la_page(lue, _TrieurSimule())).questions

    assert [(q.question, q.limite, q.obligatoire) for q in questions] == attendues
