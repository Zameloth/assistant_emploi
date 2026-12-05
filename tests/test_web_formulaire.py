"""API du formulaire de candidature (#62) : champs usuels, prétentions, lettre en texte et
Questions de formulaire avec leurs Réponses, depuis le téléphone comme depuis le PC. Reprise par
la vue Envoi (#63) et la lecture des Questions dans le DOM (#65).

Le Dépôt emploi est le persona (adaptateur factice), la file de travaux est en mémoire : la
génération des Réponses a ses propres tests (`test_redaction_reponses`).
"""

import datetime as dt
from datetime import datetime
from pathlib import Path

import pytest
from procrastinate import App
from procrastinate.testing import InMemoryConnector
from sqlalchemy.orm import Session

from assistant_emploi.db import get_session
from assistant_emploi.depot.factice import depot_factice
from assistant_emploi.depot.fichiers import OffreSuivie
from assistant_emploi.depot.port import NouvelleCandidature
from assistant_emploi.horloge import PARIS, HorlogeReglable
from assistant_emploi.redaction.dossier import inscrire_je_postule
from assistant_emploi.redaction.models import QuestionEnBase

RACINE = Path(__file__).resolve().parents[1]
PERSONA = RACINE / "tests" / "fixtures" / "persona"
HORLOGE = HorlogeReglable(datetime(2026, 12, 5, 10, tzinfo=PARIS))
MOTIVATION = "J'ai construit un jeu de 60 questions pour évaluer un assistant documentaire."
TEXTE_OFFRE = (
    "Nous cherchons un ingénieur data. Python, SQL. Salaire : 40 000 € - 48 000 € brut annuel."
)


@pytest.fixture
def depot(tmp_path):
    return depot_factice(PERSONA, tmp_path / "depot")


@pytest.fixture
def file_de_travaux() -> InMemoryConnector:
    return InMemoryConnector()


def _travaux(file_de_travaux: InMemoryConnector) -> list[tuple[str, dict]]:
    return [(j["task_name"], j["args"]) for j in file_de_travaux.jobs.values()]


@pytest.fixture
def client(engine, client_web, depot, file_de_travaux):
    client = client_web(depot=depot, horloge=HORLOGE, job_queue=App(connector=file_de_travaux))

    def session_de_test():
        with Session(engine) as session:
            yield session

    client.app.dependency_overrides[get_session] = session_de_test
    return client


@pytest.fixture
def candidature(engine, depot, evaluer):
    """Une Candidature « en préparation » dont la lettre est écrite en brouillon."""

    def _candidature(entreprise: str = "Pixelia", texte: str | None = TEXTE_OFFRE) -> str:
        offre_id = evaluer(entreprise, texte=texte)
        dossier = depot.creer_candidature(
            NouvelleCandidature(
                offre=OffreSuivie(
                    intitule="Ingénieur data", entreprise=entreprise, source="LinkedIn"
                ),
                date=dt.date(2026, 12, 4),
            )
        )
        depot.ecrire_lettre(dossier, macros={"entreprise": entreprise, "motivation": MOTIVATION})
        with Session(engine) as session, session.begin():
            inscrire_je_postule(session, dossier, offre_id=offre_id, moment=HORLOGE.maintenant())
        return dossier

    return _candidature


def _formulaire(client, dossier: str) -> dict:
    reponse = client.get(f"/api/candidatures/{dossier}/formulaire")
    assert reponse.status_code == 200, reponse.text
    return reponse.json()


def test_le_formulaire_donne_les_champs_usuels_les_pretentions_et_la_lettre_en_texte(
    client, candidature
):
    dossier = candidature()

    formulaire = _formulaire(client, dossier)

    assert formulaire["ouvert"] is True
    assert formulaire["champs_usuels"]["email"] == "camille.martin@example.com"
    assert formulaire["champs_usuels"]["disponibilite"] == "Immédiate"
    pretentions = formulaire["pretentions"]
    assert pretentions["proposition"]["montant"] == 43000
    assert pretentions["proposition"]["fourchette"] == {"bas": 40000, "haut": 48000}
    assert (pretentions["plancher"], pretentions["modifiees"], pretentions["retenues"]) == (
        38000,
        None,
        43000,
    )
    lettre = formulaire["lettre_en_texte"]
    assert lettre.startswith("Madame, Monsieur,\n\n")
    assert MOTIVATION in lettre and lettre.endswith("Camille Martin")
    assert formulaire["questions"] == []


def test_une_question_collee_entre_dans_la_liste_et_sa_reponse_est_mise_en_file(
    client, candidature, file_de_travaux
):
    dossier = candidature()

    reponse = client.post(
        f"/api/candidatures/{dossier}/questions",
        json={"question": "  Pourquoi\nnous rejoindre ?  ", "limite": 500},
    )

    assert reponse.status_code == 201, reponse.text
    question = reponse.json()
    assert (question["question"], question["limite"], question["origine"], question["statut"]) == (
        "Pourquoi nous rejoindre ?",
        500,
        "saisie",
        "a_generer",
    )
    assert _travaux(file_de_travaux) == [("redaction.repondre", {"question_id": question["id"]})]
    assert [q["id"] for q in _formulaire(client, dossier)["questions"]] == [question["id"]]


def test_la_liste_des_questions_est_close_a_l_issue(client, candidature, depot):
    dossier = candidature()
    client.post(f"/api/candidatures/{dossier}/abandon")

    reponse = client.post(f"/api/candidatures/{dossier}/questions", json={"question": "Pourquoi ?"})

    assert reponse.status_code == 409
    assert _formulaire(client, dossier)["ouvert"] is False


def test_theo_modifie_les_pretentions_puis_revient_a_la_proposition(client, candidature):
    dossier = candidature()

    modifiees = client.put(f"/api/candidatures/{dossier}/pretentions", json={"montant": 45500})
    assert modifiees.status_code == 204, modifiees.text
    assert _formulaire(client, dossier)["pretentions"]["retenues"] == 45500

    client.put(f"/api/candidatures/{dossier}/pretentions", json={"montant": None})
    pretentions = _formulaire(client, dossier)["pretentions"]
    assert (pretentions["modifiees"], pretentions["retenues"]) == (None, 43000)


def _question_generee(engine, dossier: str, reponse: str, limite: int | None = 200) -> int:
    """Une Question dont la Réponse est générée, telle que le worker l'enregistre."""
    with Session(engine) as session, session.begin():
        ligne = QuestionEnBase(
            dossier=dossier,
            nature="question",
            question="Pourquoi souhaitez-vous rejoindre Pixelia ?",
            limite=limite,
            origine="saisie",
            obligatoire=False,
            ajoutee_le=HORLOGE.maintenant(),
            statut="generee",
            reponse=reponse,
        )
        session.add(ligne)
        session.flush()
        return ligne.id


def test_une_reponse_validee_entre_dans_reponses_md_telle_que_theo_l_a_retouchee(
    client, candidature, engine, depot
):
    dossier = candidature()
    question_id = _question_generee(engine, dossier, "Texte généré.")

    reponse = client.post(
        f"/api/candidatures/{dossier}/questions/{question_id}/validation",
        json={"reponse": "Texte retouché par Théo."},
    )

    assert reponse.status_code == 200, reponse.text
    assert (reponse.json()["statut"], reponse.json()["reponse"]) == (
        "validee",
        "Texte retouché par Théo.",
    )
    [validee] = [r for r in depot.reponses_validees() if r.dossier == dossier]
    assert (validee.question, validee.reponse, validee.date) == (
        "Pourquoi souhaitez-vous rejoindre Pixelia ?",
        "Texte retouché par Théo.",
        dt.date(2026, 12, 5),
    )


def test_une_reponse_au_dela_de_la_limite_n_est_pas_validee(client, candidature, engine, depot):
    dossier = candidature()
    question_id = _question_generee(engine, dossier, "Texte généré.", limite=10)

    reponse = client.post(
        f"/api/candidatures/{dossier}/questions/{question_id}/validation",
        json={"reponse": "Onze caractères et plus."},
    )

    assert reponse.status_code == 409
    assert "limite" in reponse.json()["detail"]
    assert not [r for r in depot.reponses_validees() if r.dossier == dossier]


def test_la_lettre_longue_se_demande_comme_une_reponse(client, candidature, file_de_travaux):
    dossier = candidature()

    reponse = client.post(f"/api/candidatures/{dossier}/lettre-longue", json={"limite": 4000})

    assert reponse.status_code == 201, reponse.text
    lettre = reponse.json()
    assert (lettre["nature"], lettre["question"], lettre["limite"], lettre["statut"]) == (
        "lettre_longue",
        "Lettre de motivation (version longue)",
        4000,
        "a_generer",
    )
    assert _travaux(file_de_travaux) == [("redaction.repondre", {"question_id": lettre["id"]})]


def test_une_reponse_se_regenere_a_la_demande(client, candidature, engine, file_de_travaux):
    dossier = candidature()
    question_id = _question_generee(engine, dossier, "Texte généré.")

    reponse = client.post(f"/api/candidatures/{dossier}/questions/{question_id}/generation")

    assert reponse.status_code == 202, reponse.text
    [question] = _formulaire(client, dossier)["questions"]
    assert question["statut"] == "a_generer"
    assert _travaux(file_de_travaux) == [("redaction.repondre", {"question_id": question_id})]


def test_une_question_se_retire_de_la_liste(client, candidature, engine):
    dossier = candidature()
    question_id = _question_generee(engine, dossier, "Texte généré.")

    reponse = client.delete(f"/api/candidatures/{dossier}/questions/{question_id}")

    assert reponse.status_code == 204, reponse.text
    assert _formulaire(client, dossier)["questions"] == []
    assert client.delete(f"/api/candidatures/{dossier}/questions/{question_id}").status_code == 404
