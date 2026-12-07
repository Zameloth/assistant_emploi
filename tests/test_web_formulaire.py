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
from assistant_emploi.redaction.modeles import OffreVisee, TexteLibre
from assistant_emploi.redaction.models import GesteSurSignalement, QuestionEnBase
from assistant_emploi.redaction.rapport import (
    Affirmation,
    Check,
    CheckId,
    CheckStatus,
    Detail,
    RapportPasse,
    RapportVerification,
    StatutAffirmation,
)
from assistant_emploi.redaction.relecture import lister_gestes
from assistant_emploi.redaction.verifications import CHECKS_D_UNE_REPONSE, verifier_texte_libre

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
    assert (pretentions["plancher"], pretentions["figees"], pretentions["retenues"]) == (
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


def test_une_question_deja_dans_le_formulaire_n_est_pas_ajoutee_deux_fois(
    client, candidature, file_de_travaux
):
    dossier = candidature()
    url = f"/api/candidatures/{dossier}/questions"
    client.post(url, json={"question": "Pourquoi nous rejoindre ?"})

    doublon = client.post(url, json={"question": " pourquoi  nous rejoindre ? "})
    lettre = client.post(f"/api/candidatures/{dossier}/lettre-longue", json={})
    seconde_lettre = client.post(f"/api/candidatures/{dossier}/lettre-longue", json={})

    assert doublon.status_code == 409 and "déjà" in doublon.json()["detail"]
    assert (lettre.status_code, seconde_lettre.status_code) == (201, 409)
    assert len(_formulaire(client, dossier)["questions"]) == 2
    assert len(_travaux(file_de_travaux)) == 2


def test_une_question_faite_d_espaces_est_refusee(client, candidature):
    dossier = candidature()

    reponse = client.post(f"/api/candidatures/{dossier}/questions", json={"question": "  \n "})

    assert reponse.status_code == 422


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
    assert (pretentions["figees"], pretentions["retenues"]) == (None, 43000)


VERIFIEE = RapportVerification(
    checks=[Check(id=i, status=CheckStatus.OK) for i in CHECKS_D_UNE_REPONSE]
).model_dump(mode="json")
INVENTEE = Affirmation(
    id="a1",
    affirmation="j'ai déployé un moteur de recommandation",
    statut=StatutAffirmation.NON_ETAYEE,
    motif="Aucune Fiche projet ne parle de recommandation.",
    texte_libre="reponse_1",
)


def _question_generee(
    engine,
    dossier: str,
    reponse: str,
    limite: int | None = 200,
    *,
    statut: str = "generee",
    rapport: dict | None = VERIFIEE,
    signalements: tuple[Affirmation, ...] = (),
    erreur_passe: str | None = None,
) -> int:
    """Une Question dont la Réponse est générée et vérifiée, telle que le worker l'enregistre."""
    passe = RapportPasse(affirmations=list(signalements), version_prompt="v1", modele="m")
    with Session(engine) as session, session.begin():
        ligne = QuestionEnBase(
            dossier=dossier,
            nature="question",
            question="Pourquoi souhaitez-vous rejoindre Pixelia ?",
            limite=limite,
            origine="saisie",
            obligatoire=False,
            ajoutee_le=HORLOGE.maintenant(),
            statut=statut,
            reponse=reponse,
            premier_jet=reponse,
            rapport=rapport,
            passe=None if erreur_passe else passe.model_dump(mode="json"),
            erreur_passe=erreur_passe,
        )
        session.add(ligne)
        session.flush()
        return ligne.id


def _valider(client, dossier: str, question_id: int):
    return client.post(f"/api/candidatures/{dossier}/questions/{question_id}/validation")


def test_une_reponse_verifiee_et_validee_entre_dans_reponses_md_et_garde_son_premier_jet(
    client, candidature, engine, depot
):
    dossier = candidature()
    question_id = _question_generee(engine, dossier, "Texte généré.")

    reponse = _valider(client, dossier, question_id)

    assert reponse.status_code == 200, reponse.text
    validee = reponse.json()
    assert (validee["statut"], validee["reponse"], validee["premier_jet"]) == (
        "validee",
        "Texte généré.",
        "Texte généré.",
    )
    [enregistree] = [r for r in depot.reponses_validees() if r.dossier == dossier]
    assert (enregistree.question, enregistree.reponse, enregistree.date) == (
        "Pourquoi souhaitez-vous rejoindre Pixelia ?",
        "Texte généré.",
        dt.date(2026, 12, 5),
    )


def test_la_premiere_reponse_validee_fige_les_pretentions_proposees(client, candidature, engine):
    dossier = candidature()
    question_id = _question_generee(engine, dossier, "Texte généré.")

    _valider(client, dossier, question_id)

    pretentions = _formulaire(client, dossier)["pretentions"]
    assert (pretentions["figees"], pretentions["retenues"]) == (43000, 43000)


def test_une_reponse_retouchee_repasse_les_verifications_avant_de_pouvoir_etre_validee(
    client, candidature, engine, depot, file_de_travaux
):
    dossier = candidature()
    question_id = _question_generee(engine, dossier, "Texte généré.")

    retouche = client.put(
        f"/api/candidatures/{dossier}/questions/{question_id}/reponse",
        json={"reponse": "  Texte retouché par Théo.  "},
    )

    assert retouche.status_code == 200, retouche.text
    question = retouche.json()
    assert (question["statut"], question["reponse"], question["premier_jet"]) == (
        "a_verifier",
        "Texte retouché par Théo.",
        "Texte généré.",
    )
    assert question["rapport"] is None and not question["validable"]
    assert _travaux(file_de_travaux) == [("redaction.repondre", {"question_id": question_id})]
    refus = _valider(client, dossier, question_id)
    assert refus.status_code == 409
    assert not [r for r in depot.reponses_validees() if r.dossier == dossier]


def test_une_retouche_au_dela_de_la_limite_est_refusee(client, candidature, engine):
    dossier = candidature()
    question_id = _question_generee(engine, dossier, "Texte généré.", limite=10)

    reponse = client.put(
        f"/api/candidatures/{dossier}/questions/{question_id}/reponse",
        json={"reponse": "Onze caractères et plus."},
    )

    assert reponse.status_code == 409
    assert "limite" in reponse.json()["detail"]


@pytest.mark.parametrize(
    ("etat", "motif"),
    [
        ({"statut": "a_generer"}, "pas encore"),
        (
            {
                "rapport": RapportVerification(
                    checks=[Check(id=CheckId.TIRETS, status=CheckStatus.ECHEC)]
                ).model_dump(mode="json")
            },
            "tirets",
        ),
        ({"erreur_passe": "ModelHTTPError : 503"}, "Passe de vérification"),
        ({"signalements": (INVENTEE,)}, "1 signalement(s) sans geste"),
    ],
)
def test_une_reponse_non_verifiee_ou_signalee_sans_geste_n_est_pas_validee(
    client, candidature, engine, depot, etat, motif
):
    dossier = candidature()
    question_id = _question_generee(engine, dossier, "Texte généré.", **etat)

    question = next(q for q in _formulaire(client, dossier)["questions"] if q["id"] == question_id)
    reponse = _valider(client, dossier, question_id)

    assert not question["validable"]
    assert any(motif in m for m in question["motifs_de_refus"])
    assert reponse.status_code == 409
    assert motif in reponse.json()["detail"]
    assert not [r for r in depot.reponses_validees() if r.dossier == dossier]


def test_un_geste_sur_chaque_signalement_de_la_reponse_permet_de_la_valider(
    client, candidature, engine
):
    dossier = candidature()
    question_id = _question_generee(engine, dossier, "Texte généré.", signalements=(INVENTEE,))

    geste = client.put(
        f"/api/candidatures/{dossier}/questions/{question_id}/signalements/a1",
        json={"geste": "a_corriger"},
    )

    assert geste.status_code == 204, geste.text
    [question] = _formulaire(client, dossier)["questions"]
    assert [s["geste"] for s in question["signalements"]] == ["a_corriger"]
    assert _valider(client, dossier, question_id).status_code == 200
    inconnu = client.put(
        f"/api/candidatures/{dossier}/questions/{question_id}/signalements/zz",
        json={"geste": "a_corriger"},
    )
    assert inconnu.status_code == 404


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


def test_une_limite_corrigee_remet_la_reponse_en_generation(
    client, candidature, engine, file_de_travaux
):
    dossier = candidature()
    question_id = _question_generee(engine, dossier, "Texte généré.", limite=None)

    reponse = client.patch(
        f"/api/candidatures/{dossier}/questions/{question_id}", json={"limite": 300}
    )

    assert reponse.status_code == 200, reponse.text
    assert (reponse.json()["limite"], reponse.json()["statut"]) == (300, "a_generer")
    assert _travaux(file_de_travaux) == [("redaction.repondre", {"question_id": question_id})]


def test_une_question_se_retire_de_la_liste(client, candidature, engine):
    dossier = candidature()
    question_id = _question_generee(engine, dossier, "Texte généré.")

    reponse = client.delete(f"/api/candidatures/{dossier}/questions/{question_id}")

    assert reponse.status_code == 204, reponse.text
    assert _formulaire(client, dossier)["questions"] == []
    assert client.delete(f"/api/candidatures/{dossier}/questions/{question_id}").status_code == 404


NEGATION_HONNETE = RapportVerification(
    checks=[Check(id=i, status=CheckStatus.OK) for i in CHECKS_D_UNE_REPONSE],
    avertissements=[
        Detail(
            code="terme_en_negation",
            message="« Spark » figure dans la liste « pas d'expérience », mais dans une négation.",
            document="texte_libre",
            texte_libre="reponse_1",
            extrait="Je n'ai pas encore travaillé avec Spark",
        )
    ],
).model_dump(mode="json")


def test_une_negation_honnete_dans_une_reponse_attend_un_geste_avant_la_validation(
    client, candidature, engine
):
    dossier = candidature()
    question_id = _question_generee(
        engine, dossier, "Je n'ai pas encore travaillé avec Spark.", rapport=NEGATION_HONNETE
    )

    [question] = _formulaire(client, dossier)["questions"]
    [negation] = question["signalements"]
    assert (negation["statut"], negation["geste"]) == ("negation", None)
    assert not question["validable"]
    assert _valider(client, dossier, question_id).status_code == 409

    geste = client.put(
        f"/api/candidatures/{dossier}/questions/{question_id}/signalements/{negation['id']}",
        json={"geste": "faux_signalement"},
    )

    assert geste.status_code == 204, geste.text
    [question] = _formulaire(client, dossier)["questions"]
    assert [s["geste"] for s in question["signalements"]] == ["faux_signalement"]
    assert _valider(client, dossier, question_id).status_code == 200


def _rapport_de(texte: str) -> dict:
    """Le rapport déterministe de la Réponse `texte`, tel que le worker l'enregistre."""
    offre = OffreVisee(entreprise="Pixelia", intitule="Data Scientist", langue="fr", contrat="cdi")
    return verifier_texte_libre(
        TexteLibre(nom="reponse_1", texte=texte), offre=offre, termes_interdits=["Spark"]
    ).model_dump(mode="json")


def _remplacer_le_texte(engine, question_id: int, texte: str) -> None:
    """La Réponse est régénérée ou retouchée : nouveau texte, nouveau rapport."""
    with Session(engine) as session, session.begin():
        ligne = session.get(QuestionEnBase, question_id)
        ligne.reponse = texte
        ligne.rapport = _rapport_de(texte)


def _geste_sur_la_negation(client, dossier: str, question_id: int, geste="faux_signalement"):
    [question] = _formulaire(client, dossier)["questions"]
    [negation] = question["signalements"]
    return client.put(
        f"/api/candidatures/{dossier}/questions/{question_id}/signalements/{negation['id']}",
        json={"geste": geste},
    )


def test_le_geste_sur_une_negation_ne_couvre_pas_un_texte_modifie(client, candidature, engine):
    dossier = candidature()
    sobre = "Je n'ai pas encore travaillé avec Spark."
    question_id = _question_generee(engine, dossier, sobre, rapport=_rapport_de(sobre))
    assert _geste_sur_la_negation(client, dossier, question_id).status_code == 204
    assert _valider_apres(client, dossier, question_id) is True

    prolongee = f"{sobre} Pourtant je le maîtrise parfaitement."
    _remplacer_le_texte(engine, question_id, prolongee)

    assert _valider(client, dossier, question_id).status_code == 409
    [question] = _formulaire(client, dossier)["questions"]
    assert [s["geste"] for s in question["signalements"]] == [None]


def _valider_apres(client, dossier: str, question_id: int) -> bool:
    [question] = _formulaire(client, dossier)["questions"]
    return question["validable"]


def test_un_geste_sur_une_negation_ne_depend_pas_de_la_passe(client, candidature, engine):
    dossier = candidature()
    texte = "Je n'ai pas encore travaillé avec Spark."
    question_id = _question_generee(
        engine, dossier, texte, rapport=_rapport_de(texte), erreur_passe="ModelHTTPError : 503"
    )

    assert _geste_sur_la_negation(client, dossier, question_id).status_code == 204

    [question] = _formulaire(client, dossier)["questions"]
    assert [s["geste"] for s in question["signalements"]] == ["faux_signalement"]
    assert any("Passe de vérification" in m for m in question["motifs_de_refus"])


def test_les_gestes_sur_une_negation_ne_sont_pas_des_donnees_d_evaluation_de_la_passe(
    client, candidature, engine
):
    dossier = candidature()
    texte = "Je n'ai pas encore travaillé avec Spark."
    question_id = _question_generee(engine, dossier, texte, rapport=_rapport_de(texte))

    _geste_sur_la_negation(client, dossier, question_id)

    with Session(engine) as session:
        assert lister_gestes(session) == []
        [ligne] = session.query(GesteSurSignalement).all()
    assert (ligne.statut, ligne.version_prompt, ligne.modele, ligne.trace) == (
        "negation",
        "",
        "",
        None,
    )


def test_une_negation_que_la_passe_classe_deja_interdite_n_attend_qu_un_geste(
    client, candidature, engine
):
    dossier = candidature()
    texte = "Je n'ai pas encore travaillé avec Spark."
    deja = INVENTEE.model_copy(
        update={
            "affirmation": "Je n'ai pas encore travaillé avec Spark",
            "statut": StatutAffirmation.INTERDITE,
            "code": "terme_interdit",
            "document": "texte_libre",
        }
    )
    _question_generee(engine, dossier, texte, rapport=_rapport_de(texte), signalements=(deja,))

    [question] = _formulaire(client, dossier)["questions"]

    assert [(s["id"], s["statut"]) for s in question["signalements"]] == [("a1", "interdite")]
