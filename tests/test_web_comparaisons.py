"""API du mode Comparaison de l'onglet Labels (#71) : deux rédactions à l'aveugle, le choix écrit
dans le Dépôt emploi avec les versions démasquées, et le rapport qui applique la règle des 50 %."""

import datetime as dt

import pytest
from sqlalchemy.orm import Session

from assistant_emploi.db import get_session
from assistant_emploi.depot.factice import depot_factice
from assistant_emploi.depot.port import EcrituresBloquees
from assistant_emploi.evaluation.models import Comparaison
from assistant_emploi.horloge import PARIS, HorlogeReglable

MAINTENANT = dt.datetime(2026, 12, 30, 9, tzinfo=PARIS)


@pytest.fixture
def depot(tmp_path, persona):
    return depot_factice(persona, tmp_path / "depot")


@pytest.fixture
def client(engine, client_web, depot):
    client = client_web(depot=depot, horloge=HorlogeReglable(MAINTENANT))

    def session_de_test():
        with Session(engine) as session:
            yield session

    client.app.dependency_overrides[get_session] = session_de_test
    return client


def _version(prompt: str) -> dict:
    rang = "un" if prompt == "v3" else "deux"
    return {
        "prompt": prompt,
        "modele": f"modele-{prompt}",
        "effort": "low",
        "motivation": f"Texte {rang} : 95 \\% de \\textbf{{réussite}}.",
        "accroche": f"Accroche {rang}.",
    }


@pytest.fixture
def preparer(engine):
    def _preparer(*places: str, serie: str = "s1", prevues: int | None = None) -> None:
        """Une Comparaison par place de la nouvelle version (« a » ou « b »)."""
        with Session(engine) as session, session.begin():
            for i, place in enumerate(places):
                session.add(
                    Comparaison(
                        serie=serie,
                        prevues=prevues or len(places),
                        id_golden=f"offre_{i}",
                        entreprise=f"Entreprise {i}",
                        intitule="Ingénieur ML",
                        lieu="Paris",
                        texte="CDI. Python.",
                        ancienne=_version("v3"),
                        nouvelle=_version("v4"),
                        nouvelle_en=place,
                        preparee_le=MAINTENANT,
                    )
                )

    return _preparer


def _etat(client) -> dict:
    return client.get("/api/labels/comparaisons").json()


def _choisir(client, choix: str):
    courante = _etat(client)["courante"]
    return client.post(f"/api/labels/comparaisons/{courante['id']}", json={"choix": choix})


def test_les_deux_redactions_sont_montrees_sans_rien_qui_nomme_leur_version(client, preparer):
    preparer("b")

    reponse = client.get("/api/labels/comparaisons")

    etat = reponse.json()
    assert etat["courante"] == {
        "id": etat["courante"]["id"],
        "entreprise": "Entreprise 0",
        "intitule": "Ingénieur ML",
        "lieu": "Paris",
        "texte": "CDI. Python.",
        "a": {"motivation": "Texte un : 95 % de réussite.", "accroche": "Accroche un."},
        "b": {"motivation": "Texte deux : 95 % de réussite.", "accroche": "Accroche deux."},
    }
    assert (etat["faites"], etat["total"]) == (0, 1)
    for indice in ("v3", "v4", "modele", "ancienne", "nouvelle", "prompt", "effort"):
        assert indice not in reponse.text


def test_la_place_de_la_nouvelle_version_suit_le_tirage(client, preparer):
    preparer("a")

    courante = _etat(client)["courante"]

    assert courante["a"]["accroche"] == "Accroche deux."
    assert courante["b"]["accroche"] == "Accroche un."


@pytest.mark.parametrize(
    ("place", "choix", "gagnante"),
    [
        ("a", "a", "nouvelle"),
        ("a", "b", "ancienne"),
        ("b", "a", "ancienne"),
        ("b", "b", "nouvelle"),
        ("a", "egalite", "egalite"),
    ],
)
def test_le_choix_devoile_les_versions_et_les_ecrit_dans_le_depot(
    client, preparer, depot, place, choix, gagnante
):
    preparer(place)

    reponse = _choisir(client, choix)

    assert reponse.status_code == 200
    autre = "b" if place == "a" else "a"
    assert reponse.json()[place] == {
        "role": "nouvelle", "prompt": "v4", "modele": "modele-v4", "effort": "low",
    }  # fmt: skip
    assert reponse.json()[autre]["role"] == "ancienne"
    [choix_ecrit] = depot.choix_de_comparaison().choix
    assert (choix_ecrit.choix, choix_ecrit.nouvelle_en) == (gagnante, place)
    assert (choix_ecrit.serie, choix_ecrit.offre) == ("s1", "offre_0")
    assert choix_ecrit.donnee_le == dt.date(2026, 12, 30)
    assert (choix_ecrit.ancienne.prompt, choix_ecrit.nouvelle.prompt) == ("v3", "v4")
    assert choix_ecrit.nouvelle.motivation == _version("v4")["motivation"]  # la source LaTeX
    assert _etat(client)["courante"] is None


@pytest.mark.parametrize(
    ("choix", "gagnees", "nulles", "perdues", "remplace"),
    [
        (["a", "egalite", "b", "b"], 1, 1, 2, True),  # 50 % tout juste
        (["a", "b", "b"], 1, 0, 2, False),
        (["egalite", "egalite", "b"], 0, 2, 1, True),
    ],
)
def test_le_rapport_applique_la_regle_des_50_pour_cent(
    client, preparer, choix, gagnees, nulles, perdues, remplace
):
    preparer(*["a"] * len(choix))

    for geste in choix:
        _choisir(client, geste)

    [rapport] = _etat(client)["rapports"]
    assert rapport["serie"] == "s1"
    assert (rapport["gagnees"], rapport["nulles"], rapport["perdues"]) == (gagnees, nulles, perdues)
    assert rapport["remplace"] is remplace
    assert rapport["ancienne"]["prompt"] == "v3" and rapport["nouvelle"]["prompt"] == "v4"


@pytest.mark.parametrize(
    ("choix", "prevues", "remplace"),
    [
        (["a"], 10, None),  # jugée pendant la préparation, ou série interrompue
        (["a", "b"], 10, None),  # 8 rédactions en échec : 1 sur 2 ne vaut pas 50 % de 10
        (["a", "a", "b"], 4, True),  # 2 sur 4 au pire
        (["a", "b", "b", "b"], 5, False),  # 2 sur 5 au mieux
    ],
)
def test_des_comparaisons_manquantes_ne_tranchent_que_si_elles_n_y_changent_rien(
    client, preparer, choix, prevues, remplace
):
    preparer(*["a"] * len(choix), prevues=prevues)

    for geste in choix:
        _choisir(client, geste)

    [rapport] = _etat(client)["rapports"]
    assert rapport["manquantes"] == prevues - len(choix)
    assert rapport["remplace"] is remplace


def test_une_serie_en_cours_n_a_pas_de_rapport_et_les_series_ne_se_melangent_pas(client, preparer):
    preparer("a", serie="s1")
    preparer("a", "b", serie="s2")

    _choisir(client, "b")
    _choisir(client, "a")

    etat = _etat(client)
    assert [(r["serie"], r["remplace"]) for r in etat["rapports"]] == [("s1", False)]
    assert (etat["faites"], etat["total"]) == (1, 2)


def test_un_second_choix_est_refuse_et_ne_change_rien(client, preparer, depot):
    preparer("a")
    identifiant = _etat(client)["courante"]["id"]
    client.post(f"/api/labels/comparaisons/{identifiant}", json={"choix": "a"})

    reponse = client.post(f"/api/labels/comparaisons/{identifiant}", json={"choix": "b"})

    assert reponse.status_code == 409
    assert depot.choix_de_comparaison().choix[0].choix == "nouvelle"
    assert client.post("/api/labels/comparaisons/999", json={"choix": "a"}).status_code == 404


def test_un_depot_bloque_laisse_la_comparaison_a_faire_sans_rien_devoiler(
    client, preparer, depot, monkeypatch
):
    preparer("a")

    def bloque(choix):
        raise EcrituresBloquees("conflit en attente")

    monkeypatch.setattr(depot, "ecrire_choix_de_comparaison", bloque)

    reponse = _choisir(client, "a")

    assert reponse.status_code == 503
    assert "v4" not in reponse.text
    assert _etat(client)["courante"] is not None
