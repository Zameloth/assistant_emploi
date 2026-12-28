from pathlib import Path

import yaml

RACINE = Path(__file__).resolve().parents[2]


def _yaml(chemin: str) -> dict:
    return yaml.safe_load((RACINE / chemin).read_text(encoding="utf-8"))


def test_pre_commit_lance_le_hook_de_liste_interdite_et_gitleaks():
    depots = _yaml(".pre-commit-config.yaml")["repos"]

    locaux = [h for d in depots if d["repo"] == "local" for h in d["hooks"]]
    hook = next(h for h in locaux if "assistant_emploi.anti_fuite.hook" in h["entry"])
    assert hook["pass_filenames"] is False
    assert hook["always_run"] is True

    gitleaks = [d for d in depots if "gitleaks" in d["repo"]]
    assert gitleaks
    assert gitleaks[0]["rev"].startswith("v")
    assert {h["id"] for h in gitleaks[0]["hooks"]} == {"gitleaks"}


def test_aucun_hook_n_ecarte_de_fichiers():
    """Les hooks lisent tout le diff, donc `extension/` comme le reste."""
    config = _yaml(".pre-commit-config.yaml")

    filtres = {"files", "exclude", "types", "types_or", "exclude_types"}
    assert not filtres & config.keys()
    assert not any(filtres & hook.keys() for d in config["repos"] for hook in d["hooks"])


def test_la_signature_amo_est_sautee_sans_secrets_et_reservee_aux_tags():
    jobs = _yaml(".github/workflows/extension.yml")["jobs"]

    signature = jobs["signature"]
    assert signature["needs"] == "verifications"
    assert "startsWith(github.ref, 'refs/tags/extension-v')" in signature["if"]
    assert "needs.verifications.outputs.amo == 'true'" in signature["if"]
    presence = next(e for e in jobs["verifications"]["steps"] if e.get("id") == "amo")
    assert jobs["verifications"]["outputs"]["amo"] == "${{ steps.amo.outputs.present }}"
    assert set(presence["env"].values()) == {
        "${{ secrets.AMO_JWT_ISSUER }}",
        "${{ secrets.AMO_JWT_SECRET }}",
    }


def test_la_release_de_l_extension_ne_part_qu_apres_la_signature():
    config = _yaml(".github/workflows/extension.yml")

    publication = config["jobs"]["publication"]
    assert publication["needs"] == "signature"
    assert "if" not in publication  # un `if` pourrait la lancer après une signature sautée
    assert config["permissions"] == {"contents": "read"}
    ecrivains = [n for n, j in config["jobs"].items() if "write" in str(j.get("permissions"))]
    assert ecrivains == ["publication"]


def test_gitleaks_tourne_en_ci_sur_tout_lhistorique():
    jobs = _yaml(".github/workflows/ci.yml")["jobs"]

    etapes = [e for job in jobs.values() for e in job["steps"]]
    assert any("gitleaks" in e.get("uses", "") for e in etapes)
    checkout = next(
        e
        for job in jobs.values()
        if any("gitleaks" in s.get("uses", "") for s in job["steps"])
        for e in job["steps"]
        if "actions/checkout" in e.get("uses", "")
    )
    assert checkout["with"]["fetch-depth"] == 0


def test_la_procedure_dinstallation_est_documentee():
    readme = (RACINE / "README.md").read_text(encoding="utf-8")

    assert "pre-commit install" in readme
    assert "DEPOT_EMPLOI_PATH" in readme
