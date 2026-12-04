import asyncio

import httpx
import pytest

from assistant_emploi.collecte.page import PageInaccessible, PagesHttpx, texte_de_page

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


def _recuperer(handler, url: str) -> str:
    async def scenario() -> str:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await PagesHttpx(client).recuperer(url)

    return asyncio.run(scenario())


def test_une_page_est_recuperee_puis_reduite_en_texte():
    def handler(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == "https://careers.atelier-fictif.example/jobs/42"
        return httpx.Response(200, text=HTML, headers={"content-type": "text/html; charset=utf-8"})

    texte = _recuperer(handler, "https://careers.atelier-fictif.example/jobs/42")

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
