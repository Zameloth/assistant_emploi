import re
from dataclasses import dataclass
from pathlib import Path
from string import Template

_NOM_DE_FICHIER = re.compile(r"^(?P<nom>[a-z0-9_]+)\.(?P<version>v\d+)\.md$")


@dataclass(frozen=True)
class Prompt:
    """Template de prompt versionné dans le dépôt, sans aucune donnée personnelle (ADR 0004).

    Le fichier s'appelle `<nom>.v<N>.md` : le nom désigne la tâche, la version change à chaque
    modification du texte. Les données (Profil, Attentes…) sont injectées au rendu par des
    variables `$nom` ; `$$` donne un dollar littéral.
    """

    nom: str
    version: str
    template: str

    @classmethod
    def charger(cls, chemin: Path) -> "Prompt":
        correspondance = _NOM_DE_FICHIER.match(chemin.name)
        if correspondance is None:
            raise ValueError(f"Nom de prompt invalide : {chemin.name} (attendu : <nom>.v<N>.md)")
        return cls(
            nom=correspondance["nom"],
            version=correspondance["version"],
            template=chemin.read_text(encoding="utf-8"),
        )

    def rendre(self, **variables: str) -> str:
        try:
            return Template(self.template).substitute(variables)
        except KeyError as erreur:
            raise KeyError(
                f"Variable {erreur.args[0]} manquante pour le prompt {self.nom} {self.version}"
            ) from None
