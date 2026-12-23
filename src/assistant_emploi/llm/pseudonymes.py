"""Pseudonymisation de ce qui part chez le fournisseur LLM (#120, ADR 0005).

Ce qui ne sert pas au jugement (le nom et le prénom du candidat, ses coordonnées, sa date de
naissance, sa nationalité, sa situation familiale, son âge) est remplacé par un jeton
(`[[PRENOM]]`, `[[EMAIL]]`, `[[NATIONALITE2]]` pour une deuxième valeur…) avant l'appel,
puis remis à sa vraie valeur dans ce que le modèle rend. Ce n'est pas une anonymisation : le
code garde la correspondance. Les écoles, les entreprises, les dates d'expérience et la ville
restent en clair, parce que le jugement en a besoin.

Usage :

    pseudonymes = Pseudonymes(DonneesPersonnelles.depuis(identite, profils=[profil_fr, profil_en]))
    masque = pseudonymes.masquer(prompt)
    texte = pseudonymes.demasquer(reponse)
    pseudonymes.jetons_restants(texte)  # ceux que le modèle a inventés ou abîmés

Une Offre n'est pas un Profil : on n'y cherche pas les valeurs du candidat (« fondée il y a
27 ans » reste), seul son recruteur y devient un jeton (voir `RequetePseudonymisee`). Le code
marque ce qu'il envoie : `en_clair` pour le texte d'une Offre, `page_capturee` pour une page
web entière (son bandeau peut nommer le candidat), `recruteurs_de` pour une Offre qui ne part
pas mais dont le recruteur doit être masqué ailleurs (la Passe de vérification). Hors de ces
passages, le remplacement est littéral.
"""

import asyncio
import json
import re
import unicodedata
from collections.abc import AsyncIterator, Callable, Iterable, Sequence
from contextlib import asynccontextmanager
from dataclasses import fields, is_dataclass, replace
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict
from pydantic_ai import RunContext
from pydantic_ai.messages import ModelMessage, ModelResponse
from pydantic_ai.models import Model, ModelRequestParameters, StreamedResponse
from pydantic_ai.models.wrapper import WrapperModel
from pydantic_ai.settings import ModelSettings

Categorie = Literal["NAISSANCE", "NATIONALITE", "SITUATION", "AGE"]

JETON_RESTANT = re.compile(r"\[\[\s*[A-Z]+\d*\s*\]\]")
"""Un jeton, même abîmé (`[[ NOM ]]`), qui reste dans un texte après le démasquage."""


class DonneeSensible(BaseModel):
    model_config = ConfigDict(frozen=True)

    categorie: Categorie
    valeur: str


class DonneesPersonnelles(BaseModel):
    """Les valeurs à ne jamais envoyer au fournisseur, en texte (pas en LaTeX)."""

    model_config = ConfigDict(frozen=True)

    prenom: str | None = None
    nom: str | None = None
    """Le nom de famille : le nom complet moins son premier mot."""
    email: str | None = None
    telephone: str | None = None
    linkedin: str | None = None
    """L'identifiant du profil, tel que `profil.tex` le garde."""
    github: str | None = None
    sensibles: list[DonneeSensible] = []

    @classmethod
    def depuis(
        cls, identite: "DonneesPersonnelles", *, profils: Iterable[str]
    ) -> "DonneesPersonnelles":
        """L'identité, avec les champs sensibles trouvés dans les `profils` (le contenu du CV)."""
        trouvees = {d for profil in profils for d in extraire_donnees_sensibles(_en_texte(profil))}
        sensibles = sorted({*identite.sensibles, *trouvees}, key=lambda d: (d.categorie, d.valeur))
        return identite.model_copy(update={"sensibles": sensibles})


_SEPARATEUR = r"[\s:}{\-–—]*"
_DATE = (
    r"\d{1,2}[/.\-]\d{1,2}[/.\-]\d{2,4}"
    r"|\d{1,2}(?:er)?\s+[A-Za-zéèûôÉ]+\.?\s+\d{4}"
    r"|[A-Za-z]+\.?\s+\d{1,2}(?:st|nd|rd|th)?,?\s+\d{4}"
)
_VALEUR = r"[^\n,;{}\\]*[^\s\n,;{}\\]"
_LIBELLES: Sequence[tuple[Categorie, re.Pattern[str]]] = [
    (
        "NAISSANCE",
        re.compile(
            rf"(?:date\s+de\s+naissance|date\s+of\s+birth|born(?:\s+on)?|n[ée]e?(?:\(e\))?\s+le)"
            rf"{_SEPARATEUR}(?P<valeur>{_DATE})",
            re.IGNORECASE,
        ),
    ),
    (
        "NATIONALITE",
        re.compile(
            rf"(?:nationalit[ée]|nationality|citizenship){_SEPARATEUR}(?P<valeur>{_VALEUR})",
            re.IGNORECASE,
        ),
    ),
    (
        "SITUATION",
        re.compile(
            rf"(?:situation\s+familiale|marital\s+status){_SEPARATEUR}(?P<valeur>{_VALEUR})",
            re.IGNORECASE,
        ),
    ),
    (
        "AGE",
        re.compile(
            rf"(?:\b[âa]ge\b){_SEPARATEUR}(?P<valeur>\d{{2}}\s*(?:ans|years(?:\s+old)?))"
            r"|\b(?P<anglais>\d{2}\s+years\s+old)\b",
            re.IGNORECASE,
        ),
    ),
]


def extraire_donnees_sensibles(texte: str) -> list[DonneeSensible]:
    """Les champs sensibles d'un Profil, repérés par leur libellé (« Date de naissance : »,
    « Nationality: »…)."""
    trouvees = []
    for categorie, motif in _LIBELLES:
        for trouvee in motif.finditer(texte):
            valeur = (trouvee.group("valeur") or trouvee.groupdict().get("anglais") or "").strip()
            if valeur and len(valeur) <= 40:
                trouvees.append(DonneeSensible(categorie=categorie, valeur=valeur))
    return trouvees


class Pseudonymes:
    """La correspondance entre les valeurs personnelles et leurs jetons."""

    def __init__(self, donnees: DonneesPersonnelles, *, avec_les_recruteurs: bool = True):
        """`avec_les_recruteurs` faux : les recruteurs des Offres partent aussi en clair. C'est
        le Socle sans pseudonymisation, qui ne fait que retirer les marques."""
        self._avec_les_recruteurs = avec_les_recruteurs
        self._valeurs: dict[str, str] = {}
        motifs: list[tuple[int, str]] = []

        def ajouter(categorie: str, valeur: str | None, motif: str | None) -> None:
            if not valeur or not valeur.strip() or motif is None:
                return
            jeton = _jeton_suivant(categorie, self._valeurs)
            self._valeurs[jeton] = valeur.strip()
            motifs.append((len(valeur), f"(?P<{jeton}>{motif})"))

        ajouter("EMAIL", donnees.email, _litteral(donnees.email))
        ajouter("LINKEDIN", donnees.linkedin, _litteral(donnees.linkedin))
        ajouter("GITHUB", donnees.github, _litteral(donnees.github))
        ajouter("TELEPHONE", donnees.telephone, _motif_telephone(donnees.telephone))
        for sensible in donnees.sensibles:
            ajouter(sensible.categorie, sensible.valeur, _litteral(sensible.valeur))
        ajouter("PRENOM", donnees.prenom, _motif_nom(donnees.prenom))
        ajouter("NOM", donnees.nom, _motif_nom(donnees.nom))
        motifs.sort(key=lambda m: -m[0])
        self._motif = re.compile("|".join(m for _, m in motifs)) if motifs else None
        self._jeton = _motif_des_jetons(self._valeurs)

    @property
    def vide(self) -> bool:
        """Ni candidat ni recruteur à masquer : rien ne revient à démasquer."""
        return self._motif is None and not self._avec_les_recruteurs

    @property
    def avec_les_recruteurs(self) -> bool:
        return self._avec_les_recruteurs

    def pour_une_requete(self) -> "RequetePseudonymisee":
        """La pseudonymisation d'une requête, qui retient le temps de la requête les
        recruteurs trouvés dans ses Offres."""
        return RequetePseudonymisee(self)

    def masquer(self, texte: str) -> str:
        """Le texte masqué comme dans une requête à lui seul (voir `RequetePseudonymisee`)."""
        return self.pour_une_requete().masquer(texte)

    def _masquer_le_candidat(self, texte: str) -> str:
        """Le texte dont chaque valeur personnelle du candidat est un jeton."""
        if self._motif is None:
            return texte
        return self._motif.sub(lambda m: f"[[{m.lastgroup}]]", texte)

    def demasquer(self, texte: str) -> str:
        return self._jeton.sub(lambda m: self._valeurs[m["jeton"]], texte)

    @staticmethod
    def jetons_restants(texte: str) -> list[str]:
        """Les jetons encore présents : inventés par le modèle, ou abîmés (`[[ NOM ]]`)."""
        return JETON_RESTANT.findall(texte)


_ACCENTS_LATEX = {"\u0301": "'", "\u0300": "`", "\u0302": "^", "\u0308": '"', "\u0303": "~"}
"""Les accents combinants et leur commande LaTeX (`\\'e`) ; la cédille est `\\c{c}`."""

_ESPACE = r"(?:\s|~|\\ )+"
"""Un espace, tel qu'il s'écrit en texte ou en LaTeX (`~`, `\\ `)."""


def _souple(valeur: str) -> str:
    """La valeur telle qu'elle s'écrit en texte ou en LaTeX : chaque lettre accentuée accepte
    sa commande (`é`, `\\'e`, `\\'{e}`, `{\\'e}`), chaque espace `~` ou `\\ `."""
    morceaux = []
    for caractere in valeur.strip():
        if caractere.isspace():
            if not morceaux or morceaux[-1] != _ESPACE:
                morceaux.append(_ESPACE)
            continue
        base, *combinants = unicodedata.normalize("NFD", caractere)
        if len(combinants) != 1:
            morceaux.append(re.escape(caractere))
            continue
        accent = combinants[0]
        if accent == "\u0327":
            commande = rf"\\c(?:\s+|\s*\{{){re.escape(base)}\}}?"
        elif accent in _ACCENTS_LATEX:
            commande = rf"\\{re.escape(_ACCENTS_LATEX[accent])}\s*\{{?{re.escape(base)}\}}?"
        else:
            morceaux.append(re.escape(caractere))
            continue
        morceaux.append(rf"(?:{re.escape(caractere)}|\{{?{commande}\}}?)")
    return "".join(morceaux)


def _litteral(valeur: str | None) -> str | None:
    """La valeur en mot entier, sans tenir compte de la casse, en texte comme en LaTeX."""
    if not valeur or not valeur.strip():
        return None
    return rf"(?<!\w)(?i:{_souple(valeur)})(?!\w)"


def _motif_nom(valeur: str | None) -> str | None:
    """Le nom tel quel ou en capitales, en mot entier : « Rose » masque Rose, pas la rose."""
    if not valeur or not valeur.strip():
        return None
    formes = sorted({valeur.strip(), valeur.strip().upper()}, key=len, reverse=True)
    return r"(?<!\w)(?:" + "|".join(_souple(f) for f in formes) + r")(?!\w)"


def _en_texte(latex: str) -> str:
    """Le texte d'un Profil en LaTeX, assez pour lire les libellés et leurs valeurs : accents
    en lettres, `~` en espace, `\\\\` en fin de ligne, sans commandes ni accolades."""
    texte = re.sub(
        r"\\c(?:\s+|\s*\{)([A-Za-z])\}?",
        lambda m: unicodedata.normalize("NFC", m[1] + "\u0327"),
        latex,
    )
    inverses = {v: k for k, v in _ACCENTS_LATEX.items()}
    texte = re.sub(
        r"\{?\\([`'^\"~])\s*\{?([A-Za-z])\}?\}?",
        lambda m: unicodedata.normalize("NFC", m[2] + inverses[m[1]]),
        texte,
    )
    texte = texte.replace("\\\\", "\n").replace("~", " ")
    return re.sub(r"\\[A-Za-z]+\*?|[{}]", " ", texte)


def _motif_telephone(valeur: str | None) -> str | None:
    """Les chiffres du numéro, séparés ou non (espaces, points, tirets), `+33` ou `0` en tête."""
    if not valeur:
        return None
    chiffres = re.sub(r"\D", "", valeur)
    if len(chiffres) < 6:
        return None
    if valeur.strip().startswith("+33"):
        chiffres = "0" + chiffres[2:]
    separateur = r"[\s.\-~]?"
    if chiffres.startswith("0"):
        tete = r"(?:\+33\s?(?:\(0\)\s?)?|0)"
        reste = separateur.join(chiffres[1:])
    else:
        tete = ""
        reste = separateur.join(chiffres)
    return rf"(?<!\d){tete}{reste}(?!\d)"


def _jeton_suivant(categorie: str, existants: Iterable[str]) -> str:
    """Le jeton d'une nouvelle valeur : `NATIONALITE`, puis `NATIONALITE2`…"""
    rang = sum(1 for j in existants if j.rstrip("0123456789") == categorie)
    return categorie if rang == 0 else f"{categorie}{rang + 1}"


def _motif_des_jetons(jetons: Iterable[str]) -> re.Pattern[str]:
    alternatives = "|".join(map(re.escape, jetons))
    return re.compile(rf"\[\[(?P<jeton>{alternatives})\]\]" if alternatives else r"(?!)")


class RequetePseudonymisee:
    """La pseudonymisation d'une requête.

    Une Offre n'est pas un Profil : dans le texte d'une Offre (`en_clair`), on ne cherche pas
    les valeurs du candidat, seul le recruteur devient un jeton : son nom (après un libellé,
    « Contact : », ou tiré de son adresse), son email, ses numéros. Partout ailleurs, le
    recruteur ainsi connu est masqué d'abord (une lettre « À l'attention de » le nomme), puis
    le candidat. Les recruteurs sont appris sur toute la requête avant tout masquage
    (`apprendre`), dans l'ordre où ils apparaissent : une requête de suite, qui renvoie le même
    historique, leur donne les mêmes jetons (`[[RECRUTEUR]]`, `[[RECRUTEUR2]]`)."""

    def __init__(self, pseudonymes: Pseudonymes):
        self._pseudonymes = pseudonymes
        self._recruteurs: dict[str, str] = {}
        """jeton → valeur, pour le démasquage."""
        self._jetons: dict[tuple[str, str], str] = {}
        """(catégorie, valeur) → jeton."""
        self._motif: re.Pattern[str] | None = None

    def apprendre(self, texte: str) -> str:
        """Retient les recruteurs des Offres du texte ; rend le texte inchangé."""
        if not self._pseudonymes.avec_les_recruteurs:
            return texte
        for passage in _PASSAGE_MARQUE.finditer(texte):
            for categorie, valeur in _recruteurs_de_l_offre(passage["texte"]):
                cle = (categorie, valeur)
                if cle not in self._jetons:
                    jeton = _jeton_suivant(categorie, self._recruteurs)
                    self._jetons[cle] = jeton
                    self._recruteurs[jeton] = valeur
                    self._motif = None
        return texte

    def masquer(self, texte: str) -> str:
        self.apprendre(texte)
        morceaux, debut = [], 0
        for passage in _PASSAGE_MARQUE.finditer(texte):
            morceaux.append(self._hors_offre(texte[debut : passage.start()]))
            if passage["marque"] == DEBUT_EN_CLAIR:
                morceaux.append(self._sans_recruteur(_sans_marques(passage["texte"])))
            elif passage["marque"] == DEBUT_PAGE:
                morceaux.append(self._hors_offre(passage["texte"]))
            debut = passage.end()
        morceaux.append(self._hors_offre(texte[debut:]))
        return "".join(morceaux)

    def demasquer(self, texte: str) -> str:
        texte = self._pseudonymes.demasquer(texte)
        if not self._recruteurs:
            return texte
        return _motif_des_jetons(self._recruteurs).sub(
            lambda m: self._recruteurs[m["jeton"]], texte
        )

    def _hors_offre(self, texte: str) -> str:
        texte = self._sans_recruteur(_sans_marques(texte))
        return self._pseudonymes._masquer_le_candidat(texte)

    def _sans_recruteur(self, texte: str) -> str:
        if not self._jetons:
            return texte
        if self._motif is None:
            valeurs = sorted(self._jetons, key=lambda c: -len(c[1]))
            self._motif = re.compile(
                "|".join(
                    rf"(?P<{self._jetons[cle]}>(?<!\w)(?i:{_motif_souple(cle[1])})(?!\w))"
                    for cle in valeurs
                )
            )
        return self._motif.sub(lambda m: f"[[{m.lastgroup}]]", texte)


def _motif_souple(valeur: str) -> str:
    """La valeur, espaces et séparateurs de numéro compris en souplesse."""
    if NUMERO.fullmatch(valeur):
        return r"[\s.\-]?".join(map(re.escape, re.sub(r"[\s.\-]", "", valeur)))
    return r"\s+".join(map(re.escape, valeur.split()))


def _recruteurs_de_l_offre(offre: str) -> list[tuple[str, str]]:
    """Les (catégorie, valeur) du recruteur d'une Offre, dans l'ordre où ils apparaissent."""
    trouves: list[tuple[int, int, str, str]] = []
    for m in _NOM_APRES_LIBELLE.finditer(offre):
        trouves.append((m.start("nom"), 1, "RECRUTEUR", " ".join(m["nom"].split())))
    for m in _EMAIL.finditer(offre):
        trouves.append((m.start(), 0, "CONTACT", m[0]))
        for nom in noms_de_l_adresse(m[0]):
            # Le nom à sa première apparition dans l'Offre, sinon à celle de l'adresse.
            vu = re.search(rf"(?<!\w)(?i:{_motif_souple(nom)})(?!\w)", offre)
            trouves.append((vu.start() if vu else m.start(), 1, "RECRUTEUR", nom))
    for m in NUMERO.finditer(offre):
        trouves.append((m.start(), 2, "NUMERO", m[0]))
    return [(categorie, valeur) for _, _, categorie, valeur in sorted(trouves)]


LOCAUX_GENERIQUES = frozenset(
    {
        "candidat", "candidature", "candidatures", "careers", "carrieres", "carriere", "contact",
        "emploi", "equipe", "hello", "hr", "info", "jobs", "mail", "noreply", "notification",
        "notifications", "paie", "people", "recrutement", "recruiting", "recruitment", "rh",
        "talent", "talents", "team", "cabinet", "reply", "no", "ne", "pas", "repondre", "service",
    }
)  # fmt: skip
"""Les morceaux d'une partie locale d'adresse qui ne sont pas un nom de personne."""

NUMERO = re.compile(
    r"(?<![\w+])(?:\+\d{2}\s?(?:\(0\)\s?)?\d|0\d)(?:[\s.\-]?\d{2}){4}(?!\d)"
    r"|(?<![\w+])\+\d{1,3}(?:[\s.\-]?\d){8,12}(?!\d)"
)
"""Un numéro de téléphone, français ou international."""

_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")

_NOM_PROPRE = r"[A-ZÀ-Ý][a-zà-ÿ'\-]+(?:[ \t]+(?:[A-ZÀ-Ý][a-zà-ÿ'\-]+|[A-ZÀ-Ý]{2,})){1,2}"
_NOM_APRES_LIBELLE = re.compile(
    r"(?i:contact(?:\s+rh)?|votre\s+contact|recruteu(?:r|se)|recruiter|interlocut(?:eur|rice)"
    r"|charg[ée]e?\s+de\s+recrutement|responsable\s+(?:du\s+)?recrutement|hiring\s+manager"
    r"|talent\s+acquisition(?:\s+(?:partner|specialist|manager))?|contact\s+person"
    r"|reach\s+out\s+to)"
    rf"\s*[:\-–]?\s*(?P<nom>{_NOM_PROPRE})"
)
"""Le nom d'une personne après le libellé qui la présente (« Contact : Julie Morel »)."""


def noms_de_l_adresse(adresse: str) -> list[str]:
    """Le nom que dit la partie locale d'une adresse (`julie.morel@…` : « Julie Morel ») ; rien
    pour une adresse générique (`rh@…`) ou qui reprend le domaine."""
    local, arobase, domaine = adresse.rpartition("@")
    if not arobase:
        local, domaine = adresse, ""
    morceaux_du_domaine = {m for m in re.split(r"[.\-]", domaine.lower()) if m}
    morceaux = [
        m
        for m in re.split(r"[._\-+\d]+", local.lower())
        if len(m) >= 3 and m not in LOCAUX_GENERIQUES and m not in morceaux_du_domaine
    ]
    return [" ".join(m.capitalize() for m in morceaux)] if morceaux else []


DEBUT_EN_CLAIR, DEBUT_PAGE, DEBUT_TU = "\ue000", "\ue002", "\ue004"
FIN = "\ue001"
_MARQUES = (DEBUT_EN_CLAIR, DEBUT_PAGE, DEBUT_TU, FIN)
_PASSAGE_MARQUE = re.compile(
    f"(?P<marque>[{DEBUT_EN_CLAIR}{DEBUT_PAGE}{DEBUT_TU}])(?P<texte>[^{FIN}]*?){FIN}"
)


def _sans_marques(texte: str) -> str:
    for marque in _MARQUES:
        texte = texte.replace(marque, "")
    return texte


def en_clair(texte: str) -> str:
    """Le texte d'une Offre : une Offre n'est pas un Profil, on n'y cherche pas les valeurs du
    candidat ; seul le recruteur y devient un jeton (`RequetePseudonymisee`). Le Socle LLM
    retire les marques avant l'envoi, qu'il pseudonymise ou non ; une marque glissée dans le
    texte est retirée d'abord."""
    return f"{DEBUT_EN_CLAIR}{_sans_marques(texte)}{FIN}"


def page_capturee(texte: str) -> str:
    """Une page web entière, dont l'Offre est à extraire : son recruteur est masqué comme dans
    une Offre, et le candidat comme ailleurs (le bandeau d'une page connectée le nomme)."""
    return f"{DEBUT_PAGE}{_sans_marques(texte)}{FIN}"


def recruteurs_de(texte: str) -> str:
    """Une Offre qui ne part pas : le Socle LLM y apprend le recruteur, pour le masquer dans le
    reste de la requête (une lettre relue qui le nomme), puis la retire du message."""
    return f"{DEBUT_TU}{_sans_marques(texte)}{FIN}"


SourcePseudonymes = Callable[[], Pseudonymes]
"""Les Pseudonymes du moment, relus à chaque requête (le Dépôt peut changer)."""


class ModelePseudonymise(WrapperModel):
    """Le modèle enveloppé ne reçoit que des jetons, et rend les vraies valeurs.

    Tout ce qui part est masqué : instructions, messages (dont les retours d'outils et les
    réponses passées, renvoyées en historique), définitions des outils et de la sortie. Ce qui
    revient est démasqué avant que l'agent ne s'en serve : les arguments d'un appel d'outil
    (une lettre écrite par `ecrire_lettre` porte le vrai nom), le texte et la sortie.
    Dans les passages `en_clair`, seul le recruteur est masqué. Le streaming n'est permis que
    sans valeur à masquer (rien à démasquer dans le flux) : aucun agent pseudonymisé ne s'en
    sert.
    """

    def __init__(self, modele: Model, pseudonymes: SourcePseudonymes):
        super().__init__(modele)
        self._pseudonymes = pseudonymes

    async def request(
        self,
        messages: list[ModelMessage],
        model_settings: ModelSettings | None,
        model_request_parameters: ModelRequestParameters,
    ) -> ModelResponse:
        requete = (await asyncio.to_thread(self._pseudonymes)).pour_une_requete()
        _transformer(messages, requete.apprendre)
        _transformer(model_request_parameters, requete.apprendre)
        reponse = await super().request(
            _transformer(messages, requete.masquer),
            model_settings,
            _transformer(model_request_parameters, requete.masquer),
        )
        return replace(reponse, parts=_transformer(reponse.parts, requete.demasquer))

    @asynccontextmanager
    async def request_stream(
        self,
        messages: list[ModelMessage],
        model_settings: ModelSettings | None,
        model_request_parameters: ModelRequestParameters,
        run_context: RunContext[Any] | None = None,
    ) -> AsyncIterator[StreamedResponse]:
        pseudonymes = await asyncio.to_thread(self._pseudonymes)
        if not pseudonymes.vide:
            raise NotImplementedError("le streaming n'est pas pseudonymisé")
        requete = pseudonymes.pour_une_requete()
        _transformer(messages, requete.apprendre)
        async with super().request_stream(
            _transformer(messages, requete.masquer),
            model_settings,
            _transformer(model_request_parameters, requete.masquer),
            run_context,
        ) as flux:
            yield flux


_CHAMPS_INTACTS = frozenset(
    {"tool_name", "tool_call_id", "part_kind", "kind", "name", "id", "run_id", "conversation_id"}
)
"""Les identifiants, jamais transformés : l'agent rapproche par eux un appel de son retour."""


def _transformer(valeur: Any, f: Callable[[str], str]) -> Any:
    """La valeur dont chaque texte est passé par `f` ; la même instance si rien ne change."""
    if isinstance(valeur, str):
        return f(valeur)
    if isinstance(valeur, list | tuple):
        nouvelles = type(valeur)(_transformer(v, f) for v in valeur)
        change = any(n is not v for n, v in zip(nouvelles, valeur, strict=True))
        return nouvelles if change else valeur
    if isinstance(valeur, dict):
        nouvelles = {k: _transformer(v, f) for k, v in valeur.items()}
        return nouvelles if any(nouvelles[k] is not v for k, v in valeur.items()) else valeur
    if isinstance(valeur, BaseModel):
        avant = valeur.model_dump(mode="json")
        apres = _transformer(avant, f)
        if apres is avant:
            return valeur
        try:
            return type(valeur).model_validate(apres)
        except ValueError:  # un texte transformé que le schéma refuse : la forme JSON
            return apres
    if is_dataclass(valeur) and not isinstance(valeur, type):
        changes = {}
        for champ in fields(valeur):
            if champ.name in _CHAMPS_INTACTS or not champ.init:
                continue
            actuel = getattr(valeur, champ.name)
            nouveau = _arguments(actuel, f) if champ.name == "args" else _transformer(actuel, f)
            if nouveau is not actuel:
                changes[champ.name] = nouveau
        return replace(valeur, **changes) if changes else valeur
    return valeur


def _arguments(args: Any, f: Callable[[str], str]) -> Any:
    """Les arguments d'un appel d'outil, en JSON texte ou en dictionnaire : le JSON est relu
    puis réécrit, pour qu'une vraie valeur (guillemets, antislash) reste du JSON valide."""
    if not isinstance(args, str):
        return _transformer(args, f)
    try:
        lus = json.loads(args)
    except ValueError:
        return f(args)
    transformes = _transformer(lus, f)
    return args if transformes is lus else json.dumps(transformes, ensure_ascii=False)
