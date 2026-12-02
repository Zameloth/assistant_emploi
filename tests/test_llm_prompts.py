import pytest

from assistant_emploi.llm import Prompt


def test_le_nom_et_la_version_viennent_du_nom_du_fichier(tmp_path):
    chemin = tmp_path / "pre_tri.v3.md"
    chemin.write_text("Applique les Attentes : $attentes")

    prompt = Prompt.charger(chemin)

    assert prompt.nom == "pre_tri"
    assert prompt.version == "v3"
    assert prompt.rendre(attentes="CDI en Île-de-France") == (
        "Applique les Attentes : CDI en Île-de-France"
    )


def test_une_variable_manquante_nomme_le_prompt_et_la_variable(tmp_path):
    chemin = tmp_path / "pre_tri.v1.md"
    chemin.write_text("Profil : $profil")

    with pytest.raises(KeyError, match="profil.*pre_tri v1"):
        Prompt.charger(chemin).rendre()
