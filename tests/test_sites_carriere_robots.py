"""Règles du robots.txt d'un hôte, lues comme le RFC 9309 : le groupe de notre agent, sinon `*` ;
le motif le plus long l'emporte, `Allow` à égalité ; `*` et `$` ; `Crawl-delay`."""

import pytest

from assistant_emploi.collecte.sites_carriere.robots import ReglesRobots

AGENT = "assistant-emploi"


def test_le_robots_d_un_tenant_workday_laisse_passer_l_api_cxs():
    # Le robots.txt réel d'un tenant Workday : il n'interdit que des chemins HTML.
    regles = ReglesRobots.lire(
        "\nUser-agent: *\nDisallow: /Careers/\nDisallow: /equest/\nDisallow: /refreshFacet/\n",
        AGENT,
    )

    assert regles.autorise("/wday/cxs/helios/Careers/jobs")
    assert not regles.autorise("/Careers/job/Lyon/Data_R1")
    assert regles.crawl_delay is None


def test_le_motif_le_plus_long_l_emporte_et_allow_gagne_a_egalite():
    regles = ReglesRobots.lire(
        "User-agent: *\nDisallow: /api/\nAllow: /api/jobs\nDisallow: /x\nAllow: /x\n", AGENT
    )

    assert regles.autorise("/api/jobs?page=2")
    assert not regles.autorise("/api/autre")
    assert regles.autorise("/x")


@pytest.mark.parametrize(
    ("chemin", "autorise"),
    [
        ("/services/rss/job/?keywords=data", False),
        ("/offres.rss", False),
        ("/offres.rss?page=2", True),  # `$` ancre la fin du chemin
        ("/offres", True),
    ],
)
def test_jokers_et_fin_de_chemin(chemin, autorise):
    regles = ReglesRobots.lire(
        "User-agent: *\nDisallow: /services/*/job\nDisallow: /*.rss$\n", AGENT
    )

    assert regles.autorise(chemin) is autorise


def test_le_groupe_de_notre_agent_remplace_celui_de_tous_et_donne_son_crawl_delay():
    regles = ReglesRobots.lire(
        "User-agent: *\nDisallow: /\n\n"
        "User-agent: GPTBot\nUser-agent: Assistant-Emploi\nDisallow: /prive\nCrawl-delay: 5\n",
        AGENT,
    )

    assert regles.autorise("/api/jobs")
    assert not regles.autorise("/prive/1")
    assert regles.crawl_delay == 5.0


def test_le_crawl_delay_du_groupe_tous_s_applique_et_les_commentaires_sont_ignores():
    regles = ReglesRobots.lire(
        "# politesse\nuser-agent: *   # tous\ncrawl-delay: 5\nDisallow:\n", AGENT
    )

    assert regles.autorise("/api/jobs")
    assert regles.crawl_delay == 5.0


def test_un_disallow_tout_interdit_tout_meme_la_racine():
    regles = ReglesRobots.lire("User-agent: *\nDisallow: /\n", AGENT)

    assert not regles.autorise("/")
    assert not regles.autorise("/handlers/offerRss.ashx?LCID=1036")


def test_une_page_html_servie_comme_robots_txt_ne_donne_aucune_regle():
    # Un site en maintenance sert sa page d'attente à la place du robots.txt.
    regles = ReglesRobots.lire(
        "<!DOCTYPE html><html><body>Fermeture temporaire</body></html>", AGENT
    )

    assert regles.autorise("/handlers/offerRss.ashx")


def test_tout_interdire_et_tout_permettre():
    assert not ReglesRobots.tout_interdire().autorise("/a")
    assert ReglesRobots.tout_permettre().autorise("/a")


def test_les_octets_d_un_chemin_sont_compares_decodes():
    regles = ReglesRobots.lire("User-agent: *\nDisallow: /emploi/caf%C3%A9\n", AGENT)

    assert not regles.autorise("/emploi/café")
    assert not regles.autorise("/emploi/caf%c3%a9")
