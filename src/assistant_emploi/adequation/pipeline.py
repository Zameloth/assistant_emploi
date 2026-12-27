"""Pipeline d'Adéquation : Pré-tri, récupération du texte complet, Adéquation complète.

Usage :

    pipeline = PipelineAdequation.depuis_reglages(Settings(), engine)
    adequation = await pipeline.evaluer(offre_id)   # enregistrée, et rendue typée
    derniere_adequation(session, offre_id)          # relue plus tard (Tri, Digest, évaluation)

Dans le worker, le travail `adequation.evaluer` (`travaux.mettre_en_file_adequation`) l'appelle.
Le Pré-tri est toujours à l'étage `triage` ; l'Adéquation complète à l'étage configuré. Les deux
passes tournent à température nulle (#9).
"""

import asyncio
import logging
from collections.abc import Collection
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, TypeAdapter
from pydantic_ai.settings import ModelSettings
from sqlalchemy import Engine, Select, func, select
from sqlalchemy.orm import Session

from assistant_emploi.adequation.agents import (
    CitationFicheProjet,
    PromptsAdequation,
    SortieAdequation,
    SortiePreTri,
    variables_complete,
    variables_pre_tri,
)
from assistant_emploi.adequation.citations import citations_introuvables
from assistant_emploi.adequation.contexte import Contexte, SourceContexte, contexte_mcp
from assistant_emploi.adequation.criteres import (
    ChampsOffre,
    Elimination,
    evaluer_criteres_eliminatoires,
)
from assistant_emploi.adequation.models import Adequation, EtapeAdequation, EtapeElimination
from assistant_emploi.adequation.score import (
    Note,
    Verdict,
    calculer_score,
    drapeau_incoherence,
    noter_contrat,
    noter_langue,
)
from assistant_emploi.collecte.ats.client import Client, ClientRegule, TransportHttpx
from assistant_emploi.collecte.ats.enrichissement import (
    RegistreAts,
    appliquer_enrichissement,
    recuperer_par_lien,
)
from assistant_emploi.collecte.ats.port import ErreurAts
from assistant_emploi.collecte.linkedin_texte import (
    LectureLinkedInRefusee,
    PagesLinkedIn,
    PagesLinkedInHttp,
    TexteLinkedIn,
    apparition_a_lire,
    appliquer_texte_linkedin,
    noter_lecture_echouee,
)
from assistant_emploi.collecte.models import Apparition, OffreCanonique, TexteOffre
from assistant_emploi.collecte.service import en_utc
from assistant_emploi.collecte.sites_carriere import client_poli, registre_par_lien
from assistant_emploi.collecte.sites_carriere.politesse import ClientPoli
from assistant_emploi.collecte.url import analyser_url
from assistant_emploi.collecte.vocabulaire import INCONNUS, ChampsCollectes, libelle
from assistant_emploi.config import Effort, Settings
from assistant_emploi.depot.fichiers import FicheProjet
from assistant_emploi.horloge import Horloge, HorlogeReelle
from assistant_emploi.llm import Etage, SocleLLM
from assistant_emploi.llm.balises import baliser_offre
from assistant_emploi.llm.pseudonymes import en_clair
from assistant_emploi.redaction.donnees_personnelles import pseudonymes_des_reglages
from assistant_emploi.suivi.cache import CandidatureResumee, historique_entreprise
from assistant_emploi.texte import Langue, detecter_langue

logger = logging.getLogger(__name__)

REGLAGES_DES_PASSES = ModelSettings(temperature=0)
"""Température nulle : une Offre évaluée deux fois doit l'être pareil (#9)."""

_ELIMINATIONS = TypeAdapter(list[Elimination])


class CitationIntrouvable(BaseModel):
    """Une citation que l'Offre ou la Fiche projet ne contient pas mot pour mot."""

    model_config = ConfigDict(frozen=True)

    source: str
    """`offre`, ou l'identifiant de la Fiche projet citée."""
    extrait: str


class CritereApprecie(BaseModel):
    """Un Critère pondéré de l'Adéquation : son Appréciation (ou la note du code dans [0, 1]
    pour le contrat), sa justification et ses citations."""

    model_config = ConfigDict(frozen=True)

    critere: str
    appreciation: Note
    justification: str
    citations_offre: list[str] = []
    citations_fiches_projet: list[CitationFicheProjet] = []


class AdequationComplete(BaseModel):
    """Le résultat de la seconde passe, sur le texte complet de l'Offre (ou son résumé)."""

    model_config = ConfigDict(frozen=True)

    version_prompt: str
    modele: str
    texte_complet: bool
    """Faux si l'Offre a été évaluée sur son seul résumé, faute de texte, ou sur un extrait
    d'alerte (texte partiel)."""
    langue: Langue | None
    """Détectée par le code dans le texte ; elle a choisi le Profil et note le critère `langue`."""
    criteres: list[CritereApprecie]
    verdict: Verdict
    condition: str | None
    synthese: str
    score: float
    drapeau_incoherence: bool
    citations_introuvables: list[CitationIntrouvable]


class AdequationLue(BaseModel):
    """Une Adéquation enregistrée, telle que la lisent le Tri, le Digest et l'évaluation."""

    model_config = ConfigDict(frozen=True)

    id: int
    offre_id: int
    evaluee_le: datetime
    etape: EtapeAdequation
    version_prompt_pre_tri: str
    modele_pre_tri: str
    estimation: int
    champs: ChampsOffre
    eliminations: list[Elimination]
    etape_elimination: EtapeElimination | None
    complete: AdequationComplete | None
    """Vide pour une Offre éliminée au Pré-tri ou dont l'Adéquation complète reste à faire."""
    alerte_immediate: bool
    alerte_envoyee_le: datetime | None
    """Quand l'Alerte immédiate est partie ; vide tant qu'aucun appareil ne l'a reçue."""

    @property
    def terminee(self) -> bool:
        return self.etape == "terminee"

    @property
    def eliminee(self) -> bool:
        return self.etape_elimination is not None

    @property
    def verdict(self) -> Verdict | None:
        """Le Verdict de l'Adéquation complète ; vide sans elle (Offre éliminée au Pré-tri)."""
        return self.complete.verdict if self.complete else None

    @property
    def score(self) -> float | None:
        """Le score de l'Adéquation complète ; vide sans elle."""
        return self.complete.score if self.complete else None


_AVERTISSEMENT_TEXTE_PARTIEL = (
    "(Texte partiel : seul cet extrait de l'annonce est connu, et il peut être coupé ou "
    "incomplet. Une rubrique absente (profil recherché, années d'expérience, stack, séniorité "
    "sans nombre d'années) n'est pas une exigence absente : c'est une information inconnue, pas "
    "un défaut de l'Offre.)"
)


@dataclass(frozen=True)
class _Offre:
    id: int
    titre: str
    entreprise: str
    ville: str
    historique: tuple[CandidatureResumee, ...]
    collectes: ChampsCollectes = INCONNUS
    """Ce que la collecte a stocké sur l'Offre canonique : connu, donc il prime sur le modèle."""

    def resume(self) -> str:
        lignes = [
            f"Intitulé : {self.titre}",
            f"Entreprise : {self.entreprise or 'inconnue'}",
            f"Lieu : {self.ville or 'inconnu'}",
        ]
        if self.collectes.contrat:
            lignes.append(f"Contrat : {libelle(self.collectes.contrat)}")
        if self.collectes.teletravail:
            lignes.append(f"Télétravail : {libelle(self.collectes.teletravail)}")
        return "\n".join(lignes)

    def pour_adequation_complete(self, texte: TexteOffre | None) -> str:
        if texte is None:
            corps = "(Texte complet indisponible : seul le résumé ci-dessus est connu.)"
        elif texte.partiel:
            corps = f"{_AVERTISSEMENT_TEXTE_PARTIEL}\n\n{texte.contenu}"
        else:
            corps = texte.contenu
        message = baliser_offre(f"{self.resume()}\n\n## Texte de l'Offre\n\n{corps}")
        if self.historique:
            lignes = "\n".join(_ligne_historique(c) for c in self.historique)
            message += f"\n\n## Candidatures passées chez cette entreprise\n\n{en_clair(lignes)}"
        return message


def _ligne_historique(candidature: CandidatureResumee) -> str:
    morceaux = [f"état {candidature.etat}"]
    if candidature.creee_le:
        morceaux.append(f"créée le {candidature.creee_le.isoformat()}")
    if candidature.envoyee_le:
        morceaux.append(f"envoyée le {candidature.envoyee_le.isoformat()}")
    return f"- « {candidature.intitule} » : {' ; '.join(morceaux)}"


@dataclass(frozen=True)
class _Jugement:
    """Ce que la seconde passe ajoute à la ligne du Pré-tri."""

    champs: ChampsOffre
    eliminations: list[Elimination]
    complete: AdequationComplete
    alerte_immediate: bool


def _texte_de_l_ats(apparition: Apparition) -> bool:
    """Vrai si l'Apparition vient de l'ATS de son lien et porte son texte (le texte lu sur la page
    d'une Source comme LinkedIn n'est pas celui d'un ATS)."""
    reference = analyser_url(apparition.url) if apparition.url else None
    return (
        reference is not None
        and reference.cle_ats is not None
        and reference.source == apparition.source
        and bool((apparition.texte or "").strip())
    )


def reglages_de_l_adequation_complete(reglages: Settings) -> dict[str, Any]:
    """L'étage et l'effort de l'Adéquation complète, tels que `PipelineAdequation` les reçoit :
    le pipeline de production et la campagne d'évaluation les prennent ici."""
    return {
        "etage_complete": Etage(reglages.llm_etage_adequation),
        "effort_complete": reglages.effort_adequation,
    }


class PipelineAdequation:
    """Évalue une Offre canonique en deux passes et enregistre son Adéquation.

    Les transactions sont courtes : aucune n'est ouverte pendant un appel au LLM, au Dépôt ou à
    un ATS. Le contexte (Profil, Fiches projet, Attentes) est lu en une session MCP par Offre.
    """

    def __init__(
        self,
        *,
        engine: Engine,
        socle: SocleLLM,
        contexte: SourceContexte,
        registre_ats: RegistreAts,
        horloge: Horloge,
        etage_complete: Etage = Etage.REDACTION,
        effort_complete: Effort | None = None,
        prompts: PromptsAdequation | None = None,
        pages_linkedin: PagesLinkedIn | None = None,
    ):
        self._engine = engine
        self._socle = socle
        self._contexte = contexte
        self._registre_ats = dict(registre_ats)
        self._horloge = horloge
        self._etage_complete = etage_complete
        self._effort_complete = effort_complete
        self._prompts = prompts or PromptsAdequation.par_defaut()
        self._pages_linkedin = pages_linkedin

    @classmethod
    def depuis_reglages(
        cls,
        reglages: Settings,
        engine: Engine,
        client_ats: Client | None = None,
        pages_linkedin: PagesLinkedIn | None = None,
        client_site: ClientPoli | None = None,
    ) -> "PipelineAdequation":
        """Le pipeline de production : socle LLM selon `LLM_MODE`, façade MCP du service Dépôt,
        API publiques des ATS (par `client_ats`, le client partagé du processus, ou un client
        à lui) et Workday CXS par le client poli des sites carrière (`client_site`, celui du
        processus, ou un client à lui), page publique des Offres LinkedIn (par `pages_linkedin`,
        le lecteur partagé du processus, ou un lecteur à lui : un seul délai entre deux requêtes),
        horloge réelle, étage `LLM_ETAGE_ADEQUATION`."""
        if not reglages.linkedin_lecture:
            pages_linkedin = None
        elif pages_linkedin is None:
            pages_linkedin = PagesLinkedInHttp.pour_linkedin(delai=reglages.linkedin_delai_lectures)
        return cls(
            engine=engine,
            socle=SocleLLM.depuis_reglages(
                reglages, engine, pseudonymes=pseudonymes_des_reglages(reglages)
            ),
            contexte=contexte_mcp(reglages),
            registre_ats=registre_par_lien(
                client_ats or ClientRegule(TransportHttpx()), client_site or client_poli(engine)
            ),
            horloge=HorlogeReelle(),
            **reglages_de_l_adequation_complete(reglages),
            pages_linkedin=pages_linkedin,
        )

    async def evaluer(self, offre_id: int, *, reevaluer: bool = False) -> AdequationLue:
        """L'Adéquation de l'Offre, évaluée et enregistrée.

        Une Offre déjà évaluée garde son Adéquation (un travail repris ne paie pas deux fois) ;
        une évaluation interrompue après le Pré-tri reprend à l'Adéquation complète. Avec
        `reevaluer`, une nouvelle Adéquation est enregistrée à côté de l'ancienne ; si elle a été
        interrompue, la reprise la poursuit au lieu d'en commencer une troisième.
        """
        en_cours = await asyncio.to_thread(self._derniere, offre_id)
        if reevaluer and en_cours is not None and en_cours.terminee:
            en_cours = None
        if en_cours is not None and en_cours.etape == "terminee":
            await self._texte_de_la_carte_a_l_aveugle(offre_id)  # reprise après une panne
            return en_cours
        lecture_tentee = False
        if en_cours is None:
            # Une Offre LinkedIn sans autre texte est lue avant le Pré-tri, pour l'affichage (Tri,
            # Labels, aveugle : même éliminée, elle a son texte) et le contrat qu'elle complète ;
            # le Pré-tri, lui, ne juge que le résumé, comme pour toute Offre.
            lecture_tentee = await self._lire_linkedin(offre_id, avant_l_ats=True)
        offre = await asyncio.to_thread(self._offre, offre_id)
        contexte = await self._contexte.lire()
        if en_cours is None:
            en_cours = await self._pre_trier(offre, contexte)
            if en_cours.etape == "terminee":
                await self._texte_de_la_carte_a_l_aveugle(offre_id, lecture_tentee)
                return en_cours
        texte = await self._texte_lu(offre_id, lecture_tentee)
        offre = await asyncio.to_thread(self._offre, offre_id)  # l'ATS a pu compléter ses champs
        jugement = await self._adequation_complete(offre, contexte, texte, en_cours.champs)
        return await asyncio.to_thread(self._finaliser, en_cours.id, jugement)

    async def _texte_de_la_carte_a_l_aveugle(
        self, offre_id: int, lecture_tentee: bool = False
    ) -> None:
        """La carte à l'aveugle montre le texte : complet pour toutes les Offres tirées, sinon son
        état dirait si le Pré-tri a éliminé l'Offre. Idempotent : un texte déjà fourni par l'ATS
        n'est pas redemandé."""
        if await asyncio.to_thread(self._a_l_aveugle, offre_id):
            await self._texte_lu(offre_id, lecture_tentee)

    async def _pre_trier(self, offre: _Offre, contexte: Contexte) -> AdequationLue:
        """Première passe, sur le résumé ; enregistrée aussitôt, pour ne jamais la repayer."""
        prompt = self._prompts.pre_tri
        agent = self._socle.agent(
            prompt,
            etage=Etage.TRIAGE,
            output_type=SortiePreTri,
            variables=variables_pre_tri(contexte),
            model_settings=REGLAGES_DES_PASSES,
            offre_id=offre.id,
        )
        pre_tri = (await agent.run(baliser_offre(offre.resume()))).output
        champs = ChampsOffre(
            titre=offre.titre, **pre_tri.model_dump(exclude={"estimation"})
        ).avec_connus(offre.collectes)
        eliminations = evaluer_criteres_eliminatoires(
            champs, contexte.attentes.criteres_eliminatoires
        )
        maintenant = self._horloge.maintenant().astimezone(UTC)
        ligne = Adequation(
            offre_id=offre.id,
            evaluee_le=maintenant,
            terminee_le=maintenant if eliminations else None,
            etape="terminee" if eliminations else "pre_tri_fait",
            version_prompt_pre_tri=prompt.version,
            modele_pre_tri=self._socle.nom_du_modele(prompt, etage=Etage.TRIAGE),
            estimation=pre_tri.estimation,
            champs=champs.model_dump(mode="json"),
            eliminations=[asdict(e) for e in eliminations],
            etape_elimination="pre_tri" if eliminations else None,
            alerte_immediate=False,
        )
        return await asyncio.to_thread(self._inserer, ligne)

    def _reglages_complete(self) -> ModelSettings:
        """Les réglages de l'Adéquation complète : avec un effort propre (`LLM_EFFORT_ADEQUATION`),
        il l'emporte sur celui de son étage, et le journal note celui qui part au fournisseur."""
        if self._effort_complete is None:
            return REGLAGES_DES_PASSES
        return ModelSettings(**REGLAGES_DES_PASSES, thinking=self._effort_complete)

    async def _adequation_complete(
        self,
        offre: _Offre,
        contexte: Contexte,
        texte: TexteOffre | None,
        champs_pre_tri: ChampsOffre,
    ) -> _Jugement:
        """Seconde passe, sur le texte complet (ou l'extrait, ou le seul résumé), puis le jugement
        du code."""
        # Le Profil se lit dans la langue de l'Offre (Variante CV FR ou ENG).
        langue = detecter_langue(texte.contenu) if texte else None
        prompt = self._prompts.complete
        agent = self._socle.agent(
            prompt,
            etage=self._etage_complete,
            output_type=SortieAdequation,
            variables=variables_complete(contexte, langue),
            cache_prefixe=True,
            model_settings=self._reglages_complete(),
            offre_id=offre.id,
        )
        sortie = (await agent.run(offre.pour_adequation_complete(texte))).output

        # Le texte complet précise le résumé : ses champs l'emportent, le Pré-tri comble les trous ;
        # les champs stockés sur l'Offre priment sur les deux.
        champs = champs_pre_tri.model_copy(
            update=sortie.champs.model_dump(exclude_none=True)
        ).avec_connus(offre.collectes)
        eliminations = evaluer_criteres_eliminatoires(
            champs, contexte.attentes.criteres_eliminatoires
        )
        criteres = _criteres(sortie, champs, langue)
        score = calculer_score(
            {c.critere: c.appreciation for c in criteres}, contexte.attentes.poids
        )
        texte_offre = f"{offre.resume()}\n\n{texte.contenu if texte else ''}"
        complete = AdequationComplete(
            version_prompt=prompt.version,
            modele=self._socle.nom_du_modele(prompt, etage=self._etage_complete),
            texte_complet=texte is not None and not texte.partiel,
            langue=langue,
            criteres=criteres,
            verdict=sortie.verdict,
            condition=sortie.condition,
            synthese=sortie.synthese,
            score=score,
            drapeau_incoherence=drapeau_incoherence(sortie.verdict, score),
            citations_introuvables=_citations_introuvables(
                criteres, texte_offre, contexte.fiches_projet
            ),
        )
        alerte = (
            not eliminations
            and sortie.verdict == "postuler"
            and score >= contexte.attentes.seuil_alerte_immediate
        )
        return _Jugement(champs, eliminations, complete, alerte)

    def _derniere(self, offre_id: int) -> AdequationLue | None:
        with Session(self._engine) as session:
            return derniere_adequation(session, offre_id)

    def _a_l_aveugle(self, offre_id: int) -> bool:
        # Import tardif : `evaluation.alerte_aveugle` lit lui-même les Adéquations de ce module.
        from assistant_emploi.evaluation.alerte_aveugle import est_a_l_aveugle

        with Session(self._engine) as session:
            return est_a_l_aveugle(session, offre_id)

    def _offre(self, offre_id: int) -> _Offre:
        with Session(self._engine) as session:
            offre = session.get_one(OffreCanonique, offre_id)
            historique = [
                c
                for c in historique_entreprise(session, offre.entreprise)
                if c.offre_id != offre_id
            ]
            return _Offre(
                id=offre_id,
                titre=offre.titre,
                entreprise=offre.entreprise,
                ville=offre.ville,
                historique=tuple(historique),
                collectes=offre.champs,
            )

    async def _texte_lu(self, offre_id: int, lecture_tentee: bool = False) -> TexteOffre | None:
        """Le texte retenu de l'Offre (`OffreCanonique.texte_retenu`) : celui de l'ATS de ses
        liens ; à défaut, celui de la page LinkedIn d'une Offre d'alerte, si elle n'a pas déjà été
        lue (avant le Pré-tri) ou refusée. Un refus de LinkedIn n'arrête pas l'Adéquation : l'Offre
        garde son résumé, ou son extrait d'alerte."""
        await asyncio.to_thread(self._texte_de_l_ats_des_liens, offre_id)
        if not lecture_tentee:  # une seule lecture par Adéquation
            await self._lire_linkedin(offre_id)
        return await asyncio.to_thread(self._texte_retenu, offre_id)

    async def _lire_linkedin(self, offre_id: int, *, avant_l_ats: bool = False) -> bool:
        """Lit la page LinkedIn de l'Offre si elle n'a aucun texte ; vrai si une lecture a été
        tentée. Un refus définitif (404, page de connexion, description vide) est noté sur
        l'Apparition : plus jamais relue. Un refus passager (429, 5xx, réseau) ne marque rien :
        la prochaine Adéquation de l'Offre relira. Avant l'ATS, une Offre dont un lien révèle un
        ATS supporté attend qu'il réponde : le texte de l'ATS prime."""
        if self._pages_linkedin is None:
            return False
        url = await asyncio.to_thread(self._url_linkedin_a_lire, offre_id, avant_l_ats)
        if url is None:
            return False
        try:
            lu = await self._pages_linkedin.lire(url)
        except LectureLinkedInRefusee as refus:
            logger.warning(
                "Offre %s : texte complet indisponible chez LinkedIn, refus %s (%s)",
                offre_id,
                "définitif" if refus.definitif else "passager",
                refus,
            )
            if refus.definitif:
                await asyncio.to_thread(self._noter_lecture_echouee, offre_id, url)
            return True
        await asyncio.to_thread(self._poser_texte_linkedin, offre_id, url, lu)
        return True

    def _url_linkedin_a_lire(self, offre_id: int, avant_l_ats: bool) -> str | None:
        with Session(self._engine) as session:
            offre = session.get_one(OffreCanonique, offre_id)
            apparition = apparition_a_lire(offre)
            if apparition is None:
                return None
            if avant_l_ats and any(self._ats_supporte(url) for url in offre.urls):
                return None
            return apparition.url

    def _ats_supporte(self, url: str) -> bool:
        reference = analyser_url(url)
        return (
            reference is not None
            and reference.cle_ats is not None
            and reference.source in self._registre_ats
        )

    def _poser_texte_linkedin(self, offre_id: int, url: str, lu: TexteLinkedIn) -> None:
        with Session(self._engine) as session, session.begin():
            appliquer_texte_linkedin(
                session.get_one(OffreCanonique, offre_id),
                url,
                lu,
                self._horloge.maintenant().astimezone(UTC),
            )

    def _noter_lecture_echouee(self, offre_id: int, url: str) -> None:
        with Session(self._engine) as session, session.begin():
            noter_lecture_echouee(
                session.get_one(OffreCanonique, offre_id),
                url,
                self._horloge.maintenant().astimezone(UTC),
            )

    def _texte_retenu(self, offre_id: int) -> TexteOffre | None:
        with Session(self._engine) as session:
            return session.get_one(OffreCanonique, offre_id).texte_de_l_offre

    def _texte_de_l_ats_des_liens(self, offre_id: int) -> None:
        """Demande le texte complet à l'ATS des liens de l'Offre.

        Une panne de l'ATS n'arrête pas l'Adéquation : l'Offre est évaluée sur ce qu'elle a. Une
        Offre dont l'ATS a déjà donné le texte (le polling d'une Entreprise cible) n'est pas
        redemandée : chez Ashby, ce serait relire tout le board.
        """
        with Session(self._engine) as session:
            offre = session.get_one(OffreCanonique, offre_id)
            entreprise = offre.entreprise
            urls = offre.urls
            deja_fourni = any(_texte_de_l_ats(a) for a in offre.apparitions)
        for url in [] if deja_fourni else urls:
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

    def _inserer(self, ligne: Adequation) -> AdequationLue:
        with Session(self._engine) as session, session.begin():
            session.add(ligne)
            session.flush()
            return _lue(ligne)

    def _finaliser(self, adequation_id: int, jugement: _Jugement) -> AdequationLue:
        complete = jugement.complete
        with Session(self._engine) as session, session.begin():
            ligne = session.get_one(Adequation, adequation_id)
            ligne.etape = "terminee"
            ligne.terminee_le = self._horloge.maintenant().astimezone(UTC)
            ligne.champs = jugement.champs.model_dump(mode="json")
            ligne.eliminations = [asdict(e) for e in jugement.eliminations]
            ligne.etape_elimination = "texte_complet" if jugement.eliminations else None
            ligne.version_prompt = complete.version_prompt
            ligne.modele = complete.modele
            ligne.texte_complet = complete.texte_complet
            ligne.langue = complete.langue
            ligne.criteres = [c.model_dump(mode="json") for c in complete.criteres]
            ligne.verdict = complete.verdict
            ligne.condition = complete.condition
            ligne.synthese = complete.synthese
            ligne.score = complete.score
            ligne.drapeau_incoherence = complete.drapeau_incoherence
            ligne.citations_introuvables = [c.model_dump() for c in complete.citations_introuvables]
            ligne.alerte_immediate = jugement.alerte_immediate
            session.flush()
            return _lue(ligne)


def _criteres(
    sortie: SortieAdequation, champs: ChampsOffre, langue: Langue | None
) -> list[CritereApprecie]:
    """Les Critères pondérés : ceux du LLM, puis le contrat et la langue, notés par le code."""
    du_llm = [
        CritereApprecie(
            critere=nom,
            appreciation=jugement.appreciation,
            justification=jugement.justification,
            citations_offre=jugement.citations_offre,
            citations_fiches_projet=jugement.citations_fiches_projet,
        )
        for nom, jugement in sortie.criteres().items()
    ]
    contrat = CritereApprecie(
        critere="contrat",
        appreciation=noter_contrat(champs.contrat),
        justification=f"Contrat {champs.contrat or 'inconnu'}.",
    )
    langue_offre = CritereApprecie(
        critere="langue",
        appreciation=noter_langue(langue),
        justification=f"Offre en {langue or 'langue inconnue'} (détectée dans son texte).",
    )
    return [*du_llm, contrat, langue_offre]


def _citations_introuvables(
    criteres: list[CritereApprecie], texte_offre: str, fiches_projet: list[FicheProjet]
) -> list[CitationIntrouvable]:
    textes = {fiche.id: fiche.texte for fiche in fiches_projet}
    introuvables = [
        CitationIntrouvable(source="offre", extrait=extrait)
        for critere in criteres
        for extrait in citations_introuvables(critere.citations_offre, texte_offre)
    ]
    for critere in criteres:
        for citation in critere.citations_fiches_projet:
            texte = textes.get(citation.fiche_projet)
            if texte is None or citations_introuvables([citation.extrait], texte):
                introuvables.append(
                    CitationIntrouvable(source=citation.fiche_projet, extrait=citation.extrait)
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


def offres_evaluees() -> Select[tuple[int, datetime]]:
    """Chaque Offre qui a au moins une Adéquation terminée : `offre_id`, et `premiere_le`, la
    date de la première ; une ré-évaluation ne la change pas."""
    return (
        select(
            Adequation.offre_id.label("offre_id"),
            func.min(Adequation.evaluee_le).label("premiere_le"),
        )
        .where(Adequation.etape == "terminee")
        .group_by(Adequation.offre_id)
    )


def dernieres_adequations_terminees(
    session: Session, offre_ids: Collection[int]
) -> dict[int, AdequationLue]:
    """La plus récente Adéquation terminée de chacune de ces Offres (absente si aucune)."""
    lignes = session.scalars(
        select(Adequation)
        .where(Adequation.offre_id.in_(list(offre_ids)), Adequation.etape == "terminee")
        .order_by(Adequation.evaluee_le, Adequation.id)
    )
    return {ligne.offre_id: _lue(ligne) for ligne in lignes}  # la dernière l'emporte


def _lue(ligne: Adequation) -> AdequationLue:
    complete = None
    if ligne.version_prompt is not None:
        complete = AdequationComplete.model_validate(
            {
                "version_prompt": ligne.version_prompt,
                "modele": ligne.modele,
                "texte_complet": ligne.texte_complet,
                "langue": ligne.langue,
                "criteres": ligne.criteres,
                "verdict": ligne.verdict,
                "condition": ligne.condition,
                "synthese": ligne.synthese,
                "score": ligne.score,
                "drapeau_incoherence": ligne.drapeau_incoherence,
                "citations_introuvables": ligne.citations_introuvables,
            }
        )
    return AdequationLue(
        id=ligne.id,
        offre_id=ligne.offre_id,
        evaluee_le=en_utc(ligne.evaluee_le),
        etape=ligne.etape,
        version_prompt_pre_tri=ligne.version_prompt_pre_tri,
        modele_pre_tri=ligne.modele_pre_tri,
        estimation=ligne.estimation,
        champs=ChampsOffre.model_validate(ligne.champs),
        eliminations=_ELIMINATIONS.validate_python(ligne.eliminations),
        etape_elimination=ligne.etape_elimination,
        complete=complete,
        alerte_immediate=ligne.alerte_immediate,
        alerte_envoyee_le=en_utc(ligne.alerte_envoyee_le) if ligne.alerte_envoyee_le else None,
    )
