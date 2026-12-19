"""Les règles du robots.txt d'un hôte, lues comme le RFC 9309.

Le groupe qui nomme notre agent (casse ignorée) remplace celui de `*` ; plusieurs groupes au même
agent sont fusionnés. Pour un chemin, le motif `Allow` ou `Disallow` le plus long qui s'applique
l'emporte, `Allow` à égalité ; `*` vaut toute suite de caractères, `$` ancre la fin du chemin
(requête comprise). Les chemins sont comparés décodés (`%C3%A9` vaut `é`). `Crawl-delay`, hors du
RFC mais demandé par certains sites, est gardé pour espacer les requêtes.

Ce module ne lit que du texte : la récupération et le cache sont dans `politesse`.
"""

import contextlib
import re
from dataclasses import dataclass, field
from urllib.parse import unquote


@dataclass(frozen=True)
class _Regle:
    autorise: bool
    motif: str

    def s_applique(self, chemin: str) -> bool:
        return _compiler(self.motif).match(chemin) is not None


def _compiler(motif: str) -> re.Pattern[str]:
    ancre = motif.endswith("$")
    corps = motif[:-1] if ancre else motif
    expression = ".*".join(re.escape(morceau) for morceau in corps.split("*"))
    return re.compile(expression + ("$" if ancre else ""), re.DOTALL)


@dataclass(frozen=True)
class ReglesRobots:
    regles: tuple[_Regle, ...] = field(default=())
    crawl_delay: float | None = None
    """Le délai minimal entre deux requêtes demandé par l'hôte, en secondes."""

    @classmethod
    def tout_permettre(cls) -> "ReglesRobots":
        """Le robots.txt est absent (4xx) : tout est permis (RFC 9309, § 2.3.1.3)."""
        return cls()

    @classmethod
    def tout_interdire(cls) -> "ReglesRobots":
        """Le robots.txt est injoignable (5xx, réseau) : tout est interdit (§ 2.3.1.4)."""
        return cls(regles=(_Regle(autorise=False, motif="/"),))

    @classmethod
    def lire(cls, texte: str, agent: str) -> "ReglesRobots":
        """Les règles qui valent pour `agent` (le jeton produit de notre User-Agent)."""
        groupes: list[tuple[list[str], list[_Regle], list[float]]] = []
        agents_en_cours: list[str] | None = None  # les `User-agent` du groupe en cours de lecture
        for ligne in texte.splitlines():
            ligne = ligne.split("#", 1)[0].strip()
            if ":" not in ligne:
                continue
            cle, valeur = (morceau.strip() for morceau in ligne.split(":", 1))
            cle = cle.lower()
            if cle == "user-agent":
                if agents_en_cours is None:
                    agents_en_cours = []
                    groupes.append((agents_en_cours, [], []))
                agents_en_cours.append(valeur.lower())
                continue
            if not groupes:
                continue  # une règle avant tout `User-agent` n'appartient à aucun groupe
            agents_en_cours = None
            _, regles, delais = groupes[-1]
            if cle in {"allow", "disallow"} and valeur:  # `Disallow:` vide n'interdit rien
                regles.append(_Regle(autorise=cle == "allow", motif=_decoder(valeur)))
            elif cle == "crawl-delay":
                with contextlib.suppress(ValueError):
                    delais.append(float(valeur))
        agent = agent.lower()
        retenus = [g for g in groupes if agent in g[0]] or [g for g in groupes if "*" in g[0]]
        regles = tuple(r for _, rs, _ in retenus for r in rs)
        delais = [d for _, _, ds in retenus for d in ds]
        return cls(regles=regles, crawl_delay=max(delais) if delais else None)

    def autorise(self, chemin: str) -> bool:
        """Vrai si l'hôte permet de demander `chemin` (avec sa requête : `/api/jobs?page=2`)."""
        chemin = _decoder(chemin or "/")
        applicables = [r for r in self.regles if r.s_applique(chemin)]
        if not applicables:
            return True
        meilleure = max(applicables, key=lambda r: (len(r.motif), r.autorise))
        return meilleure.autorise


def _decoder(chemin: str) -> str:
    return unquote(chemin)
