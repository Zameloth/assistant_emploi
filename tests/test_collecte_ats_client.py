"""Client des ATS : espacement des appels par ATS, reprise par backoff sur 429, requête
conditionnelle par ETag."""

from datetime import UTC, datetime

import httpx
import pytest

from assistant_emploi.collecte.ats import (
    BoardInconnu,
    ClientEnregistre,
    ClientRegule,
    ErreurAts,
    LimiteDeDebit,
    Reponse,
    TransportHttpx,
)


class _Temps:
    """Horloge monotone et sommeil factices : dormir fait avancer le temps, sans attendre."""

    def __init__(self) -> None:
        self.t = 100.0
        self.pauses: list[float] = []

    def maintenant(self) -> float:
        return self.t

    def dormir(self, duree: float) -> None:
        self.pauses.append(duree)
        self.t += duree


class _Transport:
    def __init__(self, *reponses: Reponse) -> None:
        self._reponses = list(reponses)
        self.appels: list[str] = []
        self.etags: list[str | None] = []

    def get(self, url: str, *, etag: str | None = None) -> Reponse:
        self.appels.append(url)
        self.etags.append(etag)
        return self._reponses.pop(0) if self._reponses else Reponse(200, {})


def _client(transport, temps, **options):
    return ClientRegule(transport, dormir=temps.dormir, maintenant=temps.maintenant, **options)


def test_les_appels_a_un_meme_ats_sont_espaces_mais_pas_ceux_de_deux_ats():
    temps = _Temps()
    client = _client(_Transport(), temps, intervalles={"workable": 2.0}, intervalle_defaut=0.5)

    client.get("lever", "https://a/1")  # premier appel : rien à attendre
    client.get("lever", "https://a/2")
    client.get("greenhouse", "https://b/1")  # autre ATS : son propre rythme
    client.get("workable", "https://c/1")
    client.get("workable", "https://c/2")

    assert temps.pauses == [0.5, 2.0]


def test_un_429_est_repris_avec_un_backoff_exponentiel_jusqu_au_succes():
    temps = _Temps()
    transport = _Transport(Reponse(429), Reponse(429), Reponse(200, {"jobs": []}))
    client = _client(transport, temps, intervalle_defaut=0.0, delai_initial=1.0)

    reponse = client.get("workable", "https://c/1")

    assert reponse == Reponse(200, {"jobs": []})
    assert transport.appels == ["https://c/1"] * 3
    assert temps.pauses == [1.0, 2.0]


def test_un_429_avec_retry_after_attend_au_moins_ce_delai():
    temps = _Temps()
    transport = _Transport(Reponse(429, entetes={"Retry-After": "7"}), Reponse(200, {}))
    client = _client(transport, temps, intervalle_defaut=0.0, delai_initial=1.0)

    client.get("lever", "https://a/1")

    assert temps.pauses == [7.0]


def test_un_429_persistant_leve_limite_de_debit_apres_les_tentatives():
    temps = _Temps()
    transport = _Transport(*[Reponse(429)] * 10)
    client = _client(transport, temps, intervalle_defaut=0.0, tentatives=3)

    with pytest.raises(LimiteDeDebit):
        client.get("lever", "https://a/1")

    assert len(transport.appels) == 3
    assert issubclass(LimiteDeDebit, ErreurAts)


def test_les_autres_statuts_sont_rendus_sans_reprise():
    temps = _Temps()
    transport = _Transport(Reponse(500))
    client = _client(transport, temps, intervalle_defaut=0.0)

    assert client.get("lever", "https://a/1").statut == 500
    assert temps.pauses == []


def test_le_transport_httpx_decode_le_json_et_rend_statut_et_entetes():
    def serveur(requete: httpx.Request) -> httpx.Response:
        if requete.url.path == "/ok":
            return httpx.Response(200, json={"jobs": [1]})
        return httpx.Response(429, headers={"Retry-After": "3"}, text="trop vite")

    transport = TransportHttpx(httpx.Client(transport=httpx.MockTransport(serveur)))

    ok = transport.get("https://exemple.test/ok")
    assert (ok.statut, ok.corps) == (200, {"jobs": [1]})
    limite = transport.get("https://exemple.test/lent")
    assert (limite.statut, limite.corps, limite.entetes["retry-after"]) == (429, None, "3")


def test_par_defaut_workable_est_espace_plus_largement_que_les_autres_ats():
    temps = _Temps()
    client = _client(_Transport(), temps)

    for ats in ("lever", "lever", "workable", "workable"):
        client.get(ats, "https://exemple.test/")

    assert temps.pauses[1] > temps.pauses[0] > 0


def test_retry_after_en_date_http_est_lu_et_l_attente_est_plafonnee():
    temps = _Temps()
    # 30 s après l'instant de référence de l'horloge réelle : on passe par `maintenant_http`.
    transport = _Transport(
        Reponse(429, entetes={"Retry-After": "Wed, 02 Dec 2026 10:00:20 GMT"}),
        Reponse(429, entetes={"Retry-After": "86400"}),
        Reponse(200, {}),
    )
    client = _client(
        transport,
        temps,
        intervalle_defaut=0.0,
        delai_initial=1.0,
        maintenant_http=lambda: datetime(2026, 12, 2, 10, 0, 0, tzinfo=UTC),
    )

    client.get("lever", "https://a/1")

    assert temps.pauses == [20.0, 60.0]


def test_les_erreurs_reseau_sont_converties_en_erreur_ats():
    def serveur(requete: httpx.Request) -> httpx.Response:
        raise httpx.ConnectTimeout("trop long", request=requete)

    transport = TransportHttpx(httpx.Client(transport=httpx.MockTransport(serveur)))

    with pytest.raises(ErreurAts):
        transport.get("https://exemple.test/")


def test_un_board_inconnu_n_est_pas_une_erreur_de_l_ats():
    assert not issubclass(BoardInconnu, ErreurAts)


def test_le_transport_httpx_envoie_l_etag_connu_et_rend_le_304_du_board_inchange():
    def serveur(requete: httpx.Request) -> httpx.Response:
        if requete.headers.get("If-None-Match") == 'W/"v1"':
            return httpx.Response(304, headers={"ETag": 'W/"v1"'})
        return httpx.Response(200, headers={"ETag": 'W/"v1"'}, json={"jobs": []})

    transport = TransportHttpx(httpx.Client(transport=httpx.MockTransport(serveur)))

    premiere = transport.get("https://exemple.test/board")
    inchange = transport.get("https://exemple.test/board", etag=premiere.entetes["etag"])

    assert (premiere.statut, inchange.statut, inchange.corps) == (200, 304, None)


def test_le_client_regule_transmet_l_etag_au_transport():
    transport = _Transport()

    _client(transport, _Temps()).get("lever", "https://a/1", etag='W/"v1"')

    assert transport.etags == ['W/"v1"']


def test_le_client_enregistre_repond_304_a_l_etag_de_sa_reponse_seulement():
    client = ClientEnregistre({"https://a/1": Reponse(200, {}, {"ETag": 'W/"v2"'})})

    assert client.get("lever", "https://a/1", etag='W/"v2"').statut == 304
    assert client.get("lever", "https://a/1", etag='W/"v1"').statut == 200
    assert client.get("lever", "https://a/1").statut == 200


def test_des_appels_concurrents_a_un_meme_ats_restent_espaces():
    import threading
    import time

    instants: list[float] = []

    class _Horodate:
        def get(self, url: str, *, etag: str | None = None) -> Reponse:
            instants.append(time.monotonic())
            return Reponse(200, {})

    client = ClientRegule(_Horodate(), intervalle_defaut=0.05)
    fils = [threading.Thread(target=client.get, args=("lever", f"https://a/{i}")) for i in range(4)]
    for fil in fils:
        fil.start()
    for fil in fils:
        fil.join()

    ecarts = [b - a for a, b in zip(sorted(instants), sorted(instants)[1:], strict=False)]
    assert len(instants) == 4
    assert min(ecarts) >= 0.045
