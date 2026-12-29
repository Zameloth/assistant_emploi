"""La liste blanche d'écriture de l'extension (ADR 0006) et `reconnaitre_ats` désignent les mêmes
sites : l'extension n'écrit que là où l'app sait calculer un plan de pré-remplissage."""

import re
from pathlib import Path

from assistant_emploi.navigateur.pre_remplissage import _NOMS_REFUSES, ADAPTATEURS_PAR_HOTE

MODULE = Path(__file__).resolve().parents[1] / "extension" / "src" / "liste-blanche.ts"


def _hotes_de_l_extension() -> set[str]:
    texte = MODULE.read_text(encoding="utf-8")
    tableau = re.search(r"HOTES_LISTE_BLANCHE[^=]*= \[(.*?)\];", texte, re.DOTALL)
    assert tableau is not None
    return set(re.findall(r'"([^"]+)"', tableau[1]))


def test_la_liste_blanche_est_celle_des_adaptateurs():
    assert _hotes_de_l_extension() == set(ADAPTATEURS_PAR_HOTE)


def test_les_sites_refuses_sont_les_memes():
    texte = MODULE.read_text(encoding="utf-8")
    tableau = re.search(r"SITES_REFUSES[^=]*= \[(.*?)\];", texte, re.DOTALL)
    assert tableau is not None
    sites = re.findall(r"\)(\w+)\\\.\[a-z\.\]\+\$/, \"(\w+)\"", tableau[1])
    assert dict(sites) == _NOMS_REFUSES
