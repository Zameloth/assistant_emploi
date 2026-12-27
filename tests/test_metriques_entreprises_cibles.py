"""`/metrics` de web : le polling des Entreprises cibles (#141).

Les états viennent du vrai polling, sur le Dépôt emploi factice et des réponses enregistrées.
"""

import shlex
import shutil
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from prometheus_client.parser import text_string_to_metric_families
from sites_carriere_support import ROBOTS_WORKDAY, client_poli, json_enregistre
from sqlalchemy.orm import Session

from assistant_emploi.collecte.ats import ClientEnregistre, Reponse
from assistant_emploi.collecte.models import EtatEntrepriseCible
from assistant_emploi.collecte.polling import poller_entreprises_cibles
from assistant_emploi.collecte.sites_carriere.__main__ import main
from assistant_emploi.collecte.sites_carriere.politesse import BlocagesEnBase
from assistant_emploi.collecte.sites_carriere.workday import WorkdayCxs
from assistant_emploi.depot.factice import depot_factice
from assistant_emploi.exploitation.heartbeats import Heartbeats
from assistant_emploi.horloge import PARIS, HorlogeReglable
from assistant_emploi.worker.planification import TACHES_PLANIFIEES

CASSEES = "assistant_entreprises_cibles_cassees"
JAMAIS_LUES = "assistant_entreprises_cibles_jamais_lues"
BLOQUES = "assistant_sites_carriere_hotes_bloques"
EN_PAUSE = "assistant_sites_carriere_hotes_en_pause"

HELIOS = "helios.wd3.myworkdayjobs.com"
SELENE = "selene.wd3.myworkdayjobs.com"
GREENHOUSE = "https://boards-api.greenhouse.io/v1/boards/exemple-robotique/jobs?content=true"

ROBOTIQUE = """\
- nom: Exemple Robotique
  acces: {type: ats, ats: greenhouse, slug: exemple-robotique}
  ajout: manuel
"""


def _site(nom: str, hote: str) -> str:
    url = f"https://{hote}/wday/cxs/{hote.split('.')[0]}/Carrieres/jobs"
    return (
        f"- nom: {nom}\n"
        f"  acces: {{type: site_carriere, format: workday_cxs, url: '{url}'}}\n"
        "  ajout: manuel\n"
    )


class _Workday:
    """Les hôtes Workday : ceux de `refus` répondent 429 dès le robots.txt, comme Cloudflare
    (#146) ; les autres servent une liste."""

    def __init__(self) -> None:
        self.refus: set[str] = set()
        self.panne = False
        self.appels: list[str] = []

    def envoyer(self, methode: str, url: str, *, corps: object = None) -> Reponse:
        hote = url.split("/")[2]
        self.appels.append(hote)
        if hote in self.refus:
            return Reponse(429, None, {"cf-mitigated": "challenge"}, "")
        if self.panne:
            return Reponse(500, None, {}, "")
        if url.endswith("/robots.txt"):
            return Reponse(200, None, {"Content-Type": "text/plain"}, ROBOTS_WORKDAY)
        if methode == "GET":
            return json_enregistre("workday_detail.json")
        return json_enregistre("workday_liste_p1.json")


@pytest.fixture
def horloge():
    return HorlogeReglable(datetime(2026, 12, 19, 10, 0, tzinfo=PARIS))


@pytest.fixture
def workday():
    return _Workday()


@pytest.fixture
def poller(engine_du_processus, horloge, workday, tmp_path):
    """Un passage du polling sur ces Entreprises cibles (`greenhouse` : la réponse de cet ATS)."""
    numero = iter(range(1000))
    persona = Path(__file__).parent / "fixtures" / "persona"

    def _poller(*entreprises: str, greenhouse: Reponse | None = None) -> None:
        dossier = tmp_path / f"passage_{next(numero)}"
        shutil.copytree(persona, dossier / "persona")
        (dossier / "persona" / "entreprises_cibles.yaml").write_text(
            "".join(entreprises) or "[]\n", encoding="utf-8"
        )
        client = client_poli(workday, BlocagesEnBase(engine_du_processus, horloge.maintenant))
        poller_entreprises_cibles(
            depot_factice(dossier / "persona", dossier / "depot"),
            engine_du_processus,
            ClientEnregistre({GREENHOUSE: greenhouse} if greenhouse else {}),
            horloge,
            sites={"workday_cxs": WorkdayCxs(client)},
        )

    return _poller


@pytest.fixture
def commande(engine_du_processus):
    """Lance `python -m assistant_emploi.collecte.sites_carriere <ligne>` ; rend son code."""
    return lambda ligne: main(shlex.split(ligne), engine=engine_du_processus)


@pytest.fixture
def texte(client_web, engine_du_processus, horloge):
    def _texte() -> str:
        reponse = client_web(horloge=horloge).get("/metrics")
        assert reponse.status_code == 200
        return reponse.text

    return _texte


@pytest.fixture
def lire(texte):
    """Lit `/metrics` comme Prometheus : {métrique: valeur}, pour celles sans label."""

    def _lire() -> dict[str, float]:
        return {
            e.name: e.value
            for famille in text_string_to_metric_families(texte())
            for e in famille.samples
            if not e.labels
        }

    return _lire


def test_un_board_en_404_se_compte_jusqu_a_sa_lecture_ou_son_retrait(poller, lire):
    assert lire()[CASSEES] == 0

    poller(ROBOTIQUE, greenhouse=Reponse(404, None))
    assert lire()[CASSEES] == 1

    poller(ROBOTIQUE, greenhouse=Reponse(200, {"jobs": []}))
    assert lire()[CASSEES] == 0

    poller(ROBOTIQUE, greenhouse=Reponse(404, None))
    poller()
    assert lire()[CASSEES] == 0


def test_trois_hotes_bloques_se_voient_malgre_un_heartbeat_a_jour(
    poller, workday, horloge, lire, texte, engine_du_processus
):
    """Le cas du 2026-12-19 au 2026-12-27 : le polling réussissait, sans rien lire de Workday."""
    tiers = "eos.wd103.myworkdayjobs.com"
    workday.refus = {HELIOS, SELENE, tiers}
    heartbeats = Heartbeats(engine_du_processus, horloge)
    heartbeats.declarer(TACHES_PLANIFIEES)
    entreprises = (_site("Hélios", HELIOS), _site("Séléné", SELENE), _site("Éos", tiers))
    poller(*entreprises)
    assert (lire()[BLOQUES], lire()[JAMAIS_LUES]) == (3, 0)  # suivies depuis moins de 24 h

    horloge.avancer(timedelta(days=8))
    poller(*entreprises)
    heartbeats.enregistrer_reussite("polling_entreprises_cibles")

    metriques = lire()
    assert (metriques[BLOQUES], metriques[JAMAIS_LUES]) == (3, 3)
    echeances = {
        e.labels["tache"]: e.value
        for famille in text_string_to_metric_families(texte())
        for e in famille.samples
        if e.name == "assistant_tache_prochaine_echeance_timestamp_seconds"
    }
    assert echeances["polling_entreprises_cibles"] > horloge.maintenant().timestamp()
    assert "helios" not in texte().lower()  # /metrics est sans authentification


def test_une_entreprise_n_est_jamais_lue_qu_apres_24_h_et_jusqu_a_sa_lecture(
    poller, workday, horloge, lire
):
    workday.panne = True
    poller(_site("Hélios", HELIOS))
    horloge.avancer(timedelta(hours=23, minutes=59))
    assert lire()[JAMAIS_LUES] == 0
    horloge.avancer(timedelta(minutes=1))
    assert lire()[JAMAIS_LUES] == 1

    workday.panne = False
    poller(_site("Hélios", HELIOS))
    assert lire()[JAMAIS_LUES] == 0


def test_une_entreprise_retiree_du_fichier_n_est_plus_attendue(poller, workday, horloge, lire):
    workday.panne = True
    poller(_site("Hélios", HELIOS))
    horloge.avancer(timedelta(days=2))

    poller()

    assert lire()[JAMAIS_LUES] == 0


def test_un_hote_en_pause_et_son_entreprise_n_alertent_plus_mais_les_autres_si(
    poller, workday, horloge, lire, commande
):
    workday.refus = {HELIOS, SELENE}
    entreprises = (_site("Hélios", HELIOS), _site("Séléné", SELENE))
    poller(*entreprises)
    horloge.avancer(timedelta(days=2))
    assert lire()[EN_PAUSE] == 0

    assert commande(f"pause {HELIOS} '#146'") == 0

    metriques = lire()
    assert metriques[EN_PAUSE] == 1
    assert (metriques[BLOQUES], metriques[JAMAIS_LUES]) == (1, 1)  # Séléné

    # La pause ne change rien au blocage : toujours aucun appel.
    workday.appels.clear()
    poller(*entreprises)
    assert workday.appels == []
    assert lire()[EN_PAUSE] == 1


def test_debloque_puis_bloque_de_nouveau_un_hote_qui_etait_en_pause_alerte(
    poller, workday, horloge, lire, commande
):
    workday.refus = {HELIOS}
    poller(_site("Hélios", HELIOS))
    horloge.avancer(timedelta(days=2))
    commande(f"pause {HELIOS} '#146'")
    assert (lire()[BLOQUES], lire()[JAMAIS_LUES]) == (0, 0)

    commande(f"debloquer {HELIOS}")
    poller(_site("Hélios", HELIOS))

    metriques = lire()
    assert (metriques[BLOQUES], metriques[JAMAIS_LUES], metriques[EN_PAUSE]) == (1, 1, 0)


def test_l_hote_bloquant_s_oublie_a_la_lecture_reussie(
    poller, workday, horloge, commande, engine_du_processus
):
    workday.refus = {HELIOS}
    poller(_site("Hélios", HELIOS))
    with Session(engine_du_processus) as session:
        assert session.get(EtatEntrepriseCible, "workday:helios").hote_bloquant == HELIOS

    commande(f"debloquer {HELIOS}")
    workday.refus = set()
    poller(_site("Hélios", HELIOS))

    with Session(engine_du_processus) as session:
        assert session.get(EtatEntrepriseCible, "workday:helios").hote_bloquant is None


def test_la_commande_liste_les_entreprises_cassees_ou_jamais_lues(
    poller, workday, commande, capsys
):
    """Les alertes, sans nom d'entreprise, renvoient vers elle."""
    workday.refus = {HELIOS}
    entreprises = (ROBOTIQUE, _site("Hélios", HELIOS), _site("Séléné", SELENE))
    poller(*entreprises, greenhouse=Reponse(404, None))

    assert commande("") == 0

    lignes = capsys.readouterr().out.splitlines()
    [robotique] = [ligne for ligne in lignes if ligne.startswith("Exemple Robotique\t")]
    [helios] = [ligne for ligne in lignes if ligne.startswith("Hélios\t")]
    assert "cassée" in robotique
    assert "jamais lue" in helios and HELIOS in helios  # l'erreur nomme l'hôte
    assert not any("Séléné" in ligne for ligne in lignes)  # lue
