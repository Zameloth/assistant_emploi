import hashlib
import json
from collections.abc import Mapping
from contextlib import AbstractAsyncContextManager, nullcontext
from pathlib import Path
from typing import Any

from pydantic_ai.messages import ModelMessage, ModelMessagesTypeAdapter, ModelResponse
from pydantic_ai.models import Model, ModelRequestParameters
from pydantic_ai.settings import ModelSettings

from assistant_emploi.llm.ports import Etage, SourceModeles
from assistant_emploi.llm.prompts import Prompt

# Champs qui changent d'une exécution à l'autre sans changer ce qui est demandé au modèle.
_CHAMPS_VOLATILS = frozenset({"timestamp", "run_id", "conversation_id"})


class CassetteManquante(LookupError):
    """Aucune réponse enregistrée pour cette requête : il faut (ré)enregistrer la cassette."""


class Cassettes:
    """Adaptateur du port `LLM` qui rejoue des réponses enregistrées en JSON.

    Une cassette par requête, dans `<dossier>/<nom du prompt>/<clé>.json`, où la clé est le hash
    du modèle de l'étage, des messages et des outils de la requête. Sans `enregistreur`, une
    requête inconnue lève `CassetteManquante` ; avec, elle est envoyée à l'enregistreur (le vrai
    fournisseur) et sa réponse est écrite. Le coût d'une réponse rejouée n'est pas repris : rejouer
    ne coûte rien.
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
        return _ModeleCassette(
            self._modeles[etage], etage=etage, prompt=prompt, dossier=self._dossier, reel=reel
        )


class _ModeleCassette(Model):
    def __init__(
        self, nom: str, *, etage: Etage, prompt: Prompt, dossier: Path, reel: Model | None
    ):
        super().__init__()
        self._nom = nom
        self._etage = etage
        self._prompt = prompt
        self._dossier = dossier
        self._reel = reel

    @property
    def model_name(self) -> str:
        return self._nom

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

    def _run_scope(self) -> AbstractAsyncContextManager[None]:
        return self._reel._run_scope() if self._reel is not None else nullcontext()

    async def request(
        self,
        messages: list[ModelMessage],
        model_settings: ModelSettings | None,
        model_request_parameters: ModelRequestParameters,
    ) -> ModelResponse:
        requete = _requete(self._nom, messages, model_request_parameters)
        cle = hashlib.sha256(json.dumps(requete, sort_keys=True).encode()).hexdigest()[:16]
        chemin = self._dossier / self._prompt.nom / f"{cle}.json"

        if chemin.exists():
            contenu = json.loads(chemin.read_text(encoding="utf-8"))
            reponse = ModelMessagesTypeAdapter.validate_python([contenu["reponse"]])[0]
            assert isinstance(reponse, ModelResponse)
            details = {k: v for k, v in (reponse.provider_details or {}).items() if k != "cost"}
            reponse.provider_details = details or None
            return reponse

        if self._reel is None:
            raise CassetteManquante(
                f"Cassette manquante pour le prompt « {self._prompt.nom} » "
                f"(version {self._prompt.version}, étage {self._etage}, modèle {self._nom}) : "
                f"{chemin} introuvable. Enregistrez-la avec LLM_MODE=enregistrement."
            )

        reponse = await self._reel.request(messages, model_settings, model_request_parameters)
        chemin.parent.mkdir(parents=True, exist_ok=True)
        chemin.write_text(
            json.dumps(
                {
                    "prompt": self._prompt.nom,
                    "version_prompt": self._prompt.version,
                    "etage": str(self._etage),
                    "requete": requete,
                    "reponse": ModelMessagesTypeAdapter.dump_python([reponse], mode="json")[0],
                },
                ensure_ascii=False,
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )
        return reponse


def _requete(
    modele: str, messages: list[ModelMessage], parametres: ModelRequestParameters
) -> dict[str, Any]:
    """Ce qui est demandé au modèle, sans les champs volatils : la base de la clé de cassette."""
    outils = [*parametres.function_tools, *parametres.output_tools]
    return {
        "modele": modele,
        "messages": _sans_champs_volatils(
            ModelMessagesTypeAdapter.dump_python(messages, mode="json")
        ),
        "outils": [
            {
                "nom": outil.name,
                "description": outil.description,
                "parametres": outil.parameters_json_schema,
            }
            for outil in outils
        ],
    }


def _sans_champs_volatils(valeur: Any) -> Any:
    if isinstance(valeur, dict):
        return {
            cle: _sans_champs_volatils(v)
            for cle, v in valeur.items()
            if cle not in _CHAMPS_VOLATILS
        }
    if isinstance(valeur, list):
        return [_sans_champs_volatils(v) for v in valeur]
    return valeur
