import asyncio
import json
from pathlib import Path

import httpx
import pytest

from assistant_emploi.collecte.page import (
    TAILLE_MAX,
    PageInaccessible,
    PagesHttpx,
    lire_extrait_de_page,
    lire_page,
    texte_de_page,
)

HTML = """<!doctype html>
<html><head><title>Data Engineer - Atelier Fictif</title>
<style>.x { color: red }</style><script>var secret = "ne pas lire";</script></head>
<body>
<nav>Accueil | Carrières</nav>
<h1>Data Engineer</h1>
<p>Atelier Fictif recrute à Lyon &amp; alentours.</p>
<ul><li>Python</li><li>SQL</li></ul>
<noscript>Activez JavaScript</noscript>
<footer>Mentions légales</footer>
</body></html>"""


def test_le_texte_d_une_page_garde_le_contenu_et_perd_les_scripts_et_styles():
    texte = texte_de_page(HTML)

    assert "Data Engineer" in texte
    assert "Atelier Fictif recrute à Lyon & alentours." in texte
    assert "secret" not in texte
    assert "color: red" not in texte
    assert "Activez JavaScript" not in texte


def test_les_blocs_sont_separes_par_des_retours_a_la_ligne():
    lignes = texte_de_page(HTML).splitlines()

    assert "Python" in lignes
    assert "SQL" in lignes


def test_un_html_malforme_ne_fait_pas_echouer_l_extraction():
    assert "Bonjour" in texte_de_page("<div><p>Bonjour<b>monde</div></span>")


async def _publique(hote: str) -> list[str]:
    return ["93.184.216.34"]


def _recuperer(handler, url: str, resoudre=_publique):
    async def scenario():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await PagesHttpx(client, resoudre=resoudre).recuperer(url)

    return asyncio.run(scenario())


def test_une_page_est_recuperee_puis_reduite_en_texte():
    def handler(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == "https://careers.atelier-fictif.example/jobs/42"
        return httpx.Response(200, text=HTML, headers={"content-type": "text/html; charset=utf-8"})

    texte = _recuperer(handler, "https://careers.atelier-fictif.example/jobs/42").texte

    assert "Atelier Fictif recrute" in texte


def test_une_erreur_reseau_donne_un_message_explicite():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refusée")

    with pytest.raises(PageInaccessible, match="careers.atelier-fictif.example"):
        _recuperer(handler, "https://careers.atelier-fictif.example/jobs/42")


def test_un_delai_depasse_donne_un_message_explicite():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("trop long")

    with pytest.raises(PageInaccessible, match="délai"):
        _recuperer(handler, "https://careers.atelier-fictif.example/jobs/42")


def test_un_statut_d_erreur_donne_un_message_explicite():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404)

    with pytest.raises(PageInaccessible, match="404"):
        _recuperer(handler, "https://careers.atelier-fictif.example/jobs/42")


@pytest.mark.parametrize("statut", [404, 429, 999, 503])
def test_le_code_http_d_un_refus_est_porte_par_l_erreur(statut):
    with pytest.raises(PageInaccessible) as erreur:
        _recuperer(
            lambda r: httpx.Response(statut), "https://careers.atelier-fictif.example/jobs/42"
        )

    assert erreur.value.statut == statut


def test_une_panne_reseau_n_a_pas_de_code_http():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refusé")

    with pytest.raises(PageInaccessible) as erreur:
        _recuperer(handler, "https://careers.atelier-fictif.example/jobs/42")

    assert erreur.value.statut is None


def test_une_reponse_qui_n_est_pas_du_html_est_refusee():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"%PDF", headers={"content-type": "application/pdf"})

    with pytest.raises(PageInaccessible, match="pas une page web"):
        _recuperer(handler, "https://careers.atelier-fictif.example/offre.pdf")


def test_une_url_qui_n_est_pas_http_est_refusee_sans_appel_reseau():
    def handler(request: httpx.Request) -> httpx.Response:
        raise AssertionError("aucun appel attendu")

    with pytest.raises(PageInaccessible, match="http"):
        _recuperer(handler, "file:///etc/passwd")


def test_un_head_jamais_ferme_ne_masque_pas_la_page():
    assert "Contenu" in texte_de_page("<html><head><title>T</title><body><p>Contenu</p></body>")


OFFRE_LD = """<html><head><script type="application/ld+json">
{"@context": "https://schema.org", "@graph": [{"@type": "Organization", "name": "Autre"},
 {"@type": "JobPosting", "title": "Ingénieur data",
  "hiringOrganization": {"@type": "Organization", "name": "Brasserie Numérique"},
  "jobLocation": [{"@type": "Place", "address": {"addressLocality": "Lyon"}}],
  "employmentType": ["CONTRACTOR"], "jobLocationType": "TELECOMMUTE",
  "description": "&lt;p&gt;Pipelines &amp;amp; qualité&lt;/p&gt;&lt;li&gt;Python"}]}
</script></head><body><p>Menu</p></body></html>"""


def test_le_json_ld_job_posting_donne_les_champs_de_l_offre():
    def handler(request):
        return httpx.Response(200, text=OFFRE_LD, headers={"content-type": "text/html"})

    page = _recuperer(handler, "https://carrieres.exemple.example/offre")

    assert page.offre.entreprise == "Brasserie Numérique"
    assert page.offre.titre == "Ingénieur data"
    assert page.offre.ville == "Lyon"
    assert page.offre.contrat == "freelance"
    assert page.offre.teletravail is None  # TELECOMMUTE couvre aussi le télétravail partiel
    assert "Pipelines & qualité" in page.offre.texte
    assert "Python" in page.offre.texte


@pytest.mark.parametrize(
    ("employment_type", "attendu"),
    [
        ('"PERMANENT"', "cdi"),
        ('"INTERNSHIP"', "stage"),
        ('"Apprenticeship"', "alternance"),
        ('"Fixed-term"', "cdd"),
        ('["FULL_TIME", "PERMANENT"]', "cdi"),  # le temps de travail ne cache pas le contrat
        ('"FULL_TIME"', None),
        ("null", None),
    ],
)
def test_le_contrat_du_json_ld_suit_le_vocabulaire_des_ats(employment_type, attendu):
    html = f"""<script type="application/ld+json">
{{"@type": "JobPosting", "title": "Ingénieur data", "employmentType": {employment_type}}}
</script>"""

    page = _recuperer(
        lambda requete: httpx.Response(200, text=html, headers={"content-type": "text/html"}),
        "https://carrieres.exemple.example/offre",
    )

    assert page.offre.contrat == attendu


def _texte_du_json_ld(**champs) -> str | None:
    return lire_extrait_de_page([json.dumps({"@type": "JobPosting", **champs})], None).texte


def test_le_profil_que_le_json_ld_range_a_part_suit_la_description():
    """Welcome to the Jungle : la description n'a que les missions."""
    texte = _texte_du_json_ld(
        description="<p>Vous entraînez des modèles.</p>",
        qualifications="Votre profil :\nPython\nAnglais courant",
    )

    assert texte == "Vous entraînez des modèles.\nVotre profil :\nPython\nAnglais courant"


def test_un_profil_deja_dans_la_description_n_est_pas_repete():
    texte = _texte_du_json_ld(
        description="<p>Vous entraînez des modèles.</p><p>Python</p>", qualifications="Python"
    )

    assert texte == "Vous entraînez des modèles.\nPython"


@pytest.mark.parametrize("qualifications", [None, "", {"@type": "Thing"}])
def test_un_profil_vide_ou_illisible_laisse_la_description_seule(qualifications):
    texte = _texte_du_json_ld(description="<p>Python</p>", qualifications=qualifications)

    assert texte == "Python"


def test_une_page_sans_json_ld_job_posting_n_a_pas_de_champs_structures():
    def handler(request):
        return httpx.Response(200, text=HTML, headers={"content-type": "text/html"})

    assert _recuperer(handler, "https://carrieres.exemple.example/offre").offre is None


def test_un_json_ld_invalide_est_ignore():
    html = '<script type="application/ld+json">{pas du json</script><p>Texte</p>'

    def handler(request):
        return httpx.Response(200, text=html, headers={"content-type": "text/html"})

    page = _recuperer(handler, "https://carrieres.exemple.example/offre")

    assert page.offre is None and "Texte" in page.texte


def test_le_corps_est_coupe_a_la_taille_maximale():
    def handler(request):
        corps = b"<p>" + b"a" * (TAILLE_MAX * 2) + b"</p>"
        return httpx.Response(200, content=corps, headers={"content-type": "text/html"})

    page = _recuperer(handler, "https://carrieres.exemple.example/offre")

    assert len(page.texte) <= TAILLE_MAX


def test_le_type_de_contenu_est_verifie_avant_de_lire_le_corps():
    class Corps(httpx.AsyncByteStream):
        async def __aiter__(self):
            raise AssertionError("le corps ne doit pas être lu")
            yield b""

    def handler(request):
        return httpx.Response(200, stream=Corps(), headers={"content-type": "application/pdf"})

    with pytest.raises(PageInaccessible, match="pas une page web"):
        _recuperer(handler, "https://carrieres.exemple.example/offre.pdf")


def test_l_identifiant_de_compte_thales_d_une_redirection_n_est_ni_demande_ni_cite():
    # Un lien de suivi collé à la main mène à une URL qui porte le `userId` du compte.
    offre = "https://careers.thalesgroup.com/fr/fr/job/R0900001/x"
    demandees: list[str] = []

    def handler(request):
        demandees.append(str(request.url))
        if request.url.host == "suivi.exemple.example":
            return httpx.Response(302, headers={"location": offre + "?userId=fictif"})
        return httpx.Response(200, content=b"%PDF", headers={"content-type": "application/pdf"})

    with pytest.raises(PageInaccessible) as erreur:
        _recuperer(handler, "https://suivi.exemple.example/c")

    assert demandees[-1] == offre
    assert offre in str(erreur.value) and "userId" not in str(erreur.value)


def test_les_redirections_sont_suivies_et_limitees():
    def handler(request):
        if request.url.path == "/fin":
            return httpx.Response(200, text="<p>Arrivé</p>", headers={"content-type": "text/html"})
        return httpx.Response(302, headers={"location": "/fin"})

    assert "Arrivé" in _recuperer(handler, "https://carrieres.exemple.example/debut").texte

    def boucle(request):
        return httpx.Response(302, headers={"location": "/encore"})

    with pytest.raises(PageInaccessible, match="redirections"):
        _recuperer(boucle, "https://carrieres.exemple.example/debut")


@pytest.mark.parametrize(
    "adresse", ["127.0.0.1", "10.1.2.3", "172.18.0.5", "192.168.1.9", "169.254.169.254", "::1"]
)
def test_une_adresse_non_publique_est_refusee_sans_appel(adresse):
    def handler(request):
        raise AssertionError("aucun appel attendu")

    async def resoudre(hote):
        return [adresse]

    with pytest.raises(PageInaccessible, match="réseau privé"):
        _recuperer(handler, "https://carrieres.exemple.example/offre", resoudre)


def test_une_redirection_vers_une_adresse_privee_est_refusee():
    appels = []

    def handler(request):
        appels.append(str(request.url))
        return httpx.Response(302, headers={"location": "http://depot:8000/api/secret"})

    async def resoudre(hote):
        return ["172.18.0.5"] if hote == "depot" else ["93.184.216.34"]

    with pytest.raises(PageInaccessible, match="réseau privé"):
        _recuperer(handler, "https://carrieres.exemple.example/offre", resoudre)
    assert appels == ["https://carrieres.exemple.example/offre"]


def test_un_hote_qui_ne_se_resout_pas_donne_un_message_explicite():
    async def resoudre(hote):
        raise OSError("inconnu")

    with pytest.raises(PageInaccessible, match="introuvable"):
        _recuperer(lambda r: httpx.Response(200), "https://nexiste.example/x", resoudre)


AVEC_CARTES = """<html><head><title>Data Engineer - Atelier Fictif | Portail</title>
<meta name="description" content="Atelier Fictif recrute un Data Engineer à Lyon">
<meta property="og:title" content="Offre Data Engineer">
</head><body>
<div>Accueil</div>
<article><h2>Développeur web</h2><p>29 - BREST</p></article>
<article><h2>Chargé de projet</h2><p>44 - NANTES</p></article>
<h1>Data Engineer (H/F)</h1>
<p>Atelier Fictif recrute à Lyon.</p>
<footer>Mentions légales</footer></body></html>"""


def test_le_texte_commence_au_seul_h1_de_la_page():
    page = lire_page(AVEC_CARTES)

    assert page.texte.splitlines()[0] == "Data Engineer (H/F)"
    assert "Développeur web" not in page.texte
    assert "Atelier Fictif recrute à Lyon." in page.texte


def test_sans_h1_ou_avec_plusieurs_le_texte_est_celui_de_toute_la_page():
    sans = lire_page("<div>Accueil</div><p>Offre</p>")
    plusieurs = lire_page("<div>Accueil</div><h1>A</h1><p>Offre</p><h1>B</h1>")

    assert "Accueil" in sans.texte and sans.indices.h1 is None
    assert "Accueil" in plusieurs.texte and plusieurs.indices.h1 is None


def test_les_indices_de_la_page_sont_le_titre_le_h1_et_les_meta():
    indices = lire_page(AVEC_CARTES).indices

    assert indices.titre_page == "Data Engineer - Atelier Fictif | Portail"
    assert indices.h1 == "Data Engineer (H/F)"
    assert indices.description == "Atelier Fictif recrute un Data Engineer à Lyon"
    assert indices.og_title == "Offre Data Engineer"


def test_un_bloc_demande_par_sa_classe_est_separe_du_bruit_de_la_page():
    html = (Path(__file__).parent / "fixtures" / "linkedin" / "offre_sans_json_ld.html").read_text()
    classe = "show-more-less-html__markup"

    bloc = lire_page(html, classes_blocs=(classe,)).blocs[classe]

    assert "Construire des pipelines d'entraînement en Python et PyTorch" in bloc.splitlines()
    assert "CDI, hybride (2 jours sur site)." in bloc
    for bruit in ("Offres similaires", "Connectez-vous", "Se connecter", "Voir plus", "Accord"):
        assert bruit not in bloc


def test_sans_classe_demandee_une_page_n_a_aucun_bloc():
    html = (Path(__file__).parent / "fixtures" / "linkedin" / "offre_sans_json_ld.html").read_text()

    assert lire_page(html).blocs == {}


def test_l_url_finale_apres_redirection_est_exposee_sur_la_page():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/jobs/42":
            return httpx.Response(302, headers={"location": "/connexion?retour=42"})
        return httpx.Response(200, text=HTML, headers={"content-type": "text/html"})

    page = _recuperer(handler, "https://careers.atelier-fictif.example/jobs/42")

    assert page.url_finale == "https://careers.atelier-fictif.example/connexion?retour=42"
