"""Pipeline d'Adéquation : Pré-tri, récupération du texte complet, Adéquation complète.

Usage :

    pipeline = PipelineAdequation.depuis_reglages(Settings(), engine)
    adequation = await pipeline.evaluer(offre_id)   # enregistrée, et rendue typée
    derniere_adequation(session, offre_id)          # relue plus tard (Tri, Digest, évaluation)

Dans le worker, le travail `adequation.evaluer` (`travaux.mettre_en_file_adequation`) l'appelle.
Le Pré-tri est toujours à l'étage `triage` ; l'Adéquation complète à l'étage configuré.
"""

import asyncio
import logging
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime

from pydantic import BaseModel, ConfigDict
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from assistant_emploi.adequation.agents import (
    CitationFiche,
    PromptsAdequation,
    SortieAdequation,
    SortiePreTri,
    variables_complete,
    variables_pre_tri,
)
from assistant_emploi.adequation.citations import citations_introuvables
from assistant_emploi.adequation.contexte import SourceContexte, contexte_mcp
from assistant_emploi.adequation.criteres import (
    ChampsOffre,
    Elimination,
    evaluer_criteres_eliminatoires,
)
from assistant_emploi.adequation.models import Adequation
from assistant_emploi.adequation.score import (
    Appreciation,
    Note,
    Verdict,
    calculer_score,
    drapeau_incoherence,
    noter_contrat,
)
from assistant_emploi.collecte.ats.adaptateurs import registre_ats
from assistant_emploi.collecte.ats.client import ClientRegule, TransportHttpx
from assistant_emploi.collecte.ats.enrichissement import (
    appliquer_enrichissement,
    recuperer_par_lien,
)
from assistant_emploi.collecte.ats.port import Ats, ErreurAts, Langue
from assistant_emploi.collecte.ats.texte import detecter_langue
from assistant_emploi.collecte.models import Apparition, OffreCanonique
from assistant_emploi.collecte.service import en_utc
from assistant_emploi.config import Settings
from assistant_emploi.depot.fichiers import FicheProjet
from assistant_emploi.horloge import Horloge, HorlogeReelle
from assistant_emploi.llm import Etage, SocleLLM
from assistant_emploi.suivi.cache import CandidatureResumee, historique_entreprise

logger = logging.getLogger(__name__)


class CritereEvalue(BaseModel):
    """Un Critère pondéré de l'Adéquation : sa note (Appréciation, ou note du code dans [0, 1]),
    sa justification et ses citations."""

    model_config = ConfigDict(frozen=True)

    critere: str
    note: Note
    justification: str
    citations_offre: list[str] = []
    citations_fiches: list[CitationFiche] = []


class CitationIntrouvable(BaseModel):
    """Une citation que l'Offre ou la Fiche projet ne contient pas mot pour mot."""

    model_config = ConfigDict(frozen=True)

    source: str
    """`offre`, ou l'identifiant de la Fiche projet citée."""
    extrait: str


class AdequationLue(BaseModel):
    """Une Adéquation enregistrée, telle que la lisent le Tri, le Digest et l'évaluation."""

    model_config = ConfigDict(frozen=True)

    id: int
    offre_id: int
    evaluee_le: datetime
    version_prompt_pre_tri: str
    modele_pre_tri: str
    estimation: int
    champs: ChampsOffre
    eliminations: list[Elimination]
    eliminee: bool
    version_prompt: str | None
    modele: str | None
    texte_complet: bool | None
    criteres: list[CritereEvalue] | None
    verdict: Verdict | None
    condition: str | None
    synthese: str | None
    langue: Langue | None
    score: float | None
    drapeau_incoherence: bool | None
    citations_introuvables: list[CitationIntrouvable]
    nb_citations_introuvables: int | None
    alerte_immediate: bool


@dataclass(frozen=True)
class _Resume:
    titre: str
    entreprise: str
    ville: str
    historique: tuple[CandidatureResumee, ...] = ()

    def en_texte(self) -> str:
        return (
            f"Intitulé : {self.titre}\nEntreprise : {self.entreprise}\n"
            f"Lieu : {self.ville or 'inconnu'}"
        )

    def pour_adequation_complete(self, texte: str | None) -> str:
        corps = texte or "(Texte complet indisponible : seul le résumé ci-dessus est connu.)"
        texte = f"{self.en_texte()}\n\n## Texte de l'Offre\n\n{corps}"
        if self.historique:
            lignes = "\n".join(_ligne_historique(c) for c in self.historique)
            texte += f"\n\n## Candidatures passées chez cette entreprise\n\n{lignes}"
        return texte


def _ligne_historique(candidature: CandidatureResumee) -> str:
    morceaux = [f"état {candidature.etat}"]
    if candidature.creee_le:
        morceaux.append(f"créée le {candidature.creee_le.isoformat()}")
    if candidature.envoyee_le:
        morceaux.append(f"envoyée le {candidature.envoyee_le.isoformat()}")
    return f"- « {candidature.intitule} » : {' ; '.join(morceaux)}"


class PipelineAdequation:
    """Évalue une Offre canonique en deux passes et enregistre son Adéquation.

    Les transactions sont courtes : aucune n'est ouverte pendant un appel au LLM, au Dépôt ou à
    un ATS.
    """

    def __init__(
        self,
        *,
        engine: Engine,
        socle: SocleLLM,
        contexte: SourceContexte,
        registre_ats: Mapping[str, Ats],
        horloge: Horloge,
        etage_complete: Etage = Etage.REDACTION,
        prompts: PromptsAdequation | None = None,
    ):
        self._engine = engine
        self._socle = socle
        self._contexte = contexte
        self._registre_ats = dict(registre_ats)
        self._horloge = horloge
        self._etage_complete = etage_complete
        self._prompts = prompts or PromptsAdequation.par_defaut()

    @classmethod
    def depuis_reglages(cls, reglages: Settings, engine: Engine) -> "PipelineAdequation":
        """Le pipeline de production : socle LLM selon `LLM_MODE`, façade MCP du service Dépôt,
        API publiques des ATS, horloge réelle, étage `LLM_ETAGE_ADEQUATION`."""
        return cls(
            engine=engine,
            socle=SocleLLM.depuis_reglages(reglages, engine),
            contexte=contexte_mcp(reglages),
            registre_ats=registre_ats(ClientRegule(TransportHttpx())),
            horloge=HorlogeReelle(),
            etage_complete=Etage(reglages.llm_etage_adequation),
        )

    async def evaluer(self, offre_id: int, *, reevaluer: bool = False) -> AdequationLue:
        """L'Adéquation de l'Offre, évaluée et enregistrée.

        Une Offre déjà évaluée garde son Adéquation (un travail repris ne paie pas deux fois),
        sauf avec `reevaluer`, qui enregistre une nouvelle Adéquation à côté de l'ancienne.
        """
        if not reevaluer:
            existante = await asyncio.to_thread(self._existante, offre_id)
            if existante is not None:
                return existante
        resume = await asyncio.to_thread(self._resume, offre_id)
        contexte = await self._contexte.lire("fr")
        criteres_eliminatoires = contexte.attentes.criteres_eliminatoires

        agent = self._socle.agent(
            self._prompts.pre_tri,
            etage=Etage.TRIAGE,
            output_type=SortiePreTri,
            variables=variables_pre_tri(contexte),
        )
        pre_tri = (await agent.run(resume.en_texte())).output
        champs = ChampsOffre(titre=resume.titre, **pre_tri.model_dump(exclude={"estimation"}))
        eliminations = evaluer_criteres_eliminatoires(champs, criteres_eliminatoires)
        ligne = Adequation(
            offre_id=offre_id,
            evaluee_le=self._horloge.maintenant().astimezone(UTC),
            version_prompt_pre_tri=self._prompts.pre_tri.version,
            modele_pre_tri=agent.model.model_name,
            estimation=pre_tri.estimation,
            champs=champs.model_dump(mode="json"),
            eliminations=_eliminations(eliminations),
            eliminee=bool(eliminations),
            alerte_immediate=False,
        )
        if eliminations:
            return await asyncio.to_thread(self._enregistrer, ligne)

        texte = await asyncio.to_thread(self._texte_complet, offre_id)
        # Le Profil se lit dans la langue de l'Offre (Variante CV FR ou ENG).
        langue = detecter_langue(texte) if texte else None
        if langue is not None and langue != "fr":
            contexte = await self._contexte.lire(langue)
        agent = self._socle.agent(
            self._prompts.complete,
            etage=self._etage_complete,
            output_type=SortieAdequation,
            variables=variables_complete(contexte),
            cache_prefixe=True,
        )
        sortie = (await agent.run(resume.pour_adequation_complete(texte))).output

        # Le texte complet précise le résumé : ses champs l'emportent, le Pré-tri comble les trous.
        complets = sortie.champs.model_dump(exclude_none=True)
        champs = champs.model_copy(update=complets)
        eliminations = evaluer_criteres_eliminatoires(champs, criteres_eliminatoires)
        criteres = _criteres(sortie, champs)
        score = calculer_score({c.critere: c.note for c in criteres}, contexte.attentes.poids)

        ligne.champs = champs.model_dump(mode="json")
        ligne.eliminations = _eliminations(eliminations)
        ligne.eliminee = bool(eliminations)
        ligne.version_prompt = self._prompts.complete.version
        ligne.modele = agent.model.model_name
        ligne.texte_complet = texte is not None
        ligne.criteres = [c.model_dump(mode="json") for c in criteres]
        ligne.verdict = sortie.verdict
        ligne.condition = sortie.condition
        ligne.synthese = sortie.synthese
        ligne.langue = sortie.langue or langue
        ligne.score = score
        ligne.drapeau_incoherence = drapeau_incoherence(sortie.verdict, score)
        ligne.alerte_immediate = (
            not eliminations
            and sortie.verdict == "postuler"
            and score >= contexte.attentes.seuil_alerte_immediate
        )
        introuvables = _citations_introuvables(
            criteres, f"{resume.en_texte()}\n\n{texte or ''}", contexte.fiches_projet
        )
        ligne.citations_introuvables = [c.model_dump() for c in introuvables]
        ligne.nb_citations_introuvables = len(introuvables)
        return await asyncio.to_thread(self._enregistrer, ligne)

    def _existante(self, offre_id: int) -> AdequationLue | None:
        with Session(self._engine) as session:
            return derniere_adequation(session, offre_id)

    def _resume(self, offre_id: int) -> _Resume:
        with Session(self._engine) as session:
            offre = session.get_one(OffreCanonique, offre_id)
            historique = [
                c
                for c in historique_entreprise(session, offre.entreprise)
                if c.offre_id != offre_id
            ]
            return _Resume(
                titre=offre.titre,
                entreprise=offre.entreprise,
                ville=offre.ville,
                historique=tuple(historique),
            )

    def _texte_complet(self, offre_id: int) -> str | None:
        """Le plus long texte connu de l'Offre, après l'avoir demandé à l'ATS de ses liens.

        Une panne de l'ATS n'arrête pas l'Adéquation : l'Offre est évaluée sur ce qu'elle a.
        """
        with Session(self._engine) as session:
            offre = session.get_one(OffreCanonique, offre_id)
            entreprise = offre.entreprise
            urls = [a.url for a in offre.apparitions if a.url]
        for url in urls:
            try:
                trouvee = recuperer_par_lien(url, self._registre_ats, entreprise=entreprise)
            except ErreurAts:
                logger.warning("Offre %s : texte complet indisponible chez l'ATS", offre_id)
                continue
            if trouvee is not None:
                with Session(self._engine) as session, session.begin():
                    offre = session.get_one(OffreCanonique, offre_id)
                    appliquer_enrichissement(
                        session, offre, url, trouvee, vue_le=self._horloge.maintenant()
                    )
                break
        with Session(self._engine) as session:
            textes = session.scalars(
                select(Apparition.texte).where(
                    Apparition.offre_id == offre_id, Apparition.texte.is_not(None)
                )
            )
            return max((t for t in textes if t.strip()), key=len, default=None)

    def _enregistrer(self, ligne: Adequation) -> AdequationLue:
        with Session(self._engine) as session, session.begin():
            session.add(ligne)
            session.flush()
            return _lue(ligne)


def _eliminations(eliminations: list[Elimination]) -> list[dict[str, str]]:
    return [{"critere": e.critere, "motif": e.motif} for e in eliminations]


_NOTE_DE_LA_LANGUE: dict[Langue | None, Appreciation] = {
    "fr": "colle",
    "en": "coince",
    None: "inconnu",
}


def _criteres(sortie: SortieAdequation, champs: ChampsOffre) -> list[CritereEvalue]:
    """Les Critères pondérés : ceux du LLM, puis le contrat et la langue, notés par le code."""
    du_llm = [
        CritereEvalue(
            critere=nom,
            note=evaluation.appreciation,
            justification=evaluation.justification,
            citations_offre=evaluation.citations_offre,
            citations_fiches=evaluation.citations_fiches,
        )
        for nom, evaluation in sortie.criteres().items()
    ]
    contrat = CritereEvalue(
        critere="contrat",
        note=noter_contrat(champs.contrat),
        justification=f"Contrat {champs.contrat or 'inconnu'}.",
    )
    langue = CritereEvalue(
        critere="langue",
        note=_NOTE_DE_LA_LANGUE[sortie.langue],
        justification=f"Offre en {sortie.langue or 'langue inconnue'}.",
    )
    return [*du_llm, contrat, langue]


def _citations_introuvables(
    criteres: list[CritereEvalue], texte_offre: str, fiches: list[FicheProjet]
) -> list[CitationIntrouvable]:
    textes_fiches = {fiche.id: fiche.texte for fiche in fiches}
    introuvables = [
        CitationIntrouvable(source="offre", extrait=extrait)
        for critere in criteres
        for extrait in citations_introuvables(critere.citations_offre, texte_offre)
    ]
    for critere in criteres:
        for citation in critere.citations_fiches:
            texte = textes_fiches.get(citation.fiche)
            if texte is None or citations_introuvables([citation.extrait], texte):
                introuvables.append(
                    CitationIntrouvable(source=citation.fiche, extrait=citation.extrait)
                )
    return introuvables


def derniere_adequation(session: Session, offre_id: int) -> AdequationLue | None:
    """La plus récente Adéquation de l'Offre, ou `None` si elle n'a jamais été évaluée."""
    ligne = session.scalar(
        select(Adequation)
        .where(Adequation.offre_id == offre_id)
        .order_by(Adequation.evaluee_le.desc(), Adequation.id.desc())
        .limit(1)
    )
    return _lue(ligne) if ligne else None


def _lue(ligne: Adequation) -> AdequationLue:
    return AdequationLue(
        id=ligne.id,
        offre_id=ligne.offre_id,
        evaluee_le=en_utc(ligne.evaluee_le),
        version_prompt_pre_tri=ligne.version_prompt_pre_tri,
        modele_pre_tri=ligne.modele_pre_tri,
        estimation=ligne.estimation,
        champs=ChampsOffre.model_validate(ligne.champs),
        eliminations=[Elimination(e["critere"], e["motif"]) for e in ligne.eliminations],  # type: ignore[arg-type]
        eliminee=ligne.eliminee,
        version_prompt=ligne.version_prompt,
        modele=ligne.modele,
        texte_complet=ligne.texte_complet,
        criteres=(
            [CritereEvalue.model_validate(c) for c in ligne.criteres]
            if ligne.criteres is not None
            else None
        ),
        verdict=ligne.verdict,  # type: ignore[arg-type]
        condition=ligne.condition,
        synthese=ligne.synthese,
        langue=ligne.langue,  # type: ignore[arg-type]
        score=ligne.score,
        drapeau_incoherence=ligne.drapeau_incoherence,
        citations_introuvables=[
            CitationIntrouvable.model_validate(c) for c in ligne.citations_introuvables or []
        ],
        nb_citations_introuvables=ligne.nb_citations_introuvables,
        alerte_immediate=ligne.alerte_immediate,
    )
