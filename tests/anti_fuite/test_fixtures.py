import base64
from pathlib import Path

import pytest

from assistant_emploi.anti_fuite.fixtures import DOSSIERS_GENERES, scan_fixtures

RACINE = Path(__file__).resolve().parents[2]


def _ecrire(dossier, contenu, nom="alerte.eml"):
    (dossier / nom).write_text(contenu, encoding="utf-8")


def test_fixtures_du_depot_sont_propres():
    assert scan_fixtures(RACINE / "tests" / "fixtures") == []


def test_l_extension_est_propre():
    dossier = RACINE / "extension"

    assert (dossier / "package.json").is_file()
    assert scan_fixtures(dossier, ignores=DOSSIERS_GENERES) == []


def test_ignore_les_dossiers_generes_mais_pas_les_autres(tmp_path):
    for dossier in ("node_modules/paquet", "src/node", ".output"):
        (tmp_path / dossier).mkdir(parents=True)
        _ecrire(tmp_path / dossier, "x@gmail.com\n", nom="a.ts")

    trouvailles = scan_fixtures(tmp_path, ignores=DOSSIERS_GENERES)

    assert [t.fichier for t in trouvailles] == ["src/node/a.ts"]


def test_dossier_absent_ou_vide_est_propre(tmp_path):
    assert scan_fixtures(tmp_path / "absent") == []
    assert scan_fixtures(tmp_path) == []


def test_refuse_un_email_hors_allowlist(tmp_path):
    _ecrire(tmp_path, "From: jeanne.dupont@gmail.com\n")

    trouvailles = scan_fixtures(tmp_path)

    assert [(t.fichier, t.numero_ligne, t.type_fuite) for t in trouvailles] == [
        ("alerte.eml", 1, "email")
    ]


def test_accepte_les_emails_de_lallowlist(tmp_path):
    _ecrire(tmp_path, "a@example.com b@persona.example c@alertes.welcometothejungle.com\n")
    _ecrire(tmp_path, "persona.example\nalertes.welcometothejungle.com\n", nom="allowlist.txt")

    assert scan_fixtures(tmp_path) == []


def test_refuse_un_telephone(tmp_path):
    for numero in ("06 12 34 56 78", "+33 6 12 34 56 78", "01.23.45.67.89", "0612345678"):
        _ecrire(tmp_path, f"Appelez-moi au {numero}\n")

        assert [t.type_fuite for t in scan_fixtures(tmp_path)] == ["téléphone"], numero


def test_ne_prend_pas_une_date_ou_un_identifiant_pour_un_telephone(tmp_path):
    _ecrire(tmp_path, "date: 2026-03-01 id: 4012345678123 version 1.2.3\n")

    assert scan_fixtures(tmp_path) == []


def test_refuse_un_parametre_durl_de_type_jeton(tmp_path):
    for url in (
        "https://x.example.com/job?id=3&token=abc123def456",
        "https://x.example.com/a?access_token=zzz",
        "https://x.example.com/a?utm=1&sig=0f3a9",
    ):
        _ecrire(tmp_path, f"Voir <{url}>\n")

        assert [t.type_fuite for t in scan_fixtures(tmp_path)] == ["jeton"], url


def test_accepte_un_jeton_masque_et_les_parametres_inoffensifs(tmp_path):
    _ecrire(tmp_path, "https://x.example.com/job?id=3&token=REDACTED&page=2\n")

    assert scan_fixtures(tmp_path) == []


def test_parcourt_les_sous_dossiers_et_ignore_les_binaires(tmp_path):
    (tmp_path / "emails").mkdir()
    _ecrire(tmp_path / "emails", "x@gmail.com\n", nom="a.txt")
    (tmp_path / "logo.png").write_bytes(b"\x89PNG\x00\xff\xfe a@gmail.com")

    assert [t.fichier for t in scan_fixtures(tmp_path)] == ["emails/a.txt"]


def _base64url(texte: str) -> str:
    return base64.urlsafe_b64encode(texte.encode()).decode().rstrip("=")


def _base64(texte: str) -> str:
    return base64.b64encode(texte.encode()).decode()


@pytest.mark.parametrize("encoder", [_base64url, _base64])
def test_refuse_un_email_code_en_base64_dans_un_lien(tmp_path, encoder):
    # Le dernier segment d'un lien de suivi HelloWork code l'adresse du destinataire.
    charge = encoder(
        "jeanne.dupont@gmail.com\U0001faa2https://www.hellowork.com/fr-fr/emplois/1.html"
    )
    _ecrire(tmp_path, f'<a href="https://emails.hellowork.com/clic/u/3/s/{charge}">Voir</a>\n')

    assert [(t.numero_ligne, t.type_fuite) for t in scan_fixtures(tmp_path)] == [(1, "email")]


def test_accepte_un_lien_qui_code_une_adresse_du_persona(tmp_path):
    charge = _base64url("camille.martin@example.com\U0001faa2https://www.hellowork.com/fr-fr/")
    _ecrire(tmp_path, f"https://emails.hellowork.com/clic/u/3/s/{charge}\n")

    assert scan_fixtures(tmp_path) == []
