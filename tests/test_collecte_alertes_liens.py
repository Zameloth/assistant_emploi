"""La résolution des liens de suivi des emails d'alerte (port `LiensDeSuivi`).

L'adaptateur réel suit les redirections saut par saut sur une chaîne simulée (`MockTransport` : une
table d'URL vers des réponses, jamais de réseau) et s'arrête dès qu'un `Location` désigne une Offre
reconnue par `analyser_url`, sans la demander. Le cache persistant est testé sur la base SQLite
de test, autour de l'adaptateur factice à table.
"""

import logging
from datetime import datetime

import httpx
import pytest

from assistant_emploi.collecte.alertes.liens import (
    LienIndisponible,
    LiensDeSuiviEnCache,
    LiensDeSuiviFactice,
    LiensDeSuiviHttp,
)
from assistant_emploi.collecte.url import analyser_url
from assistant_emploi.horloge import PARIS, HorlogeReglable
from assistant_emploi.journal import configurer_journal

LIEN = "https://emails.hellowork.com/clic/fixture01a/3/fixture01b/fixture01c"
OFFRE = "https://www.hellowork.com/fr-fr/emplois/71234567.html"


def _redirection(vers: str, statut: int = 302) -> httpx.Response:
    return httpx.Response(statut, headers={"Location": vers})


class _Chaine:
    """Le transport simulé : une réponse par URL demandée ; toute autre URL fait échouer le test."""

    def __init__(self, reponses: dict[str, httpx.Response]) -> None:
        self._reponses = reponses
        self.requetes: list[httpx.Request] = []

    def __call__(self, requete: httpx.Request) -> httpx.Response:
        self.requetes.append(requete)
        url = str(requete.url)
        assert url in self._reponses, f"requête inattendue vers {url}"
        return self._reponses[url]

    @property
    def urls(self) -> list[str]:
        return [str(r.url) for r in self.requetes]


def _publique(hote: str) -> list[str]:
    return ["93.184.216.34"]


def _liens(chaine: _Chaine, **options) -> LiensDeSuiviHttp:
    client = httpx.Client(transport=httpx.MockTransport(chaine))
    options.setdefault("resoudre", _publique)
    options.setdefault("dormir", lambda _: None)
    return LiensDeSuiviHttp(client, **options)


def test_la_resolution_s_arrete_sur_l_offre_reconnue_sans_la_demander():
    relais = "https://suivi.hellowork.example/r/42"
    chaine = _Chaine(
        {
            LIEN: _redirection(relais),
            relais: _redirection(f"{OFFRE}?utm_source=alerte&utm_medium=email"),
        }
    )

    assert _liens(chaine).resoudre(LIEN) == OFFRE  # sans paramètre de suivi
    assert chaine.urls == [LIEN, relais]  # jamais la page de l'Offre


def test_la_resolution_s_arrete_au_bout_de_5_sauts_sans_url():
    sauts = [f"https://suivi.hellowork.example/r/{k}" for k in range(1, 8)]
    chaine = _Chaine(
        {LIEN: _redirection(sauts[0])}
        | {saut: _redirection(suivant) for saut, suivant in zip(sauts, sauts[1:], strict=False)}
    )

    assert _liens(chaine).resoudre(LIEN) is None
    assert chaine.urls == [LIEN, *sauts[:4]]  # 5 requêtes, pas une de plus


@pytest.mark.parametrize(
    "fin",
    [
        httpx.Response(400),  # la réponse de HelloWork à un lien invalide
        httpx.Response(404),
        httpx.Response(410),
        # Une page qui n'est pas une Offre, sur un hôte inconnu.
        _redirection("https://portail.example/accueil"),
    ],
)
def test_un_lien_expire_ne_donne_aucune_url(fin):
    chaine = _Chaine(
        {LIEN: fin, "https://portail.example/accueil": httpx.Response(200, text="<html></html>")}
    )

    assert _liens(chaine).resoudre(LIEN) is None


def test_une_redirection_vers_une_page_de_la_source_qui_n_est_pas_une_offre_n_est_pas_demandee():
    # Un lien expiré qui mène à l'accueil de HelloWork : la page n'est jamais chargée.
    chaine = _Chaine({LIEN: _redirection("https://www.hellowork.com/fr-fr/")})

    assert _liens(chaine).resoudre(LIEN) is None
    assert chaine.urls == [LIEN]


def test_un_location_relatif_est_suivi_depuis_l_hote_qui_l_a_donne():
    relais = "https://emails.hellowork.com/r/42"
    chaine = _Chaine({LIEN: _redirection("/r/42"), relais: _redirection(OFFRE)})

    assert _liens(chaine).resoudre(LIEN) == OFFRE
    assert chaine.urls == [LIEN, relais]


LIEN_WTTJ = "https://t.welcometothejungle.com/ls/click?upn=u001.fixture"
OFFRE_WTTJ = "https://www.welcometothejungle.com/fr/companies/acme-fictif/jobs/data-engineer_paris"


def test_un_lien_wttj_donne_l_url_de_l_offre_sans_jamais_demander_la_page_welcometothejungle():
    # La page répond 403 aux clients qui ne sont pas des navigateurs, et ses CGU interdisent
    # l'extraction : seul le `Location` du lien de suivi sert. Le transport simulé fait échouer
    # le test à toute autre requête ; le suivi (utm, identifiants) ne survit pas non plus.
    chaine = _Chaine(
        {LIEN_WTTJ: _redirection(OFFRE_WTTJ + "?o=fixture-id&q=fixture&utm_source=sendgrid")}
    )

    assert _liens(chaine).resoudre(LIEN_WTTJ) == OFFRE_WTTJ
    assert chaine.urls == [LIEN_WTTJ]


def test_la_chaine_reelle_d_un_lien_wttj_se_resout_en_une_requete_https_sans_toucher_wttj():
    # Le lien de l'email est en http ; le serveur de suivi redirigerait vers https (301), puis vers
    # l'Offre, sur l'hôte nu. Le lien est passé en https d'emblée : une seule requête, au suivi.
    http = "http://t.welcometothejungle.com/ls/click?upn=u001.fixture"
    https = "https://t.welcometothejungle.com/ls/click?upn=u001.fixture"
    location = (
        "https://welcometothejungle.com/fr/companies/acme-fictif/jobs/data-engineer_paris"
        "?sp_ref=fixture&sp_src=fixture&utm_source=sendgrid&utm_medium=email"
    )
    chaine = _Chaine({https: _redirection(location), http: _redirection(https, 301)})

    url = _liens(chaine).resoudre(http)

    assert url == OFFRE_WTTJ
    assert chaine.urls == [https]
    assert analyser_url(url).cle_source == "wttj:acme-fictif/data-engineer_paris"
    assert all(
        "welcometothejungle.com" not in r.url.host or r.url.host.startswith("t.")
        for r in chaine.requetes
    )


def test_le_port_80_explicite_d_un_lien_wttj_est_retire_en_passant_en_https():
    https = "https://t.welcometothejungle.com/ls/click?upn=u001.fixture"
    chaine = _Chaine({https: _redirection(OFFRE_WTTJ)})

    assert _liens(chaine).resoudre(
        https.replace("https://", "http://").replace(".com/", ".com:80/")
    )
    assert chaine.urls == [https]


def test_un_lien_wttj_qui_mene_a_une_page_qui_n_est_pas_une_offre_n_est_pas_demande():
    chaine = _Chaine({LIEN_WTTJ: _redirection("https://www.welcometothejungle.com/fr/jobs")})

    assert _liens(chaine).resoudre(LIEN_WTTJ) is None
    assert chaine.urls == [LIEN_WTTJ]


LIEN_THALES = "https://u00000000.ct.sendgrid.net/ls/click?upn=u001.fixture"


def test_un_lien_thales_donne_l_url_de_l_offre_sans_identifiant_de_compte_ni_charger_la_page():
    offre = "https://careers.thalesgroup.com/fr/fr/job/R0900001/Data-Scientist-F-H"
    chaine = _Chaine(
        {LIEN_THALES: _redirection(offre + "?utm_source=x&utm_medium=email&userId=fictif")}
    )

    assert _liens(chaine).resoudre(LIEN_THALES) == offre
    assert chaine.urls == [LIEN_THALES]


def test_un_lien_thales_qui_mene_a_une_page_qui_n_est_pas_une_offre_n_est_pas_demande():
    accueil = "https://careers.thalesgroup.com/fr/fr?userId=fictif"
    chaine = _Chaine({LIEN_THALES: _redirection(accueil)})

    assert _liens(chaine).resoudre(LIEN_THALES) is None
    assert chaine.urls == [LIEN_THALES]


LIEN_TOTALENERGIES = "https://tracking.mailing.totalenergies.com/lnk/fixture01"
RELAIS_TOTALENERGIES = "https://jobs.totalenergies.com/ltrk/jeton-fictif"


def test_un_lien_totalenergies_passe_le_relais_de_l_hote_des_offres_sans_charger_la_page():
    # Le relais `/ltrk/` est sur l'hôte des Offres : seule la forme de l'URL arrête la résolution.
    offre = "https://jobs.totalenergies.com/fr_FR/careers/JobDetail/Data-Scientist-H-F/90001"
    chaine = _Chaine(
        {
            LIEN_TOTALENERGIES: _redirection(RELAIS_TOTALENERGIES),
            RELAIS_TOTALENERGIES: _redirection(offre + "?uid=fictif"),
        }
    )

    assert _liens(chaine).resoudre(LIEN_TOTALENERGIES) == offre
    assert chaine.urls == [LIEN_TOTALENERGIES, RELAIS_TOTALENERGIES]


def test_un_lien_totalenergies_qui_mene_a_une_page_qui_n_est_pas_une_offre_n_est_pas_demande():
    chaine = _Chaine(
        {
            LIEN_TOTALENERGIES: _redirection(RELAIS_TOTALENERGIES),
            RELAIS_TOTALENERGIES: _redirection("/fr_FR/careers/Error?uid=fictif"),
        }
    )

    assert _liens(chaine).resoudre(LIEN_TOTALENERGIES) is None
    assert chaine.urls == [LIEN_TOTALENERGIES, RELAIS_TOTALENERGIES]


def test_un_relais_qui_repond_une_page_au_lieu_de_rediriger_est_une_panne_passagere():
    # Un navigateur annoncé trop ancien reçoit « your browser is out of date », en 200.
    chaine = _Chaine(
        {
            LIEN_TOTALENERGIES: _redirection(RELAIS_TOTALENERGIES),
            RELAIS_TOTALENERGIES: httpx.Response(200, text="browser is out of date"),
        }
    )

    with pytest.raises(LienIndisponible) as erreur:
        _liens(chaine).resoudre(LIEN_TOTALENERGIES)

    assert "sans rediriger" in str(erreur.value)
    assert "jeton-fictif" not in str(erreur.value)


def test_un_relais_qui_repond_404_est_un_lien_expire():
    chaine = _Chaine(
        {
            LIEN_TOTALENERGIES: _redirection(RELAIS_TOTALENERGIES),
            RELAIS_TOTALENERGIES: httpx.Response(404),
        }
    )

    assert _liens(chaine).resoudre(LIEN_TOTALENERGIES) is None


def test_le_jeton_du_relais_totalenergies_n_est_ni_journalise_ni_cite_par_l_erreur(
    journal_du_worker, caplog
):
    caplog.set_level(logging.INFO)
    chaine = _Chaine(
        {
            LIEN_TOTALENERGIES: _redirection(RELAIS_TOTALENERGIES),
            RELAIS_TOTALENERGIES: httpx.Response(503),
        }
    )

    with pytest.raises(LienIndisponible) as erreur:
        _liens(chaine).resoudre(LIEN_TOTALENERGIES)

    assert str(erreur.value) == "jobs.totalenergies.com a répondu 503"
    assert "jeton-fictif" not in caplog.text and "fixture01" not in caplog.text


def _panne_reseau(requete: httpx.Request) -> httpx.Response:
    raise httpx.ConnectError("injoignable")


@pytest.mark.parametrize(
    "reponse", [httpx.Response(503), httpx.Response(429), httpx.Response(403), _panne_reseau]
)
def test_une_panne_passagere_leve_lien_indisponible(reponse):
    chaine = _Chaine({LIEN: reponse}) if isinstance(reponse, httpx.Response) else reponse

    with pytest.raises(LienIndisponible):
        _liens(chaine).resoudre(LIEN)


def test_les_requetes_sont_espacees_et_portent_un_user_agent_generique():
    relais = "https://suivi.hellowork.example/r/42"
    chaine = _Chaine({LIEN: _redirection(relais), relais: _redirection(OFFRE)})
    horloge = iter([100.0, 100.5, 102.0])  # après la 1re requête, avant puis après la 2de
    attentes: list[float] = []

    liens = _liens(chaine, espacement=2.0, maintenant=lambda: next(horloge), dormir=attentes.append)
    liens.resoudre(LIEN)

    assert attentes == [1.5]  # la seconde requête attend que 2 s se soient écoulées
    for requete in chaine.requetes:
        user_agent = requete.headers["User-Agent"]
        assert user_agent.startswith("Mozilla/5.0")
        assert "assistant" not in user_agent.lower() and "@" not in user_agent


def test_une_redirection_vers_une_adresse_non_publique_n_est_pas_suivie_ni_tenue_pour_expiree():
    # Un DNS qui répond un instant une adresse privée ne doit pas condamner le lien pour toujours.
    interne = "http://base.interne/admin"
    chaine = _Chaine({LIEN: _redirection(interne)})

    def resoudre(hote: str) -> list[str]:
        return ["10.0.0.5"] if hote == "base.interne" else ["93.184.216.34"]

    with pytest.raises(LienIndisponible):
        _liens(chaine, resoudre=resoudre).resoudre(LIEN)
    assert chaine.urls == [LIEN]


@pytest.fixture
def horloge():
    return HorlogeReglable(datetime(2026, 12, 8, 9, 0, tzinfo=PARIS))


def test_un_lien_n_est_resolu_qu_une_fois_meme_d_un_passage_a_l_autre(engine, horloge):
    factice = LiensDeSuiviFactice({LIEN: OFFRE})

    premier = LiensDeSuiviEnCache(factice, engine, horloge).resoudre(LIEN)
    second = LiensDeSuiviEnCache(factice, engine, horloge).resoudre(LIEN)  # un autre passage

    assert (premier, second) == (OFFRE, OFFRE)
    assert factice.appels == [LIEN]


def test_un_lien_expire_est_retenu_et_jamais_redemande(engine, horloge):
    factice = LiensDeSuiviFactice({LIEN: None})

    resolutions = [LiensDeSuiviEnCache(factice, engine, horloge).resoudre(LIEN) for _ in range(2)]

    assert resolutions == [None, None]
    assert factice.appels == [LIEN]


def test_une_panne_passagere_n_est_pas_retenue(engine, horloge):
    factice = LiensDeSuiviFactice({LIEN: LienIndisponible("503")})
    liens = LiensDeSuiviEnCache(factice, engine, horloge)

    for _ in range(2):
        with pytest.raises(LienIndisponible):
            liens.resoudre(LIEN)

    assert factice.appels == [LIEN, LIEN]


def test_une_erreur_imprevue_ne_garde_du_lien_que_son_hote():
    # Le lien de suivi porte l'adresse du destinataire : ni le message ni la cause de l'erreur
    # (qui finirait dans `erreur_lecture` ou le journal) ne doivent le contenir.
    lien = "https://emails.hellowork.com/clic/camille.martin-example-com"

    def imprevue(requete: httpx.Request) -> httpx.Response:
        raise RuntimeError(f"URL illisible : {requete.url}")

    with pytest.raises(LienIndisponible) as erreur:
        _liens(imprevue).resoudre(lien)

    assert "camille" not in str(erreur.value)
    assert "emails.hellowork.com" in str(erreur.value)
    assert erreur.value.__cause__ is None and erreur.value.__suppress_context__


@pytest.fixture
def journal_du_worker():
    """Le journal tel que le worker le configure, remis en l'état après le test."""
    niveaux = {nom: logging.getLogger(nom).level for nom in ("httpx", "httpcore")}
    configurer_journal()
    yield
    for nom, niveau in niveaux.items():
        logging.getLogger(nom).setLevel(niveau)


def test_le_journal_du_worker_n_ecrit_jamais_le_lien_suivi(journal_du_worker, caplog):
    caplog.set_level(logging.INFO)
    lien = "https://emails.hellowork.com/clic/u/1/s/Y2FtaWxsZS5tYXJ0aW4"
    relais = "https://suivi.hellowork.example/r/camille"
    chaine = _Chaine({lien: _redirection(relais), relais: _redirection(OFFRE)})

    assert _liens(chaine).resoudre(lien) == OFFRE
    assert "/clic/" not in caplog.text and "camille" not in caplog.text.lower()
