"""API de l'onglet « À confirmer » : lister, ouvrir, confirmer, écarter une suggestion."""

import datetime as dt
from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlalchemy.orm import Session

from assistant_emploi.db import get_session
from assistant_emploi.depot.factice import depot_factice
from assistant_emploi.depot.fichiers import Envoi, OffreSuivie
from assistant_emploi.depot.port import NouvelleCandidature, Transition
from assistant_emploi.horloge import PARIS, HorlogeReglable
from assistant_emploi.messagerie.models import MessageReleve
from assistant_emploi.suivi.cache import mettre_a_jour_cache
from assistant_emploi.suivi.models import SuggestionEnBase

RACINE = Path(__file__).resolve().parents[1]
PERSONA = RACINE / "tests" / "fixtures" / "persona"
HORLOGE = HorlogeReglable(datetime(2026, 12, 3, 9, tzinfo=PARIS))


@pytest.fixture
def depot(tmp_path):
    depot = depot_factice(PERSONA, tmp_path / "depot")
    dossier = depot.creer_candidature(
        NouvelleCandidature(
            offre=OffreSuivie(
                intitule="Data Analyst",
                entreprise="Brumeval",
                url="https://example.com/brumeval/1",
                source="LinkedIn",
            ),
            date=dt.date(2026, 11, 1),
        )
    )
    depot.appliquer_transition(dossier, Transition(vers="prete", date=dt.date(2026, 11, 2)))
    depot.appliquer_transition(
        dossier,
        Transition(
            vers="envoyee",
            date=dt.date(2026, 11, 2),
            envoi=Envoi(date=dt.date(2026, 11, 2), source="LinkedIn"),
        ),
    )
    return depot


@pytest.fixture
def dossier() -> str:
    return "Brumeval_2026-11-01"


@pytest.fixture
def client(engine, client_web, depot):
    mettre_a_jour_cache(depot, engine)
    client = client_web(depot=depot, horloge=HORLOGE)

    def session_de_test():
        with Session(engine) as session:
            yield session

    client.app.dependency_overrides[get_session] = session_de_test
    return client


@pytest.fixture
def suggerer(engine, dossier):
    def _suggerer(type_: str = "sans_reponse") -> int:
        with Session(engine) as session, session.begin():
            ligne = SuggestionEnBase(
                dossier=dossier, type=type_, statut="en_attente", creee_le=HORLOGE.maintenant()
            )
            session.add(ligne)
            session.flush()
            return ligne.id

    return _suggerer


def test_l_onglet_liste_les_suggestions_en_attente_avec_leur_candidature(client, suggerer):
    identifiant = suggerer("sans_reponse")

    reponse = client.get("/api/suggestions")

    assert reponse.status_code == 200
    (suggestion,) = reponse.json()
    assert suggestion["id"] == identifiant
    assert suggestion["type"] == "sans_reponse"
    assert (suggestion["entreprise"], suggestion["intitule"]) == ("Brumeval", "Data Analyst")


def test_ouvrir_une_suggestion(client, suggerer):
    identifiant = suggerer("relance")

    reponse = client.get(f"/api/suggestions/{identifiant}")

    assert reponse.status_code == 200
    assert reponse.json()["type"] == "relance"
    assert client.get("/api/suggestions/9999").status_code == 404


def test_confirmer_applique_la_transition_par_le_depot(client, depot, suggerer, dossier):
    identifiant = suggerer("sans_reponse")

    reponse = client.post(f"/api/suggestions/{identifiant}/confirmer", json={})

    assert reponse.status_code == 204
    assert depot.suivi(dossier).etat == "sans_reponse"
    assert client.get("/api/suggestions").json() == []


def test_confirmer_un_entretien_exige_sa_date_et_son_type(client, depot, suggerer, dossier):
    identifiant = suggerer("entretien")

    incomplet = client.post(f"/api/suggestions/{identifiant}/confirmer", json={})
    complet = client.post(
        f"/api/suggestions/{identifiant}/confirmer",
        json={"date_entretien": "2026-12-10T14:30:00+01:00", "type_entretien": "technique"},
    )

    assert incomplet.status_code == 422
    assert complet.status_code == 204
    suivi = depot.suivi(dossier)
    assert suivi.etat == "en_entretien"
    assert [e.type_entretien for e in suivi.evenements if e.type == "entretien"] == ["technique"]


def test_un_type_d_entretien_inconnu_est_refuse(client, suggerer):
    identifiant = suggerer("entretien")

    reponse = client.post(
        f"/api/suggestions/{identifiant}/confirmer",
        json={"date_entretien": "2026-12-10T14:30:00+01:00", "type_entretien": "barbecue"},
    )

    assert reponse.status_code == 422


def test_ecarter_n_ecrit_rien_dans_le_depot(client, depot, suggerer, dossier):
    identifiant = suggerer("sans_reponse")

    reponse = client.post(f"/api/suggestions/{identifiant}/ecarter")

    assert reponse.status_code == 204
    assert depot.suivi(dossier).etat == "envoyee"
    assert client.get("/api/suggestions").json() == []


def test_une_suggestion_deja_traitee_ou_inconnue_est_refusee(client, suggerer):
    identifiant = suggerer("sans_reponse")
    client.post(f"/api/suggestions/{identifiant}/ecarter")

    assert client.post(f"/api/suggestions/{identifiant}/confirmer", json={}).status_code == 409
    assert client.post(f"/api/suggestions/{identifiant}/ecarter").status_code == 409
    assert client.post("/api/suggestions/9999/confirmer", json={}).status_code == 404
    assert client.post("/api/suggestions/9999/ecarter").status_code == 404


def test_une_suggestion_caduque_donne_409_explicite_et_n_est_plus_listee(
    client, depot, suggerer, dossier
):
    identifiant = suggerer("sans_reponse")
    depot.appliquer_transition(dossier, Transition(vers="refusee", date=dt.date(2026, 12, 2)))

    reponse = client.post(f"/api/suggestions/{identifiant}/confirmer", json={})

    assert reponse.status_code == 409
    assert "ne vaut plus" in reponse.json()["detail"]
    assert client.get("/api/suggestions").json() == []
    assert client.get(f"/api/suggestions/{identifiant}").json()["statut"] == "caduque"


def test_les_dates_d_une_suggestion_d_entretien_portent_leur_fuseau(client, engine, dossier):
    with Session(engine) as session, session.begin():
        ligne = SuggestionEnBase(
            dossier=dossier,
            type="entretien",
            statut="en_attente",
            creee_le=HORLOGE.maintenant(),
            date_entretien=datetime(2026, 12, 10, 14, 30, tzinfo=PARIS),
            type_entretien="rh",
        )
        session.add(ligne)
        session.flush()
        identifiant = ligne.id

    suggestion = client.get(f"/api/suggestions/{identifiant}").json()

    # SQLite rend des dates naïves : l'API les redonne à l'heure de Paris, jamais sans fuseau.
    assert suggestion["date_entretien"] == "2026-12-10T14:30:00+01:00"
    assert suggestion["creee_le"] == "2026-12-03T09:00:00+01:00"


def _message(
    engine, *, dossier_rattache: str | None, objet: str = "Suite à votre candidature"
) -> int:
    with Session(engine) as session, session.begin():
        message = MessageReleve(
            dossier="INBOX",
            uidvalidity=1,
            uid=1,
            empreinte="e" * 64,
            expediteur="robin@brumeval.example.org",
            destinataires=["candidat@example.com"],
            objet=objet,
            recu_le=datetime(2026, 12, 8, 9, 0, tzinfo=UTC),
            corps="Nous sommes au regret…",
            statut="a_traiter",
            releve_le=HORLOGE.maintenant(),
            traite_le=HORLOGE.maintenant(),
            dossier_rattache=dossier_rattache,
        )
        session.add(message)
        session.flush()
        return message.id


def test_une_suggestion_d_email_montre_l_extrait_du_message(client, engine, dossier):
    message_id = _message(engine, dossier_rattache=dossier)
    with Session(engine) as session, session.begin():
        session.add(
            SuggestionEnBase(
                dossier=dossier,
                type="refus",
                statut="en_attente",
                creee_le=HORLOGE.maintenant(),
                message_id=message_id,
                email_objet="Suite à votre candidature",
                email_expediteur="robin@brumeval.example.org",
                email_recu_le=datetime(2026, 12, 8, 9, 0, tzinfo=UTC),
            )
        )

    (suggestion,) = client.get("/api/suggestions").json()

    assert suggestion["type"] == "refus"
    assert suggestion["message"]["objet"] == "Suite à votre candidature"
    assert suggestion["message"]["expediteur"] == "robin@brumeval.example.org"
    assert datetime.fromisoformat(suggestion["message"]["recu_le"]) == datetime(
        2026, 12, 8, 10, 0, tzinfo=PARIS
    )


def test_les_emails_sans_suite_sont_listes_a_part_avec_leur_candidature(client, engine, dossier):
    _message(engine, dossier_rattache=None, objet="Les offres de la semaine")

    reponse = client.get("/api/messages/sans-suite")

    assert reponse.status_code == 200
    (message,) = reponse.json()
    assert message["objet"] == "Les offres de la semaine"
    assert message["expediteur"] == "robin@brumeval.example.org"
    assert (message["dossier"], message["entreprise"]) == (None, None)
    assert client.get("/api/suggestions").json() == []


def test_un_email_sans_suite_rattache_montre_sa_candidature(client, engine, dossier):
    _message(engine, dossier_rattache=dossier)

    (message,) = client.get("/api/messages/sans-suite").json()

    assert (message["dossier"], message["entreprise"]) == (dossier, "Brumeval")


def test_seuls_les_entretiens_se_confirment_par_la_saisie_d_une_date_et_d_un_type(client, suggerer):
    for type_ in ("entretien", "reouverture", "refus"):
        suggerer(type_)

    types = {s["type"]: s["saisie_entretien"] for s in client.get("/api/suggestions").json()}

    assert types == {"entretien": True, "reouverture": True, "refus": False}
