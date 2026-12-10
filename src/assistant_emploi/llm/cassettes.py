import asyncio
import hashlib
import json
from collections.abc import AsyncGenerator, Mapping
from contextlib import asynccontextmanager
from dataclasses import asdict, replace
from pathlib import Path
from typing import Any

from pydantic_ai import RunContext
from pydantic_ai.messages import (
    BaseToolCallPart,
    BaseToolReturnPart,
    ModelMessage,
    ModelMessagesTypeAdapter,
    ModelRequest,
    ModelResponse,
    RetryFeedbackPart,
    RetryPromptPart,
    SystemPromptPart,
    TextPart,
    ThinkingPart,
    UserPromptPart,
)
from pydantic_ai.models import Model, ModelRequestParameters, StreamedResponse
from pydantic_ai.settings import ModelSettings

from assistant_emploi.llm.ports import Appel, Etage, SourceModeles
from assistant_emploi.llm.prompts import Prompt

REGLAGES_HORS_CLE = frozenset({"thinking"})
"""Réglages hors de la clé d'une cassette : l'effort de raisonnement n'en change pas la clé, sans
quoi changer `LLM_EFFORT_*` obligerait à réenregistrer (donc à payer) toutes les cassettes. Il est
en revanche écrit dans la cassette (`appel.effort`) et vérifié au rejeu."""


EFFORT_INCONNU = "effort_inconnu"
"""Clé de `provider_details` posée sur la réponse d'une cassette sans effort enregistré."""


class CassetteManquante(LookupError):
    """Aucune réponse enregistrée pour cette requête : il faut (ré)enregistrer la cassette."""


class CassetteEffortDifferent(LookupError):
    """La cassette a été enregistrée à un autre effort de raisonnement que celui demandé : la
    rejouer attribuerait à cet effort les tokens et le raisonnement d'un autre."""


class Cassettes:
    """Adaptateur du port `SourceModeles` qui rejoue des réponses enregistrées en JSON.

    Une cassette par requête, dans `<dossier>/<nom du prompt>/<clé>.json`. La clé est le hash
    de la forme canonique de la requête (voir `_requete`) : modèle de l'étage, réglages du
    modèle, messages et définitions des outils. Sans `enregistreur`, une requête inconnue lève
    `CassetteManquante` ; avec, elle est envoyée à l'enregistreur (le vrai fournisseur) et sa
    réponse est écrite. Le coût d'une réponse rejouée n'est pas repris : rejouer ne coûte rien.
    Le streaming n'est pas rejoué.
    """

    def __init__(
        self,
        dossier: Path,
        modeles: Mapping[Etage, str],
        enregistreur: SourceModeles | None = None,
    ):
        self._dossier = Path(dossier)
        self._modeles = dict(modeles)
        self._enregistreur = enregistreur

    def modele(self, etage: Etage, prompt: Prompt) -> Model:
        reel = self._enregistreur.modele(etage, prompt) if self._enregistreur else None
        appel = Appel(
            tache=prompt.nom,
            version_prompt=prompt.version,
            etage=etage,
            modele=self._modeles[etage],
        )
        return _ModeleCassette(appel, dossier=self._dossier, reel=reel)


class _ModeleCassette(Model):
    """Rejoue ou enregistre ; présente à l'agent le profil par défaut de pydantic-ai.

    Ce n'est volontairement pas un `WrapperModel` : celui-ci délègue au modèle enveloppé son
    profil, ses réglages et la préparation des requêtes. L'agent préparerait alors la requête
    selon le profil d'OpenRouter à l'enregistrement et selon un autre au rejeu, ce qui
    changerait la clé de cassette entre les deux. Seul le cycle de vie public du vrai modèle
    (`__aenter__`, `__aexit__`) est délégué, en mode enregistrement ; le vrai modèle prépare
    lui-même sa requête dans son `request`.
    """

    def __init__(self, appel: Appel, *, dossier: Path, reel: Model | None):
        super().__init__()
        self._appel = appel
        self._dossier = dossier
        self._reel = reel

    @property
    def model_name(self) -> str:
        return self._appel.modele

    @property
    def system(self) -> str:
        return "cassette"

    async def __aenter__(self):
        if self._reel is not None:
            await self._reel.__aenter__()
        return self

    async def __aexit__(self, *exc_info: Any) -> bool | None:
        if self._reel is not None:
            return await self._reel.__aexit__(*exc_info)
        return None

    async def request(
        self,
        messages: list[ModelMessage],
        model_settings: ModelSettings | None,
        model_request_parameters: ModelRequestParameters,
    ) -> ModelResponse:
        requete = _requete(self._appel.modele, messages, model_settings, model_request_parameters)
        cle = hashlib.sha256(json.dumps(requete, sort_keys=True).encode()).hexdigest()[:16]
        chemin = self._dossier / self._appel.tache / f"{cle}.json"

        effort = _effort(model_settings)
        lue = await asyncio.to_thread(_lire, chemin)
        if lue is not None:
            reponse, appel_enregistre = lue
            if "effort" not in appel_enregistre:
                # Cassette d'avant #104 : rejouée telle quelle (même en enregistrement : on ne
                # paie pas toutes les anciennes d'un coup), mais son effort est inconnu, ce que
                # le journal et les traces notent (`EFFORT_INCONNU`).
                reponse.provider_details = {
                    **(reponse.provider_details or {}),
                    EFFORT_INCONNU: True,
                }
                return reponse
            stocke = appel_enregistre["effort"]
            if stocke == effort:
                return reponse
            if self._reel is None:
                enregistree = f"à l'effort {stocke}" if stocke else "sans effort"
                raise CassetteEffortDifferent(
                    f"Cassette du prompt « {self._appel.tache} » enregistrée {enregistree}, "
                    f"effort demandé : {effort or 'aucun'} ({chemin}). "
                    "Réenregistrez-la avec LLM_MODE=enregistrement."
                )

        if self._reel is None:
            raise CassetteManquante(
                f"Cassette manquante pour le prompt « {self._appel.tache} » "
                f"(version {self._appel.version_prompt}, étage {self._appel.etage}, "
                f"modèle {self._appel.modele}) : {chemin} introuvable. "
                "Enregistrez-la avec LLM_MODE=enregistrement."
            )

        reponse = await self._reel.request(messages, model_settings, model_request_parameters)
        await asyncio.to_thread(
            _ecrire, chemin, replace(self._appel, effort=effort), requete, reponse
        )
        return reponse

    @asynccontextmanager
    async def request_stream(
        self,
        messages: list[ModelMessage],
        model_settings: ModelSettings | None,
        model_request_parameters: ModelRequestParameters,
        run_context: RunContext[Any] | None = None,
    ) -> AsyncGenerator[StreamedResponse]:
        raise NotImplementedError(
            f"Les cassettes ne rejouent pas le streaming (prompt « {self._appel.tache} ») : "
            "utiliser `run` plutôt que `run_stream`."
        )
        yield  # pragma: no cover


def _effort(reglages: ModelSettings | None) -> str | None:
    effort = (reglages or {}).get("thinking")
    return effort if isinstance(effort, str) else None


def _lire(chemin: Path) -> tuple[ModelResponse, dict[str, Any]] | None:
    if not chemin.exists():
        return None
    contenu = json.loads(chemin.read_text(encoding="utf-8"))
    reponse = ModelMessagesTypeAdapter.validate_python([contenu["reponse"]])[0]
    assert isinstance(reponse, ModelResponse)
    details = {k: v for k, v in (reponse.provider_details or {}).items() if k != "cost"}
    reponse.provider_details = details or None
    return reponse, contenu["appel"]


def _ecrire(chemin: Path, appel: Appel, requete: dict[str, Any], reponse: ModelResponse) -> None:
    chemin.parent.mkdir(parents=True, exist_ok=True)
    # L'identifiant de génération du fournisseur relie la cassette publique au compte qui l'a
    # enregistrée (ADR 0004) : il n'est pas gardé.
    enregistree = replace(reponse, provider_response_id=None)
    contenu = {
        "appel": {**asdict(appel), "etage": str(appel.etage)},
        "requete": requete,
        "reponse": ModelMessagesTypeAdapter.dump_python([enregistree], mode="json")[0],
    }
    chemin.write_text(json.dumps(contenu, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _requete(
    modele: str,
    messages: list[ModelMessage],
    reglages: ModelSettings | None,
    parametres: ModelRequestParameters,
) -> dict[str, Any]:
    """Forme canonique de ce qui est demandé au modèle : la base de la clé de cassette.

    Elle est construite champ par champ plutôt que par sérialisation des messages de
    pydantic-ai : un champ ajouté par une nouvelle version de pydantic-ai, des métadonnées
    (`provider_details`, coût, `state`, horodatages, identifiants de run ou d'appel d'outil)
    ne changent pas la clé. Les arguments et retours d'outils sont gardés tels quels : ce sont
    des données métier.
    """
    outils = [*parametres.function_tools, *parametres.output_tools]
    return {
        "modele": modele,
        "reglages": json.loads(
            json.dumps(
                {k: v for k, v in (reglages or {}).items() if k not in REGLAGES_HORS_CLE},
                sort_keys=True,
                default=str,
            )
        ),
        "messages": [_message_canonique(message) for message in messages],
        "outils": [
            {
                "nom": outil.name,
                "description": outil.description,
                "parametres": outil.parameters_json_schema,
            }
            for outil in outils
        ],
    }


def _message_canonique(message: ModelMessage) -> dict[str, Any]:
    if isinstance(message, ModelRequest):
        return {
            "role": "requete",
            "instructions": message.instructions,
            "parties": [_partie_canonique(partie) for partie in message.parts],
        }
    return {"role": "reponse", "parties": [_partie_canonique(partie) for partie in message.parts]}


def _partie_canonique(partie: Any) -> dict[str, Any]:
    if isinstance(partie, SystemPromptPart):
        return {"type": "systeme", "contenu": partie.content}
    if isinstance(partie, UserPromptPart):
        return {"type": "utilisateur", "contenu": _contenu_utilisateur(partie.content)}
    if isinstance(partie, TextPart):
        return {"type": "texte", "contenu": partie.content}
    if isinstance(partie, ThinkingPart):
        return {"type": "reflexion", "contenu": partie.content}
    if isinstance(partie, BaseToolCallPart):
        return {
            "type": "appel_outil",
            "outil": partie.tool_name,
            "arguments": partie.args_as_dict(),
        }
    if isinstance(partie, BaseToolReturnPart):
        return {
            "type": "retour_outil",
            "outil": partie.tool_name,
            "contenu": partie.model_response_str(),
        }
    if isinstance(partie, RetryPromptPart | RetryFeedbackPart):
        return {"type": "relance", "contenu": partie.model_response()}
    return {"type": getattr(partie, "part_kind", type(partie).__name__)}


def _contenu_utilisateur(contenu: Any) -> Any:
    if isinstance(contenu, str):
        return contenu
    return [element if isinstance(element, str) else repr(element) for element in contenu]
