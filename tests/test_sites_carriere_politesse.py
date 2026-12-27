"""Le client poli des endpoints de site carrière : robots.txt lu et gardé en cache, chemins
interdits jamais appelés, `crawl-delay` respecté, User-Agent honnête, et arrêt de l'hôte au
premier 403, 429 ou challenge, sans nouvelle tentative."""

import pytest

from assistant_emploi.collecte.ats import ErreurAts, Reponse
from assistant_emploi.collecte.sites_carriere.politesse import (
    USER_AGENT,
    BlocagesEnMemoire,
    CheminInterdit,
    ClientPoli,
    HoteBloque,
)

ROBOTS_WORKDAY = "User-agent: *\nDisallow: /Careers/\n"
CXS = "https://helios.wd3.myworkdayjobs.com/wday/cxs/helios/Carrieres/jobs"


class _Temps:
    def __init__(self) -> None:
        self.t = 1000.0
        self.pauses: list[float] = []

    def maintenant(self) -> float:
        return self.t

    def dormir(self, duree: float) -> None:
        self.pauses.append(duree)
        self.t += duree


class _Transport:
    """Rejoue une réponse par (méthode, URL) ; une réponse peut être une liste, consommée dans
    l'ordre. Note chaque requête."""

    def __init__(self, reponses: dict[tuple[str, str], Reponse | list[Reponse]]) -> None:
        self._reponses = reponses
        self.requetes: list[tuple[str, str, object]] = []

    def envoyer(self, methode: str, url: str, *, corps: object = None) -> Reponse:
        self.requetes.append((methode, url, corps))
        reponse = self._reponses[(methode, url)]
        if isinstance(reponse, list):
            return reponse.pop(0)
        return reponse

    @property
    def urls(self) -> list[str]:
        return [url for _, url, _ in self.requetes]


def _robots(hote: str, texte: str, statut: int = 200) -> tuple[tuple[str, str], Reponse]:
    return ("GET", f"https://{hote}/robots.txt"), Reponse(
        statut, None, {"Content-Type": "text/plain"}, texte
    )


def _client(transport, temps=None, blocages=None, **options) -> ClientPoli:
    temps = temps or _Temps()
    return ClientPoli(
        transport,
        blocages if blocages is not None else BlocagesEnMemoire(),
        dormir=temps.dormir,
        maintenant=temps.maintenant,
        **options,
    )


def test_le_user_agent_nomme_l_outil_et_son_depot():
    assert USER_AGENT.startswith("assistant-emploi/")
    assert "github.com" in USER_AGENT
    assert USER_AGENT.isascii()  # un en-tête HTTP est en ASCII


def test_le_robots_txt_est_lu_avant_le_premier_appel_puis_garde_en_cache():
    transport = _Transport(
        dict([_robots("helios.wd3.myworkdayjobs.com", ROBOTS_WORKDAY)])
        | {("POST", CXS): Reponse(200, {"total": 0, "jobPostings": []})}
    )
    client = _client(transport)

    client.post_json(CXS, {"limit": 20})
    client.post_json(CXS, {"limit": 20})

    assert transport.urls == [
        "https://helios.wd3.myworkdayjobs.com/robots.txt",
        CXS,
        CXS,
    ]


def test_le_cache_du_robots_txt_expire_au_bout_d_un_jour():
    temps = _Temps()
    transport = _Transport(
        dict([_robots("helios.wd3.myworkdayjobs.com", ROBOTS_WORKDAY)])
        | {("POST", CXS): Reponse(200, {})}
    )
    client = _client(transport, temps)

    client.post_json(CXS, {})
    temps.t += 24 * 3600 + 1
    client.post_json(CXS, {})

    assert transport.urls.count("https://helios.wd3.myworkdayjobs.com/robots.txt") == 2


def test_un_chemin_interdit_par_le_robots_txt_n_est_jamais_appele():
    interdit = "https://helios.wd3.myworkdayjobs.com/Careers/job/Lyon/Data_R1"
    transport = _Transport(dict([_robots("helios.wd3.myworkdayjobs.com", ROBOTS_WORKDAY)]))
    client = _client(transport)

    with pytest.raises(CheminInterdit):
        client.get(interdit)

    assert interdit not in transport.urls


def test_un_robots_txt_injoignable_interdit_tout_sans_bloquer_l_hote():
    blocages = BlocagesEnMemoire()
    transport = _Transport(dict([_robots("helios.wd3.myworkdayjobs.com", "", statut=503)]))
    client = _client(transport, blocages=blocages)

    with pytest.raises(CheminInterdit):
        client.post_json(CXS, {})

    assert transport.urls == ["https://helios.wd3.myworkdayjobs.com/robots.txt"]
    assert blocages.motif("helios.wd3.myworkdayjobs.com") is None


def test_un_robots_txt_absent_permet_tout():
    url = "https://jobstream.example.net/api/job-search?country_code=fr-fr"
    transport = _Transport(
        dict([_robots("jobstream.example.net", "Not found", statut=404)])
        | {("GET", url): Reponse(200, {"data": []})}
    )

    assert _client(transport).get(url).statut == 200


def test_le_crawl_delay_espace_les_requetes_vers_l_hote():
    temps = _Temps()
    url = "https://carrieres.example.com/api/jobs"
    transport = _Transport(
        dict([_robots("carrieres.example.com", "User-agent: *\nCrawl-delay: 5\n")])
        | {("GET", url): Reponse(200, {})}
    )
    client = _client(transport, temps, intervalle_min=2.0)

    client.get(url)
    client.get(url)

    assert sum(temps.pauses) == pytest.approx(10.0)  # robots, puis deux appels à 5 s


def test_sans_crawl_delay_l_intervalle_minimal_s_applique():
    temps = _Temps()
    transport = _Transport(
        dict([_robots("helios.wd3.myworkdayjobs.com", ROBOTS_WORKDAY)])
        | {("POST", CXS): Reponse(200, {})}
    )
    client = _client(transport, temps, intervalle_min=2.0)

    client.post_json(CXS, {})
    client.post_json(CXS, {})

    assert sum(temps.pauses) == pytest.approx(4.0)


@pytest.mark.parametrize(
    ("reponse", "motif"),
    [
        (Reponse(403, None, {"Content-Type": "text/html"}, "<h1>Access Denied</h1>"), "403"),
        (Reponse(429, None, {"Retry-After": "60"}, ""), "429"),
        (
            Reponse(
                403,
                None,
                {"Content-Type": "text/html", "cf-mitigated": "challenge"},
                "<title>Just a moment...</title>",
            ),
            "403",
        ),
        (
            Reponse(
                200,
                None,
                {"Content-Type": "text/html"},
                '<html><script src="/_Incapsula_Resource?SWJIYLWA=1"></script></html>',
            ),
            "challenge",
        ),
        (
            Reponse(
                503,
                None,
                {"Content-Type": "text/html", "cf-mitigated": "challenge"},
                "<title>Just a moment...</title>",
            ),
            "challenge",
        ),
    ],
)
def test_un_403_un_429_ou_un_challenge_bloquent_l_hote_sans_nouvelle_tentative(reponse, motif):
    blocages = BlocagesEnMemoire()
    autre = "https://helios.wd3.myworkdayjobs.com/wday/cxs/helios/Carrieres/job/Lyon/Data_R1"
    transport = _Transport(
        dict([_robots("helios.wd3.myworkdayjobs.com", ROBOTS_WORKDAY)])
        | {("POST", CXS): [reponse], ("GET", autre): Reponse(200, {})}
    )
    client = _client(transport, blocages=blocages)

    with pytest.raises(HoteBloque) as erreur:
        client.post_json(CXS, {})
    with pytest.raises(HoteBloque):
        client.get(autre)  # tout l'hôte est arrêté, pas seulement l'URL

    assert transport.urls.count(CXS) == 1
    assert autre not in transport.urls
    assert motif in blocages.motif("helios.wd3.myworkdayjobs.com")
    assert isinstance(erreur.value, ErreurAts)  # l'enrichissement par lien se replie


def test_un_hote_deja_bloque_n_est_plus_appele_du_tout_pas_meme_son_robots_txt():
    blocages = BlocagesEnMemoire()
    blocages.bloquer("helios.wd3.myworkdayjobs.com", "403 sur /wday/cxs/helios/Carrieres/jobs")
    transport = _Transport({})

    with pytest.raises(HoteBloque):
        _client(transport, blocages=blocages).post_json(CXS, {})

    assert transport.requetes == []


def test_un_403_sur_le_robots_txt_bloque_l_hote():
    blocages = BlocagesEnMemoire()
    transport = _Transport(dict([_robots("helios.wd3.myworkdayjobs.com", "", statut=403)]))

    with pytest.raises(HoteBloque):
        _client(transport, blocages=blocages).post_json(CXS, {})

    assert blocages.motif("helios.wd3.myworkdayjobs.com") is not None


def test_une_reponse_json_qui_cite_un_captcha_n_est_pas_un_challenge():
    transport = _Transport(
        dict([_robots("helios.wd3.myworkdayjobs.com", ROBOTS_WORKDAY)])
        | {("POST", CXS): Reponse(200, {"titre": "Ingénieur captcha"}, {}, '{"titre": "captcha"}')}
    )

    assert _client(transport).post_json(CXS, {}).statut == 200


def test_le_corps_json_est_transmis():
    transport = _Transport(
        dict([_robots("helios.wd3.myworkdayjobs.com", ROBOTS_WORKDAY)])
        | {("POST", CXS): Reponse(200, {})}
    )

    _client(transport).post_json(CXS, {"limit": 20, "offset": 40})

    assert transport.requetes[-1] == ("POST", CXS, {"limit": 20, "offset": 40})


def test_un_blocage_en_base_survit_au_client_et_se_leve_a_la_main(engine):
    from assistant_emploi.collecte.sites_carriere.politesse import BlocagesEnBase

    transport = _Transport(
        dict([_robots("helios.wd3.myworkdayjobs.com", ROBOTS_WORKDAY)])
        | {("POST", CXS): [Reponse(429, None, {}, ""), Reponse(200, {})]}
    )
    with pytest.raises(HoteBloque):
        _client(transport, blocages=BlocagesEnBase(engine)).post_json(CXS, {})

    with pytest.raises(HoteBloque):  # un nouveau processus : toujours bloqué
        _client(transport, blocages=BlocagesEnBase(engine)).post_json(CXS, {})
    assert [b.hote for b in BlocagesEnBase(engine).lister()] == ["helios.wd3.myworkdayjobs.com"]

    assert BlocagesEnBase(engine).debloquer("helios.wd3.myworkdayjobs.com")
    assert _client(transport, blocages=BlocagesEnBase(engine)).post_json(CXS, {}).statut == 200
    assert transport.urls.count(CXS) == 2


def test_la_commande_liste_puis_debloque_un_hote(engine, capsys):
    from assistant_emploi.collecte.sites_carriere.__main__ import main
    from assistant_emploi.collecte.sites_carriere.politesse import BlocagesEnBase

    BlocagesEnBase(engine).bloquer("helios.wd3.myworkdayjobs.com", "429 sur /wday/cxs/x/y/jobs")

    assert main([], engine=engine) == 0
    assert "helios.wd3.myworkdayjobs.com" in capsys.readouterr().out
    assert main(["debloquer", "Helios.WD3.myworkdayjobs.com"], engine=engine) == 0
    assert main(["debloquer", "helios.wd3.myworkdayjobs.com"], engine=engine) == 1
    assert BlocagesEnBase(engine).lister() == []


def test_la_commande_met_en_pause_un_hote_bloque_et_la_liste_le_montre(engine, capsys):
    from assistant_emploi.collecte.sites_carriere.__main__ import main
    from assistant_emploi.collecte.sites_carriere.politesse import BlocagesEnBase

    hote = "helios.wd3.myworkdayjobs.com"
    BlocagesEnBase(engine).bloquer(hote, "429 sur /robots.txt")

    assert main(["pause", "Helios.WD3.myworkdayjobs.com", "#146"], engine=engine) == 0
    capsys.readouterr()
    assert main([], engine=engine) == 0
    ligne = capsys.readouterr().out
    assert "429 sur /robots.txt" in ligne and "en pause depuis le" in ligne and "#146" in ligne
    assert BlocagesEnBase(engine).motif(hote) == "429 sur /robots.txt"  # toujours bloqué


def test_la_commande_refuse_la_pause_d_un_hote_non_bloque_ou_sans_motif(engine):
    from assistant_emploi.collecte.sites_carriere.__main__ import main
    from assistant_emploi.collecte.sites_carriere.politesse import BlocagesEnBase

    hote = "helios.wd3.myworkdayjobs.com"
    assert main(["pause", hote, "#146"], engine=engine) == 1
    assert BlocagesEnBase(engine).lister() == []

    BlocagesEnBase(engine).bloquer(hote, "429 sur /robots.txt")
    for sans_motif in (["pause", hote], ["pause", hote, " "]):
        with pytest.raises(SystemExit):
            main(sans_motif, engine=engine)
    assert BlocagesEnBase(engine).lister()[0].en_pause_le is None


def test_un_robots_txt_redirige_est_suivi():
    # RFC 9309 : au moins cinq redirections suivies pour lire le robots.txt.
    transport = _Transport(
        {
            ("GET", "https://helios.wd3.myworkdayjobs.com/robots.txt"): Reponse(
                301, None, {"Location": "https://www.helios.example/robots.txt"}, ""
            ),
            ("GET", "https://www.helios.example/robots.txt"): Reponse(
                200, None, {"Content-Type": "text/plain"}, ROBOTS_WORKDAY
            ),
            ("POST", CXS): Reponse(200, {}),
        }
    )
    client = _client(transport)

    client.post_json(CXS, {})
    client.post_json(CXS, {})  # lu une fois, gardé en cache

    assert transport.urls == [
        "https://helios.wd3.myworkdayjobs.com/robots.txt",
        "https://www.helios.example/robots.txt",
        CXS,
        CXS,
    ]


@pytest.mark.parametrize(
    ("robots", "reponse"),
    [
        # Une page d'erreur HTML qui charge reCAPTCHA (un formulaire) n'est pas un challenge.
        (True, Reponse(404, None, {"Content-Type": "text/html"}, "<script>grecaptcha</script>")),
        (False, Reponse(500, None, {"Content-Type": "text/html"}, "<script>grecaptcha</script>")),
    ],
)
def test_une_page_d_erreur_qui_cite_un_captcha_ne_bloque_pas_l_hote(robots, reponse):
    blocages = BlocagesEnMemoire()
    cle = ("GET", "https://helios.wd3.myworkdayjobs.com/robots.txt")
    reponses = {cle: reponse} if robots else dict([_robots("helios.wd3.myworkdayjobs.com", "")])
    if not robots:
        reponses[("POST", CXS)] = reponse
    transport = _Transport(reponses | ({("POST", CXS): Reponse(200, {})} if robots else {}))

    _client(transport, blocages=blocages).post_json(CXS, {})

    assert blocages.motif("helios.wd3.myworkdayjobs.com") is None


def test_une_page_captcha_a_la_place_des_donnees_bloque_l_hote():
    blocages = BlocagesEnMemoire()
    transport = _Transport(
        dict([_robots("helios.wd3.myworkdayjobs.com", ROBOTS_WORKDAY)])
        | {("POST", CXS): Reponse(200, None, {"Content-Type": "text/html"}, "Captcha requis")}
    )

    with pytest.raises(HoteBloque):
        _client(transport, blocages=blocages).post_json(CXS, {})
