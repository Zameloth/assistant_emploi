"""Génération des Réponses aux Questions de formulaire (#62) : le seam est
`GenerateurReponse.repondre`.

Le LLM est remplacé au port `SourceModeles` par un faux modèle : il rend les Réponses qu'on lui
donne, tour après tour, et retient ce qu'on lui a demandé. Le Dépôt emploi est le persona.
"""

import asyncio
import datetime as dt
from datetime import datetime
from pathlib import Path
from unittest.mock import Mock

import pytest
from balises_support import entre_balises
from procrastinate import App
from procrastinate.testing import InMemoryConnector
from pydantic_ai.exceptions import ModelAPIError
from pydantic_ai.messages import (
    ModelMessage,
    ModelResponse,
    RetryPromptPart,
    ToolCallPart,
    ToolReturnPart,
    UserPromptPart,
)
from pydantic_ai.models import Model
from pydantic_ai.models.function import AgentInfo, FunctionModel
from sqlalchemy.orm import Session

from assistant_emploi.depot.factice import depot_factice
from assistant_emploi.depot.fichiers import OffreSuivie, ReponseEnregistree
from assistant_emploi.depot.port import NouvelleCandidature
from assistant_emploi.horloge import PARIS, HorlogeReglable
from assistant_emploi.llm import Etage, JournalCouts, Prompt, SocleLLM
from assistant_emploi.redaction.dossier import inscrire_je_postule
from assistant_emploi.redaction.formulaire import (
    NouvelleQuestion,
    ajouter_question,
    demander_lettre_longue,
    regenerer,
    retoucher_reponse,
)
from assistant_emploi.redaction.reponses import GenerateurReponse, ReponseAReprendre
from assistant_emploi.travaux import mettre_en_file_prechargement_questions
from assistant_emploi.worker.app import construire_app

RACINE = Path(__file__).resolve().parents[1]
PERSONA = RACINE / "tests" / "fixtures" / "persona"
HORLOGE = HorlogeReglable(datetime(2026, 12, 5, 10, tzinfo=PARIS))
MOTIVATION = "J'ai construit un jeu de 60 questions pour évaluer un assistant documentaire."
COURTE = "Vos modèles de vision servent des usines : je veux apprendre à les évaluer."


class ModeleJoue:
    """Rend, à chaque requête de la rédaction, la Réponse suivante de `reponses` (la dernière
    se répète), et `affirmations` à la Passe de vérification."""

    def __init__(
        self,
        reponses: list[str],
        affirmations: list[dict] | None = None,
        *,
        pannes: int = 0,
        pannes_de_passe: int = 0,
        pendant_la_redaction=None,
    ):
        self.reponses = reponses
        self.affirmations = affirmations or []
        self.pannes = pannes
        self.pannes_de_passe = pannes_de_passe
        self.pendant_la_redaction = pendant_la_redaction
        self.requetes: list[list[ModelMessage]] = []
        self.instructions: str | None = None
        self.verifie: list[str] = []

    def modele(self, etage: Etage, prompt: Prompt) -> Model:
        if prompt.nom == "passe_verification":
            return FunctionModel(self._verifier, model_name=f"faux/{etage}")
        return FunctionModel(self._rediger, model_name=f"faux/{etage}")

    def _rediger(self, messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        if self.pannes:
            self.pannes -= 1
            raise ModelAPIError("faux", "fournisseur indisponible")
        if self.pendant_la_redaction is not None:
            self.pendant_la_redaction()
            self.pendant_la_redaction = None
        self.requetes.append(messages)
        self.instructions = info.instructions
        texte = self.reponses[min(len(self.requetes), len(self.reponses)) - 1]
        sortie = {"reponse": texte, "citations": []}
        return ModelResponse(parts=[ToolCallPart(info.output_tools[0].name, sortie)])

    def _verifier(self, messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        if self.pannes_de_passe:
            self.pannes_de_passe -= 1
            raise ModelAPIError("faux", "passe indisponible")
        self.verifie.append(_texte_utilisateur(messages))
        sortie = {"affirmations": self.affirmations}
        return ModelResponse(parts=[ToolCallPart(info.output_tools[0].name, sortie)])

    @property
    def message(self) -> str:
        return _texte_utilisateur(self.requetes[0])

    def relances(self) -> list[str]:
        """Ce que l'agent a refusé au modèle, dans la dernière conversation."""
        return [
            str(p.content)
            for m in self.requetes[-1]
            for p in m.parts
            if isinstance(p, RetryPromptPart)
            or (isinstance(p, ToolReturnPart) and p.outcome == "retried")
        ]


def _texte_utilisateur(messages: list[ModelMessage]) -> str:
    return "\n".join(
        str(p.content) for m in messages for p in m.parts if isinstance(p, UserPromptPart)
    )


@pytest.fixture
def depot(tmp_path):
    return depot_factice(PERSONA, tmp_path / "depot")


@pytest.fixture
def dossier(engine, depot, evaluer) -> str:
    offre_id = evaluer("Pixelia", texte="Nous entraînons des modèles de vision pour l'industrie.")
    dossier = depot.creer_candidature(
        NouvelleCandidature(
            offre=OffreSuivie(intitule="Ingénieur data", entreprise="Pixelia", source="LinkedIn"),
            date=dt.date(2026, 12, 4),
        )
    )
    depot.ecrire_lettre(dossier, macros={"entreprise": "Pixelia", "motivation": MOTIVATION})
    with Session(engine) as session, session.begin():
        inscrire_je_postule(session, dossier, offre_id=offre_id, moment=HORLOGE.maintenant())
    return dossier


@pytest.fixture
def poser(engine, depot, dossier):
    def _poser(question: str, limite: int | None = None) -> int:
        with Session(engine) as session, session.begin():
            nouvelle = NouvelleQuestion(question=question, limite=limite)
            return ajouter_question(
                session, depot, dossier, nouvelle, moment=HORLOGE.maintenant()
            ).id

    return _poser


@pytest.fixture
def generateur(engine, depot):
    def _generateur(modele: ModeleJoue) -> GenerateurReponse:
        return GenerateurReponse(
            engine=engine,
            socle=SocleLLM(modele, JournalCouts(engine)),
            depot=depot,
            horloge=HORLOGE,
        )

    return _generateur


def test_une_reponse_trop_longue_est_redemandee_et_la_reponse_gardee_respecte_la_limite(
    poser, generateur
):
    question_id = poser("Pourquoi souhaitez-vous rejoindre Pixelia ?", limite=100)
    trop_longue = "Vos modèles de vision m'intéressent. " * 5
    modele = ModeleJoue([trop_longue, COURTE])

    question = asyncio.run(generateur(modele).repondre(question_id))

    assert len(trop_longue) > 100 >= len(COURTE)
    assert (question.statut, question.reponse, question.caracteres) == (
        "generee",
        COURTE,
        len(COURTE),
    )
    [relance] = modele.relances()
    assert "100 caractères" in relance


def test_une_reponse_toujours_trop_longue_passe_en_echec_sans_texte(poser, generateur):
    question_id = poser("Pourquoi souhaitez-vous rejoindre Pixelia ?", limite=20)

    question = asyncio.run(generateur(ModeleJoue([COURTE])).repondre(question_id))

    assert (question.statut, question.reponse) == ("echec", None)
    assert question.erreur


def test_la_question_et_l_offre_sont_entre_leurs_balises(poser, generateur):
    """Le contenu tiers est balisé (#121) : la Question lue dans la page, et l'Offre."""
    question_id = poser("Pourquoi souhaitez-vous rejoindre Pixelia ?")
    modele = ModeleJoue([COURTE])

    asyncio.run(generateur(modele).repondre(question_id))

    assert entre_balises(modele.message, "question") == [
        "Pourquoi souhaitez-vous rejoindre Pixelia ?"
    ]
    [offre] = entre_balises(modele.message, "offre")
    assert "Nous entraînons des modèles de vision pour l'industrie." in offre
    assert "## Lettre du Dossier" not in offre


def test_les_reponses_validees_aux_questions_proches_sont_donnees_en_exemples(poser, generateur):
    question_id = poser("Pourquoi souhaitez-vous rejoindre Pixelia ?")
    modele = ModeleJoue([COURTE])

    asyncio.run(generateur(modele).repondre(question_id))

    exemples = modele.message.split("## Réponses validées à des questions proches")[1]
    proche = "### Pourquoi souhaitez-vous rejoindre Lumen Analytics ?"
    assert proche in exemples
    assert exemples.index(proche) < exemples.index("### Décrivez un projet dont vous êtes fière.")
    assert "Vos prévisions de la demande servent des magasins" in exemples


def test_la_reponse_deja_validee_a_la_meme_question_n_est_pas_son_propre_exemple(
    depot, dossier, poser, generateur
):
    depot.ecrire_reponse(
        dossier,
        ReponseEnregistree(
            question="pourquoi souhaitez-vous  rejoindre PIXELIA ?",
            reponse="Une ancienne version validée.",
            date=dt.date(2026, 12, 5),
        ),
    )
    question_id = poser("Pourquoi souhaitez-vous rejoindre Pixelia ?")
    modele = ModeleJoue([COURTE])

    asyncio.run(generateur(modele).repondre(question_id))

    assert "Une ancienne version validée." not in modele.message


INVENTEE = {
    "emplacement": "texte_libre/reponse_1",
    "affirmation": "j'ai déployé un moteur de recommandation",
    "statut": "non_etayee",
    "motif": "Aucune Fiche projet ne parle de recommandation.",
}


def test_la_reponse_passe_par_les_memes_garde_fous_que_la_lettre(poser, generateur):
    question_id = poser("Pourquoi souhaitez-vous rejoindre Pixelia ?", limite=300)
    avec_tiret = "Je veux évaluer vos modèles — et j'ai déployé un moteur de recommandation."
    modele = ModeleJoue(
        [avec_tiret],
        affirmations=[{**INVENTEE, "emplacement": f"texte_libre/reponse_{question_id}"}],
    )

    question = asyncio.run(generateur(modele).repondre(question_id))

    assert question.statut == "generee"
    statuts = {c.id.value: c.status.value for c in question.rapport.checks}
    assert statuts == {
        "termes_interdits": "ok",
        "langue": "ok",
        "tirets": "echec",
        "listes": "ok",
        "longueur_reponse": "ok",
        "jetons": "ok",
    }
    [verifie] = modele.verifie
    assert f"[texte_libre/reponse_{question_id}]" in verifie and avec_tiret in verifie
    [signalement] = question.signalements
    assert (signalement.affirmation, signalement.statut) == (INVENTEE["affirmation"], "non_etayee")


def test_la_lettre_longue_developpe_la_lettre_du_dossier(engine, depot, dossier, generateur):
    with Session(engine) as session, session.begin():
        lettre_id = demander_lettre_longue(
            session, depot, dossier, None, moment=HORLOGE.maintenant()
        ).id
    modele = ModeleJoue(["Une lettre longue."])

    question = asyncio.run(generateur(modele).repondre(lettre_id))

    assert question.reponse == "Une lettre longue."
    assert "## Lettre longue demandée" in modele.message
    lettre = modele.message.split("## Lettre du Dossier")[1]
    assert MOTIVATION in lettre and "Camille Martin" in lettre


def test_un_texte_retouche_est_reverifie_sans_etre_redige_et_garde_son_premier_jet(
    engine, depot, dossier, poser, generateur
):
    question_id = poser("Pourquoi souhaitez-vous rejoindre Pixelia ?", limite=300)
    modele = ModeleJoue([COURTE])
    asyncio.run(generateur(modele).repondre(question_id))
    with Session(engine) as session, session.begin():
        retoucher_reponse(session, depot, dossier, question_id, "Je veux évaluer vos modèles.")

    question = asyncio.run(generateur(modele).repondre(question_id))

    assert len(modele.requetes) == 1  # la retouche n'est pas réécrite
    assert modele.verifie[-1].count("Je veux évaluer vos modèles.") == 1
    assert (question.statut, question.reponse, question.premier_jet) == (
        "generee",
        "Je veux évaluer vos modèles.",
        COURTE,
    )
    assert question.rapport is not None and question.validable


def test_un_fournisseur_en_panne_fait_reprendre_puis_echouer_la_reponse(poser, generateur):
    question_id = poser("Pourquoi souhaitez-vous rejoindre Pixelia ?")
    modele = ModeleJoue([COURTE], pannes=5)

    with pytest.raises(ReponseAReprendre):
        asyncio.run(generateur(modele).repondre(question_id))
    question = asyncio.run(generateur(modele).repondre(question_id))

    assert question.statut == "echec"
    assert "ModelAPIError" in question.erreur


def test_une_passe_en_panne_est_reprise_puis_laisse_la_reponse_non_validable(poser, generateur):
    question_id = poser("Pourquoi souhaitez-vous rejoindre Pixelia ?")
    modele = ModeleJoue([COURTE], pannes_de_passe=5)

    with pytest.raises(ReponseAReprendre):
        asyncio.run(generateur(modele).repondre(question_id))
    question = asyncio.run(generateur(modele).repondre(question_id))

    assert len(modele.requetes) == 1  # la reprise ne repaie pas la rédaction
    assert (question.statut, question.reponse) == ("generee", COURTE)
    assert "ModelAPIError" in question.erreur_passe
    assert not question.validable


def test_une_regeneration_demandee_pendant_la_redaction_n_est_pas_perdue(
    engine, depot, dossier, poser, generateur
):
    question_id = poser("Pourquoi souhaitez-vous rejoindre Pixelia ?")

    def regenerer_pendant():
        with Session(engine) as session, session.begin():
            regenerer(session, depot, dossier, question_id)

    modele = ModeleJoue([COURTE, "Une seconde rédaction."], pendant_la_redaction=regenerer_pendant)

    premiere = asyncio.run(generateur(modele).repondre(question_id))
    seconde = asyncio.run(generateur(modele).repondre(question_id))

    assert (premiere.statut, premiere.reponse) == ("a_generer", None)
    assert (seconde.statut, seconde.reponse) == ("generee", "Une seconde rédaction.")


def test_le_retour_libre_de_theo_est_donne_a_la_regeneration_avec_la_reponse_precedente(
    engine, depot, dossier, poser, generateur
):
    question_id = poser("Pourquoi souhaitez-vous rejoindre Pixelia ?")
    asyncio.run(generateur(ModeleJoue([COURTE])).repondre(question_id))
    with Session(engine) as session, session.begin():
        regenerer(session, depot, dossier, question_id, retour="Cite le jeu de 60 questions.")
    modele = ModeleJoue(["Une rédaction plus concrète."])

    question = asyncio.run(generateur(modele).repondre(question_id))

    retour = modele.message.split("## Retour de l'utilisateur sur la Réponse précédente")[1]
    assert "Cite le jeu de 60 questions." in retour and COURTE in retour
    assert (question.retour, question.reponse) == (
        "Cite le jeu de 60 questions.",
        "Une rédaction plus concrète.",
    )


# --- Dans le worker ---------------------------------------------------------------------------


def test_le_worker_precharge_les_questions_puis_genere_chacune_de_leurs_reponses(
    engine_du_processus,
):
    connector = InMemoryConnector()
    file = App(connector=connector)
    repondues = []

    async def precharger(dossier: str) -> list[int]:
        return [7, 8] if dossier == "Pixelia_2026-12-04" else []

    class Generateur:
        async def repondre(self, question_id: int) -> None:
            repondues.append(question_id)

    worker = construire_app(
        connector,
        Mock(),
        (),
        generateur_reponse=Generateur,
        precharger=precharger,
    )

    async def scenario():
        async with file.open_async():
            await mettre_en_file_prechargement_questions(file, "Pixelia_2026-12-04")
        await worker.run_worker_async(wait=False, install_signal_handlers=False)

    asyncio.run(scenario())

    assert sorted(repondues) == [7, 8]
    assert [j["status"] for j in connector.jobs.values()] == ["succeeded"] * 3


# --- De bout en bout, sur cassettes -----------------------------------------------------------


def test_une_reponse_du_persona_sur_cassettes_tient_dans_sa_limite(
    poser, engine, depot, socle_sur_cassettes
):
    """`ENREGISTRER_CASSETTES=1` (avec `OPENROUTER_API_KEY`) enregistre la rédaction et la
    Passe de vérification par de vrais appels OpenRouter."""
    question_id = poser("Pourquoi souhaitez-vous rejoindre Pixelia ?", limite=600)
    generateur = GenerateurReponse(
        engine=engine, socle=socle_sur_cassettes, depot=depot, horloge=HORLOGE
    )

    question = asyncio.run(generateur.repondre(question_id))

    assert question.statut == "generee", question.erreur
    assert 0 < question.caracteres <= 600
    assert question.erreur_passe is None
    longueur = next(c for c in question.rapport.checks if c.id == "longueur_reponse")
    assert longueur.status == "ok"


def test_une_question_sur_un_sujet_de_la_liste_recoit_un_aveu_honnete_signale_sans_echec(
    poser, engine, depot, socle_sur_cassettes
):
    """L'exception du prompt : la Question porte elle-même sur un sujet de la liste « pas
    d'expérience » du persona. La Réponse avoue le manque ; la vérification ne l'écarte pas, elle
    l'avertit."""
    question_id = poser("Avez-vous de l'expérience avec Kubernetes ?", limite=600)
    generateur = GenerateurReponse(
        engine=engine, socle=socle_sur_cassettes, depot=depot, horloge=HORLOGE
    )

    question = asyncio.run(generateur.repondre(question_id))

    assert question.statut == "generee", question.erreur
    assert "Kubernetes" in question.reponse
    termes = next(c for c in question.rapport.checks if c.id == "termes_interdits")
    assert termes.status == "ok", question.reponse
    assert [a.code for a in question.rapport.avertissements] == ["terme_en_negation"]
    assert [s.statut for s in question.signalements if s.code == "terme_en_negation"] == [
        "negation"
    ]


def test_une_offre_sans_entreprise_connue_est_decrite_comme_inconnue_a_la_reponse():
    from assistant_emploi.llm.pseudonymes import DonneesPersonnelles, Pseudonymes
    from assistant_emploi.redaction.formulaire import QuestionLue
    from assistant_emploi.redaction.modeles import OffreVisee
    from assistant_emploi.redaction.reponses import _message

    offre = OffreVisee(entreprise="", intitule="Data Scientist H/F", langue="fr")
    question = QuestionLue.model_construct(
        nature="question", question="Pourquoi nous ?", limite=None, retour=None
    )

    envoye = Pseudonymes(DonneesPersonnelles()).masquer(_message(question, offre, None, []))

    assert "Entreprise : inconnue" in envoye
