"""La liste blanche d'écriture de l'extension (ADR 0006) et `reconnaitre_ats` désignent les mêmes
sites : l'extension n'écrit que là où l'app sait calculer un plan de pré-remplissage."""

import re
from pathlib import Path

from assistant_emploi.navigateur.pre_remplissage import reconnaitre_ats

MODULE = Path(__file__).resolve().parents[1] / "extension" / "src" / "liste-blanche.ts"


def _hotes_de_l_extension() -> set[str]:
    texte = MODULE.read_text(encoding="utf-8")
    tableau = re.search(r"HOTES_LISTE_BLANCHE[^=]*= \[(.*?)\];", texte, re.DOTALL)
    assert tableau is not None
    return set(re.findall(r'"([^"]+)"', tableau[1]))


def test_chaque_hote_de_la_liste_blanche_a_un_adaptateur():
    hotes = _hotes_de_l_extension()

    assert hotes
    assert [h for h in hotes if reconnaitre_ats(f"https://{h}/pixelia/jobs/1") is None] == []


def test_chaque_domaine_greenhouse_reconnu_est_dans_la_liste_blanche():
    assert _hotes_de_l_extension() >= {
        "boards.greenhouse.io",
        "job-boards.greenhouse.io",
        "boards.eu.greenhouse.io",
        "job-boards.eu.greenhouse.io",
    }
