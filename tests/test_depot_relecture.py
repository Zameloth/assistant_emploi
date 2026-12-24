"""Le Dépôt emploi au bout de la Relecture (#60) : « Marquer prête » copie les PDF dans le dossier
de la Candidature et commite le tout ; un abandon avant « prête » supprime les brouillons.

Testés en direct (adaptateur factice) et à travers l'API HTTP interne (client HTTP réel). Les PDF
compilés sont simulés : la compilation a ses propres tests (`test_depot_brouillons`).
"""

import datetime as dt
import shutil
import subprocess
from pathlib import Path

import pytest
from pydantic import ValidationError

from assistant_emploi.depot.factice import depot_factice
from assistant_emploi.depot.fichiers import Brouillons, OffreSuivie
from assistant_emploi.depot.port import (
    CANDIDATURES,
    Depot,
    EcritureRefusee,
    NouvelleCandidature,
    Transition,
)

RACINE = Path(__file__).resolve().parents[1]
PERSONA = RACINE / "tests" / "fixtures" / "persona"
JOUR = dt.date(2026, 12, 4)
PDF_CV = b"%PDF-1.5 cv"
PDF_LETTRE = b"%PDF-1.5 lettre"


@pytest.fixture(params=["factice", "http"])
def depot(request, tmp_path, client_depot_http) -> Depot:
    service = depot_factice(PERSONA, tmp_path / "depot")
    return service if request.param == "factice" else client_depot_http(service)


@pytest.fixture
def clone(tmp_path) -> Path:
    return tmp_path / "depot" / "clone"


def _candidature(depot: Depot, entreprise: str = "Pixelia") -> str:
    return depot.creer_candidature(
        NouvelleCandidature(
            offre=OffreSuivie(intitule="Ingénieur ML", entreprise=entreprise, source="LinkedIn"),
            date=JOUR,
        )
    )


def _brouillons_compiles(depot: Depot, clone: Path, dossier: str, *, pdf: bool = True) -> None:
    """Écrit les deux brouillons et pose à côté d'eux un PDF, comme une compilation réussie."""
    cv = depot.ecrire_variante_cv(
        dossier, langue="fr", contenu="fr_content", jobtitle="ML", cvaccroche="Accroche."
    )
    lettre = depot.ecrire_lettre(dossier, macros={"motivation": "Motivation."})
    if pdf:
        (clone / cv).with_suffix(".pdf").write_bytes(PDF_CV)
        (clone / lettre).with_suffix(".pdf").write_bytes(PDF_LETTRE)


def test_marquer_prete_copie_les_pdf_sous_les_noms_actuels_et_commite_le_tout(depot, clone):
    dossier = _candidature(depot)
    _brouillons_compiles(depot, clone, dossier)

    depot.marquer_prete(dossier, JOUR)

    suivi = depot.suivi(dossier)
    assert suivi.etat == "prete"
    assert suivi.evenements[-1].vers == "prete"
    suivis = depot.modifications_depuis(None).chemins
    candidature = f"{CANDIDATURES}/{dossier}"
    assert f"{candidature}/CV Camille Martin.pdf" in suivis
    assert f"{candidature}/Lettre de motivation Camille Martin.pdf" in suivis
    assert (clone / candidature / "CV Camille Martin.pdf").read_bytes() == PDF_CV
    assert (clone / candidature / "Lettre de motivation Camille Martin.pdf").read_bytes() == (
        PDF_LETTRE
    )
    # Les brouillons deviennent la Variante CV et la lettre validée de la Candidature.
    assert {"cv/cv_fr_pixelia.tex", "lettre_motivation/lettre_pixelia.tex"} <= set(suivis)
    dernier = _git(clone, "log", "-1", "--format=%s%n%H")
    assert dernier.splitlines()[0] == "Candidature Pixelia"
    fichiers_du_commit = _git(clone, "show", "--name-only", "--format=", "HEAD").splitlines()
    assert f"{candidature}/suivi.yaml" in fichiers_du_commit
    # « Le tout est commité » (#8) : les sources et leurs PDF compilés, comme dans le Dépôt.
    assert {
        "cv/cv_fr_pixelia.tex",
        "cv/cv_fr_pixelia.pdf",
        "lettre_motivation/lettre_pixelia.tex",
        "lettre_motivation/lettre_pixelia.pdf",
    } <= set(fichiers_du_commit)
    assert _git(clone, "status", "--porcelain", "--untracked-files=all") == ""


def test_a_prete_l_en_tete_des_sources_dit_leur_candidature_sans_les_dire_brouillons(depot, clone):
    dossier = _candidature(depot)
    _brouillons_compiles(depot, clone, dossier)

    depot.marquer_prete(dossier, JOUR)

    for source in ("cv/cv_fr_pixelia.tex", "lettre_motivation/lettre_pixelia.tex"):
        premiere = (clone / source).read_text().splitlines()[0]
        assert premiere == f"% Candidature {dossier}, prête le 2026-12-04."
    contexte = depot.contexte_redaction(_candidature(depot, "Nébuleuse"))
    lettre = next(
        lettre for lettre in contexte.lettres_validees if lettre.chemin.endswith("pixelia.tex")
    )
    variante = next(v for v in contexte.variantes_cv if v.chemin == "cv/cv_fr_pixelia.tex")
    assert (lettre.candidature, variante.candidature) == (dossier, dossier)


def _git(clone: Path, *arguments: str) -> str:
    # Une identité explicite : la CI n'en a pas de globale, et un commit l'exige.
    identite = ["-c", "user.name=Poste", "-c", "user.email=poste@example.com"]
    return subprocess.run(
        ["git", "-c", "core.quotePath=false", *identite, *arguments],
        cwd=clone,
        check=True,
        capture_output=True,
        text=True,
    ).stdout


def test_marquer_prete_sans_pdf_compile_est_refuse_et_ne_change_rien(depot, clone):
    dossier = _candidature(depot)
    _brouillons_compiles(depot, clone, dossier, pdf=False)

    with pytest.raises(EcritureRefusee, match="PDF"):
        depot.marquer_prete(dossier, JOUR)

    assert depot.suivi(dossier).etat == "en_preparation"
    assert depot.brouillons(dossier).cv is not None


def test_marquer_prete_hors_preparation_est_refuse(depot, clone):
    dossier = _candidature(depot)
    _brouillons_compiles(depot, clone, dossier)
    depot.appliquer_transition(dossier, Transition(vers="abandonnee", date=JOUR))

    with pytest.raises(EcritureRefusee):
        depot.marquer_prete(dossier, JOUR)


def test_un_abandon_avant_prete_supprime_les_brouillons_et_leurs_pdf(depot, clone):
    dossier = _candidature(depot)
    _brouillons_compiles(depot, clone, dossier)
    autre = _candidature(depot, entreprise="Nébuleuse")
    _brouillons_compiles(depot, clone, autre)

    depot.appliquer_transition(dossier, Transition(vers="abandonnee", date=JOUR))

    assert depot.suivi(dossier).etat == "abandonnee"
    assert depot.brouillons(dossier) == Brouillons()
    for fichier in ("cv/cv_fr_pixelia", "lettre_motivation/lettre_pixelia"):
        assert not (clone / f"{fichier}.tex").exists()
        assert not (clone / f"{fichier}.pdf").exists()
    # Les brouillons d'une autre Candidature restent.
    assert depot.brouillons(autre).cv.pdf is not None


def test_un_abandon_apres_prete_garde_la_variante_cv_et_la_lettre_commitees(depot, clone):
    dossier = _candidature(depot)
    _brouillons_compiles(depot, clone, dossier)
    depot.marquer_prete(dossier, JOUR)

    depot.appliquer_transition(dossier, Transition(vers="abandonnee", date=JOUR))

    assert (clone / "cv" / "cv_fr_pixelia.tex").exists()
    assert (clone / "lettre_motivation" / "lettre_pixelia.tex").exists()


def test_le_pdf_compile_d_un_brouillon_se_lit_pour_la_relecture(depot, clone):
    dossier = _candidature(depot)
    _brouillons_compiles(depot, clone, dossier)

    assert depot.pdf_brouillon(dossier, "cv") == PDF_CV
    assert depot.pdf_brouillon(dossier, "lettre") == PDF_LETTRE


def test_sans_pdf_compile_aucun_pdf_n_est_lu(depot, clone):
    dossier = _candidature(depot)
    _brouillons_compiles(depot, clone, dossier, pdf=False)

    assert depot.pdf_brouillon(dossier, "cv") is None
    assert depot.pdf_brouillon(_candidature(depot, "Nébuleuse"), "lettre") is None


def test_le_contexte_de_redaction_donne_les_variantes_cv_commitees_sans_les_brouillons(
    depot, clone
):
    dossier = _candidature(depot)
    _brouillons_compiles(depot, clone, dossier)

    variantes = {v.chemin: v.tex for v in depot.contexte_redaction(dossier).variantes_cv}

    assert set(variantes) == {"cv/cv_eng_ml.tex", "cv/cv_fr_data.tex", "cv/cv_fr_ml.tex"}
    assert variantes["cv/cv_fr_ml.tex"] == (PERSONA / "cv" / "cv_fr_ml.tex").read_text()


def test_une_modification_de_contenu_acceptee_est_commitee_sur_son_fichier(depot, clone):
    dossier = _candidature(depot)
    avant = (PERSONA / "cv" / "fr_content.tex").read_text()
    passage = avant.splitlines()[0]

    depot.appliquer_modification_de_contenu(
        dossier, fichier="cv/fr_content.tex", avant=passage, apres="% Passage réécrit"
    )

    assert (clone / "cv" / "fr_content.tex").read_text() == avant.replace(
        passage, "% Passage réécrit", 1
    )
    assert _git(clone, "status", "--porcelain", "--", "cv/fr_content.tex") == ""
    assert _git(clone, "log", "-1", "--format=%s").startswith("Candidature Pixelia : ")


CONTENU = "cv/fr_content.tex"


def _accepter(depot, dossier: str, avant: str, apres: str) -> str:
    commit = depot.appliquer_modification_de_contenu(
        dossier, fichier=CONTENU, avant=avant, apres=apres
    )
    assert commit
    return commit


def _inverser(depot, dossier: str, commit: str) -> str | None:
    return depot.inverser_modification_de_contenu(dossier, fichier=CONTENU, commit=commit)


def test_une_modification_acceptee_s_annule_par_un_nouveau_commit(depot, clone):
    dossier = _candidature(depot)
    avant = (PERSONA / "cv" / "fr_content.tex").read_text()
    commit = _accepter(depot, dossier, avant.splitlines()[0], "% Passage réécrit")
    assert commit == _git(clone, "rev-parse", "HEAD").strip()

    annulation = _inverser(depot, dossier, commit)

    assert (clone / CONTENU).read_text() == avant
    assert annulation == _git(clone, "rev-parse", "HEAD").strip()
    assert _git(clone, "rev-parse", "HEAD~1").strip() == commit
    assert _git(clone, "status", "--porcelain", "--", CONTENU) == ""
    assert "annulée" in _git(clone, "log", "-1", "--format=%s")


def test_l_annulation_vise_l_endroit_modifie_et_non_la_premiere_occurrence_du_texte(depot, clone):
    """`Docker` figure déjà dans la liste des compétences : seule la puce du stage a changé."""
    dossier = _candidature(depot)
    avant = (PERSONA / "cv" / "fr_content.tex").read_text()
    commit = _accepter(depot, dossier, "Docker, tâche planifiée", "Docker")

    _inverser(depot, dossier, commit)

    assert (clone / CONTENU).read_text() == avant


def test_une_suppression_s_annule(depot, clone):
    dossier = _candidature(depot)
    avant = (PERSONA / "cv" / "fr_content.tex").read_text()
    puce = "  \\item Français (natif), anglais (B2)\n"
    assert puce in avant
    commit = _accepter(depot, dossier, puce, "")
    assert puce not in (clone / CONTENU).read_text()

    _inverser(depot, dossier, commit)

    assert (clone / CONTENU).read_text() == avant


def test_une_annulation_deja_ecrite_se_reprend_sans_rien_changer(depot, clone):
    """`apres` ⊂ `avant` : une recherche de texte réécrirait « pytest, pytest »."""
    dossier = _candidature(depot)
    avant = (PERSONA / "cv" / "fr_content.tex").read_text()
    commit = _accepter(depot, dossier, "Docker, FastAPI, pytest", "Docker, FastAPI")
    annulation = _inverser(depot, dossier, commit)
    tete = _git(clone, "rev-parse", "HEAD")

    assert _inverser(depot, dossier, commit) == annulation

    assert _git(clone, "rev-parse", "HEAD") == tete
    assert f"Inverse: {commit}" in _git(clone, "log", "-1", "--format=%B")
    assert (clone / CONTENU).read_text() == avant


def test_une_annulation_s_inverse_de_nouveau_pour_reaccepter(depot, clone):
    dossier = _candidature(depot)
    texte = (PERSONA / "cv" / "fr_content.tex").read_text()
    accepte = _accepter(depot, dossier, "Docker, FastAPI", "Docker, FastAPI, pytest, Go")
    accepte_texte = (clone / CONTENU).read_text()
    annulation = _inverser(depot, dossier, accepte)
    assert (clone / CONTENU).read_text() == texte

    reacceptation = _inverser(depot, dossier, annulation)

    assert reacceptation and (clone / CONTENU).read_text() == accepte_texte


@pytest.mark.parametrize(
    "ensuite",
    [
        ("% Passage réécrit", "% Encore réécrit"),
        ("réécrit", "retouché"),
    ],
)
def test_une_modification_ne_s_annule_pas_si_le_fichier_a_change_depuis_au_meme_endroit(
    depot, clone, ensuite
):
    dossier = _candidature(depot)
    passage = (PERSONA / "cv" / "fr_content.tex").read_text().splitlines()[0]
    commit = _accepter(depot, dossier, passage, "% Passage réécrit")
    _accepter(depot, dossier, *ensuite)
    tete = _git(clone, "rev-parse", "HEAD")

    with pytest.raises(EcritureRefusee, match="a changé depuis"):
        _inverser(depot, dossier, commit)

    assert _git(clone, "rev-parse", "HEAD") == tete


def test_deux_modifications_qui_se_chevauchent_s_annulent_dans_l_ordre_ou_pas_du_tout(depot, clone):
    dossier = _candidature(depot)
    premiere = _accepter(depot, dossier, "Python, SQL", "Python, SQL, Go")
    seconde = _accepter(depot, dossier, "SQL, Go", "SQL, Go, Rust")
    modifie = (clone / CONTENU).read_text()

    with pytest.raises(EcritureRefusee, match="a changé depuis"):
        _inverser(depot, dossier, premiere)

    assert (clone / CONTENU).read_text() == modifie
    _inverser(depot, dossier, seconde)
    _inverser(depot, dossier, premiere)
    assert (clone / CONTENU).read_text() == (PERSONA / "cv" / "fr_content.tex").read_text()


def test_une_modification_voisine_sans_chevauchement_ne_gene_pas_l_annulation(depot, clone):
    dossier = _candidature(depot)
    premiere = _accepter(depot, dossier, "Python, SQL", "Python, SQL, Go")
    _accepter(depot, dossier, "Docker, FastAPI, pytest", "Docker, FastAPI, pytest, JAX")

    _inverser(depot, dossier, premiere)

    contenu = (clone / CONTENU).read_text()
    assert "Python, SQL\n" in contenu and "Python, SQL, Go" not in contenu
    assert "Docker, FastAPI, pytest, JAX" in contenu


def test_une_modification_sur_la_ligne_adjacente_est_un_vrai_conflit(depot, clone):
    dossier = _candidature(depot)
    lignes = (PERSONA / "cv" / "fr_content.tex").read_text().splitlines()
    haut, bas = lignes[5].strip(), lignes[6].strip()
    premiere = _accepter(depot, dossier, haut, haut + " et Go")
    _accepter(depot, dossier, bas, bas + " et Rust")
    tete = _git(clone, "rev-parse", "HEAD")

    with pytest.raises(EcritureRefusee, match="a changé depuis"):
        _inverser(depot, dossier, premiere)

    assert _git(clone, "rev-parse", "HEAD") == tete


def test_une_modification_defaite_par_un_autre_changement_ne_s_annule_pas_sans_rien_ecrire(
    depot, clone
):
    """Le texte d'avant est revenu par une autre modification : l'état du fichier ne prouve pas
    que celle-ci a été annulée."""
    dossier = _candidature(depot)
    premiere = _accepter(depot, dossier, "Python, SQL", "Python, SQL, Go")
    _accepter(depot, dossier, "Python, SQL, Go", "Python, SQL")
    tete = _git(clone, "rev-parse", "HEAD")

    with pytest.raises(EcritureRefusee, match="a changé depuis"):
        _inverser(depot, dossier, premiere)

    assert _git(clone, "rev-parse", "HEAD") == tete


def test_les_fins_de_ligne_du_fichier_sont_gardees(depot, clone):
    dossier = _candidature(depot)
    original = (clone / CONTENU).read_bytes().replace(b"\n", b"\r\n")
    (clone / CONTENU).write_bytes(original)
    _git(clone, "commit", "--all", "--message", "Fins de ligne CRLF")
    commit = _accepter(depot, dossier, "Python, SQL", "Python, SQL, Go")
    assert b"\r\n" in (clone / CONTENU).read_bytes()

    _inverser(depot, dossier, commit)

    assert (clone / CONTENU).read_bytes() == original


@pytest.mark.parametrize("commit", ["--output=injection.txt", "HEAD", "zz"])
def test_un_commit_qui_n_est_pas_un_sha_est_refuse(depot, clone, commit):
    dossier = _candidature(depot)

    with pytest.raises((EcritureRefusee, ValidationError)):
        _inverser(depot, dossier, commit)

    assert not (clone / "injection.txt").exists()


def test_un_commit_inconnu_ne_s_annule_pas(depot, clone):
    dossier = _candidature(depot)
    tete = _git(clone, "rev-parse", "HEAD")

    with pytest.raises(EcritureRefusee, match="introuvable"):
        _inverser(depot, dossier, "0" * 40)

    assert _git(clone, "rev-parse", "HEAD") == tete


def test_une_modification_deja_appliquee_se_reapplique_sans_rien_changer(depot, clone):
    dossier = _candidature(depot)
    passage = (PERSONA / "cv" / "fr_content.tex").read_text().splitlines()[0]
    modification = {"fichier": "cv/fr_content.tex", "avant": passage, "apres": "% Réécrit"}
    depot.appliquer_modification_de_contenu(dossier, **modification)
    tete = _git(clone, "rev-parse", "HEAD")

    depot.appliquer_modification_de_contenu(dossier, **modification)

    assert _git(clone, "rev-parse", "HEAD") == tete
    assert (clone / "cv" / "fr_content.tex").read_text().startswith("% Réécrit")


def test_hors_preparation_aucun_brouillon_ni_fichier_de_contenu_ne_s_ecrit(depot, clone):
    dossier = _candidature(depot)
    depot.appliquer_transition(dossier, Transition(vers="abandonnee", date=JOUR))
    passage = (PERSONA / "cv" / "fr_content.tex").read_text().splitlines()[0]

    # Une génération encore en cours dans le worker ne réécrit pas les brouillons supprimés.
    with pytest.raises(EcritureRefusee, match="en préparation"):
        depot.ecrire_variante_cv(
            dossier, langue="fr", contenu="fr_content", jobtitle="ML", cvaccroche="A."
        )
    with pytest.raises(EcritureRefusee, match="en préparation"):
        depot.ecrire_lettre(dossier, macros={"motivation": "M."})
    with pytest.raises(EcritureRefusee, match="en préparation"):
        depot.appliquer_modification_de_contenu(
            dossier, fichier="cv/fr_content.tex", avant=passage, apres="x"
        )
    assert depot.brouillons(dossier) == Brouillons()


@pytest.mark.parametrize(
    ("fichier", "avant"),
    [
        ("cv/fr_content.tex", "un passage qui n'y est pas"),
        ("cv/cv_main.tex", "\\documentclass"),
        ("../attentes.yaml", "criteres"),
    ],
)
def test_une_modification_hors_d_un_fichier_de_contenu_ou_introuvable_est_refusee(
    depot, fichier, avant
):
    dossier = _candidature(depot)

    with pytest.raises(EcritureRefusee):
        depot.appliquer_modification_de_contenu(
            dossier, fichier=fichier, avant=avant, apres="% Un passage absent du fichier"
        )


def test_l_abandon_lit_l_etat_apres_avoir_tire_le_depot(depot, clone, tmp_path):
    """L'utilisateur a passé la Candidature à « prête » depuis son poste : l'abandon qui suit ne la
    voit pas « en préparation », et ne supprime rien."""
    dossier = _candidature(depot)
    _brouillons_compiles(depot, clone, dossier)
    poste = tmp_path / "poste"
    subprocess.run(
        ["git", "clone", "-q", str(tmp_path / "depot" / "distant.git"), str(poste)], check=True
    )
    suivi = poste / CANDIDATURES / dossier / "suivi.yaml"
    suivi.write_text(suivi.read_text().replace("etat: en_preparation", "etat: prete", 1))
    _git(poste, "-c", "user.name=T", "-c", "user.email=t@example.com", "commit", "-qam", "prête")
    _git(poste, "push", "-q")

    depot.appliquer_transition(dossier, Transition(vers="abandonnee", date=JOUR))

    assert (clone / "cv" / "cv_fr_pixelia.tex").exists()


# --- Interdits stylistiques (#61) : la proposition d'un Tour de relecture, acceptée ---

INTERDIT = "« je suis convaincue que » en ouverture de phrase"


def test_un_interdit_stylistique_accepte_est_commite_a_la_fin_de_sa_section_du_claude_md(
    depot, clone
):
    avant = (PERSONA / "CLAUDE.md").read_text()

    assert depot.ajouter_interdit_stylistique(INTERDIT)

    assert (clone / "CLAUDE.md").read_text() == avant.rstrip("\n") + f"\n- {INTERDIT}\n"
    assert _git(clone, "status", "--porcelain", "--", "CLAUDE.md") == ""
    assert _git(clone, "log", "-1", "--format=%s").startswith("CLAUDE.md : interdit stylistique")


def test_un_interdit_stylistique_deja_present_ne_fait_aucun_commit(depot, clone):
    depot.ajouter_interdit_stylistique(INTERDIT)
    tete = _git(clone, "rev-parse", "HEAD")

    assert not depot.ajouter_interdit_stylistique(f"  {INTERDIT} ")

    assert _git(clone, "rev-parse", "HEAD") == tete


def test_l_interdit_va_dans_une_sous_section_suivie_d_une_autre_section(tmp_path):
    persona = tmp_path / "persona"
    shutil.copytree(PERSONA, persona)
    claude_md = persona / "CLAUDE.md"
    texte = claude_md.read_text().replace("## Interdits stylistiques", "### Interdits stylistiques")
    claude_md.write_text(texte + "\n### Corps fixe\n\nUn paragraphe.\n")
    depot = depot_factice(persona, tmp_path / "depot")

    depot.ajouter_interdit_stylistique(INTERDIT)

    ecrit = (tmp_path / "depot" / "clone" / "CLAUDE.md").read_text()
    assert f"lettre\n- {INTERDIT}\n\n### Corps fixe\n" in ecrit


def test_sans_section_d_interdits_stylistiques_elle_est_creee_a_la_fin(tmp_path):
    persona = tmp_path / "persona"
    shutil.copytree(PERSONA, persona)
    claude_md = persona / "CLAUDE.md"
    claude_md.write_text(claude_md.read_text().split("## Interdits stylistiques")[0])
    depot = depot_factice(persona, tmp_path / "depot")

    depot.ajouter_interdit_stylistique(INTERDIT)

    ecrit = (tmp_path / "depot" / "clone" / "CLAUDE.md").read_text()
    assert ecrit.endswith(f"\n\n## Interdits stylistiques\n\n- {INTERDIT}\n")


@pytest.mark.parametrize("interdit", ["", "   "])
def test_un_interdit_stylistique_vide_est_refuse(depot, clone, interdit):
    tete = _git(clone, "rev-parse", "HEAD")

    with pytest.raises((EcritureRefusee, ValueError)):
        depot.ajouter_interdit_stylistique(interdit)

    assert _git(clone, "rev-parse", "HEAD") == tete


def test_un_titre_dans_un_bloc_de_code_ne_coupe_pas_la_section(tmp_path):
    persona = tmp_path / "persona"
    shutil.copytree(PERSONA, persona)
    claude_md = persona / "CLAUDE.md"
    claude_md.write_text(claude_md.read_text() + "\n```\n# un commentaire\n```\n- une puce\n")
    depot = depot_factice(persona, tmp_path / "depot")

    depot.ajouter_interdit_stylistique(INTERDIT)

    ecrit = (tmp_path / "depot" / "clone" / "CLAUDE.md").read_text()
    assert ecrit.endswith(f"- une puce\n- {INTERDIT}\n")


FICHE = "assistant_recherche_documentaire"
FAIT = "Le jeu d'évaluation compte aussi 20 questions pièges"


def test_un_fait_nouveau_confirme_est_commite_dans_une_section_a_la_fin_de_la_fiche_projet(
    depot, clone
):
    avant = (PERSONA / "projets" / f"{FICHE}.md").read_text()
    autre = (PERSONA / "projets" / "detection_anomalies_capteurs.md").read_text()

    assert depot.ajouter_fait_nouveau(FICHE, FAIT)

    assert (clone / "projets" / f"{FICHE}.md").read_text() == (
        avant.rstrip("\n") + f"\n\n## Faits ajoutés en Relecture\n\n- {FAIT}\n"
    )
    assert (clone / "projets" / "detection_anomalies_capteurs.md").read_text() == autre
    assert _git(clone, "status", "--porcelain") == ""
    assert _git(clone, "log", "-1", "--format=%s").startswith(f"Fiche projet {FICHE} : fait")
    assert _git(clone, "show", "--stat", "--format=", "HEAD").count("projets/") == 1


def test_un_second_fait_va_en_derniere_puce_de_la_section_existante(depot, clone):
    depot.ajouter_fait_nouveau(FICHE, FAIT)

    depot.ajouter_fait_nouveau(FICHE, "Le jeu est versionné")

    ecrit = (clone / "projets" / f"{FICHE}.md").read_text()
    assert ecrit.endswith(f"## Faits ajoutés en Relecture\n\n- {FAIT}\n- Le jeu est versionné\n")
    assert ecrit.count("## Faits ajoutés en Relecture") == 1


def test_un_fait_deja_present_ne_fait_aucun_commit(depot, clone):
    depot.ajouter_fait_nouveau(FICHE, FAIT)
    tete = _git(clone, "rev-parse", "HEAD")

    assert not depot.ajouter_fait_nouveau(FICHE, f"  {FAIT} ")

    assert _git(clone, "rev-parse", "HEAD") == tete


def test_un_fait_vide_est_refuse(depot, clone):
    tete = _git(clone, "rev-parse", "HEAD")

    for fait in ("", "   "):
        with pytest.raises((EcritureRefusee, ValueError)):
            depot.ajouter_fait_nouveau(FICHE, fait)

    assert _git(clone, "rev-parse", "HEAD") == tete


@pytest.mark.parametrize("fiche", ["inconnue", "../CLAUDE"])
def test_un_fait_pour_une_fiche_inexistante_est_refuse(depot, clone, fiche):
    tete = _git(clone, "rev-parse", "HEAD")

    with pytest.raises(EcritureRefusee):
        depot.ajouter_fait_nouveau(fiche, FAIT)

    assert _git(clone, "rev-parse", "HEAD") == tete


def test_une_fiche_supprimee_sur_le_distant_est_refusee_apres_la_synchronisation(
    depot, clone, tmp_path
):
    """L'utilisateur a supprimé la Fiche depuis son PC : le clone ne le sait pas encore, il
    l'apprend en tirant le distant au moment d'écrire."""
    ailleurs = tmp_path / "ailleurs"
    _git(tmp_path, "clone", str(tmp_path / "depot" / "distant.git"), str(ailleurs))
    _git(ailleurs, "rm", f"projets/{FICHE}.md")
    _git(ailleurs, "commit", "-m", "Fiche supprimée")
    _git(ailleurs, "push", "origin", "HEAD:main")

    with pytest.raises(EcritureRefusee):
        depot.ajouter_fait_nouveau(FICHE, FAIT)

    assert not (clone / "projets" / f"{FICHE}.md").exists()
