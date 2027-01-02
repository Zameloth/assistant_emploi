import datetime as dt
import re
from pathlib import Path
from typing import get_args

import pytest

from assistant_emploi.depot.fichiers import (
    AccesAts,
    AccesSiteCarriere,
    CriteresEliminatoires,
    DepotFileError,
    NomCritereEliminatoire,
    load_attentes,
    load_coordonnees,
    load_entreprises_cibles,
    load_golden_set,
    load_suivi,
)

ATTENTES = """\
criteres_eliminatoires:
  contrat:
    exclus: [stage, alternance]
  lieu:
    region: Île-de-France
    full_remote_admis: true
  experience:
    minimum_eliminatoire_ans: 4
  titre:
    exclus: [Lead, Staff, Principal]
poids:
  nature_technique: 30
  ambition: 25
  stack: 20
  seniorite: 10
  contrat: 5
  type_employeur: 5
  trajet: 5
  langue: 2.5
seuil_alerte_immediate: 80
delais:
  relance_jours_ouvres: 10
  sans_reponse_jours: 30
  ignoree_jours: 14
pretentions:
  plancher: 40000
  cible: 45000
disponibilite: Immédiate
mobilite:
  domicile: Paris 11e
  trajet_max_minutes: 60
heure_rappel_entretien: "18:30"
"""


def _ecrire(dossier: Path, nom: str, contenu: str) -> Path:
    chemin = dossier / nom
    chemin.write_text(contenu, encoding="utf-8")
    return chemin


def test_attentes_lues_depuis_le_yaml(tmp_path):
    attentes = load_attentes(_ecrire(tmp_path, "attentes.yaml", ATTENTES))

    assert attentes.criteres_eliminatoires.contrat.exclus == ["stage", "alternance"]
    assert attentes.criteres_eliminatoires.lieu.region == "Île-de-France"
    assert attentes.criteres_eliminatoires.experience.minimum_eliminatoire_ans == 4
    assert attentes.poids.langue == 2.5
    assert attentes.seuil_alerte_immediate == 80
    assert attentes.delais.relance_jours_ouvres == 10
    assert attentes.pretentions.plancher == 40000
    assert attentes.disponibilite == "Immédiate"
    assert attentes.mobilite.trajet_max_minutes == 60
    assert attentes.heure_rappel_entretien == dt.time(18, 30)


def test_attentes_sans_seuil_signale_le_fichier_et_le_champ(tmp_path):
    chemin = _ecrire(
        tmp_path, "attentes.yaml", ATTENTES.replace("seuil_alerte_immediate: 80\n", "")
    )

    with pytest.raises(DepotFileError) as erreur:
        load_attentes(chemin)

    assert erreur.value.chemin == chemin
    assert "seuil_alerte_immediate" in str(erreur.value)
    assert str(chemin) in str(erreur.value)


def test_yaml_mal_forme_signale_le_fichier(tmp_path):
    chemin = _ecrire(tmp_path, "attentes.yaml", "poids: [30, 25\n")

    with pytest.raises(DepotFileError) as erreur:
        load_attentes(chemin)

    assert erreur.value.chemin == chemin


def test_attentes_refuse_un_plancher_au_dessus_de_la_cible(tmp_path):
    chemin = _ecrire(
        tmp_path, "attentes.yaml", ATTENTES.replace("plancher: 40000", "plancher: 50000")
    )

    with pytest.raises(DepotFileError, match="pretentions"):
        load_attentes(chemin)


def test_attentes_refuse_un_seuil_hors_de_l_echelle_du_score(tmp_path):
    chemin = _ecrire(
        tmp_path,
        "attentes.yaml",
        ATTENTES.replace("seuil_alerte_immediate: 80", "seuil_alerte_immediate: 120"),
    )

    with pytest.raises(DepotFileError, match="seuil_alerte_immediate"):
        load_attentes(chemin)


def test_attentes_refuse_un_poids_negatif(tmp_path):
    chemin = _ecrire(tmp_path, "attentes.yaml", ATTENTES.replace("langue: 2.5", "langue: -1"))

    with pytest.raises(DepotFileError, match="poids.langue"):
        load_attentes(chemin)


def test_attentes_refuse_une_cle_inconnue(tmp_path):
    chemin = _ecrire(tmp_path, "attentes.yaml", ATTENTES + "seuil_alerte: 70\n")

    with pytest.raises(DepotFileError, match="seuil_alerte"):
        load_attentes(chemin)


ENTREPRISES_CIBLES = """\
- nom: Lumen Analytics
  acces:
    type: ats
    ats: lever
    slug: lumen-analytics
    instance: eu
  ajout: automatique
- nom: Groupe Fictif
  acces:
    type: site_carriere
    format: workday_cxs
    url: https://groupe-fictif.wd3.myworkdayjobs.com/wday/cxs/groupe/Carrieres/jobs
  ajout: manuel
"""


def test_entreprises_cibles_lues_avec_leur_type_d_acces(tmp_path):
    entreprises = load_entreprises_cibles(
        _ecrire(tmp_path, "entreprises_cibles.yaml", ENTREPRISES_CIBLES)
    )

    lumen, groupe = entreprises
    assert lumen.nom == "Lumen Analytics"
    assert lumen.acces == AccesAts(ats="lever", slug="lumen-analytics", instance="eu")
    assert lumen.ajout == "automatique"
    assert isinstance(groupe.acces, AccesSiteCarriere)
    assert groupe.acces.format == "workday_cxs"
    assert groupe.ajout == "manuel"


def test_un_site_carriere_ne_s_ajoute_jamais_automatiquement(tmp_path):
    contenu = ENTREPRISES_CIBLES.replace("  ajout: manuel", "  ajout: automatique")

    with pytest.raises(DepotFileError, match="manuel"):
        load_entreprises_cibles(_ecrire(tmp_path, "entreprises_cibles.yaml", contenu))


def test_l_instance_regionale_n_existe_que_pour_lever(tmp_path):
    contenu = ENTREPRISES_CIBLES.replace("ats: lever", "ats: greenhouse")

    with pytest.raises(DepotFileError, match="instance"):
        load_entreprises_cibles(_ecrire(tmp_path, "entreprises_cibles.yaml", contenu))


SUIVI = """\
etat: envoyee
offre:
  intitule: Data Scientist junior
  entreprise: Lumen Analytics
  url: https://jobs.lever.co/lumen-analytics/0000-offre-exemple
  source: Welcome to the Jungle
variante_cv: cv_data.tex
drapeaux: []
envoi:
  date: 2026-10-14
  source: Lever
contacts:
  - nom: Alex Dupont
    role: Talent Acquisition
    email: alex.dupont@example.com
evenements:
  - date: 2026-10-14
    type: envoi
  - date: 2026-10-20
    type: accuse_reception
  - date: 2026-10-28 14:00:00
    type: entretien
    type_entretien: technique
    note: Visio avec l'équipe data
"""


def test_suivi_lu_avec_son_journal_d_evenements(tmp_path):
    suivi = load_suivi(_ecrire(tmp_path, "suivi.yaml", SUIVI))

    assert suivi.etat == "envoyee"
    assert suivi.issue is None
    assert suivi.offre.entreprise == "Lumen Analytics"
    assert suivi.variante_cv == "cv_data.tex"
    assert suivi.envoi.date == dt.date(2026, 10, 14)
    assert suivi.contacts[0].email == "alex.dupont@example.com"
    entretien = suivi.evenements[-1]
    assert entretien.date == dt.datetime(2026, 10, 28, 14, 0)
    assert entretien.type_entretien == "technique"


def test_un_entretien_sans_type_est_refuse(tmp_path):
    contenu = SUIVI.replace("    type_entretien: technique\n", "")

    with pytest.raises(DepotFileError, match="type_entretien"):
        load_suivi(_ecrire(tmp_path, "suivi.yaml", contenu))


def test_une_candidature_refusee_a_pour_issue_refusee(tmp_path):
    contenu = SUIVI.replace("etat: envoyee", "etat: refusee")

    suivi = load_suivi(_ecrire(tmp_path, "suivi.yaml", contenu))

    assert suivi.issue == "refusee"


def test_une_candidature_envoyee_sans_envoi_est_refusee(tmp_path):
    contenu = SUIVI.replace("envoi:\n  date: 2026-10-14\n  source: Lever\n", "")

    with pytest.raises(DepotFileError, match="envoi"):
        load_suivi(_ecrire(tmp_path, "suivi.yaml", contenu))


def test_une_candidature_en_preparation_n_a_pas_d_envoi(tmp_path):
    contenu = SUIVI.replace("etat: envoyee", "etat: en_preparation")

    with pytest.raises(DepotFileError, match="envoi"):
        load_suivi(_ecrire(tmp_path, "suivi.yaml", contenu))


def test_un_etat_inconnu_est_refuse(tmp_path):
    contenu = SUIVI.replace("etat: envoyee", "etat: entretien")

    with pytest.raises(DepotFileError, match="etat"):
        load_suivi(_ecrire(tmp_path, "suivi.yaml", contenu))


@pytest.mark.parametrize("etat", ["en_entretien", "offre_recue"])
def test_une_candidature_en_entretien_ou_avec_offre_recue_a_ete_envoyee(etat, tmp_path):
    contenu = SUIVI.replace("etat: envoyee", f"etat: {etat}")

    assert load_suivi(_ecrire(tmp_path, "suivi.yaml", contenu)).etat == etat
    with pytest.raises(DepotFileError, match="envoi"):
        load_suivi(
            _ecrire(
                tmp_path,
                "suivi.yaml",
                contenu.replace("envoi:\n  date: 2026-10-14\n  source: Lever\n", ""),
            )
        )


def test_une_candidature_abandonnee_avant_l_envoi_n_a_pas_d_envoi(tmp_path):
    contenu = SUIVI.replace("etat: envoyee", "etat: abandonnee")

    with pytest.raises(DepotFileError, match="envoi"):
        load_suivi(_ecrire(tmp_path, "suivi.yaml", contenu))


def test_un_changement_d_etat_dit_vers_quel_etat(tmp_path):
    contenu = SUIVI + "  - date: 2026-11-02\n    type: changement_etat\n"

    with pytest.raises(DepotFileError, match="vers"):
        load_suivi(_ecrire(tmp_path, "suivi.yaml", contenu))


def test_le_journal_retrace_les_changements_d_etat(tmp_path):
    contenu = SUIVI + "  - date: 2026-11-02\n    type: changement_etat\n    vers: refusee\n"

    suivi = load_suivi(
        _ecrire(tmp_path, "suivi.yaml", contenu.replace("etat: envoyee", "etat: refusee"))
    )

    assert [e.vers for e in suivi.evenements if e.type == "changement_etat"] == ["refusee"]


OFFRE_GO = """\
---
intitule: Data Scientist junior
entreprise: Lumen Analytics
lieu: Paris
source: Welcome to the Jungle
url: https://example.com/offres/data-scientist-junior
label:
  valeur: go
pieges: [fourchette_experience]
---
Nous cherchons un·e Data Scientist avec 3 à 5 ans d'expérience.
"""

OFFRE_ELIMINEE = """\
---
intitule: Stage Data Analyst
entreprise: Groupe Fictif
lieu: Lyon
source: Indeed
label:
  valeur: no-go
  motif: contrat
---
Stage de 6 mois.
"""


def test_golden_set_lu_avec_ses_labels(tmp_path):
    _ecrire(tmp_path, "01_lumen.md", OFFRE_GO)
    _ecrire(tmp_path, "02_stage.md", OFFRE_ELIMINEE)

    lumen, stage = load_golden_set(tmp_path)

    assert lumen.id == "01_lumen"
    assert lumen.intitule == "Data Scientist junior"
    assert lumen.label.valeur == "go"
    assert lumen.pieges == ["fourchette_experience"]
    assert lumen.texte == "Nous cherchons un·e Data Scientist avec 3 à 5 ans d'expérience.\n"
    assert stage.label.valeur == "no-go"
    assert stage.label.motif == "contrat"
    assert stage.url is None


def test_une_offre_sans_front_matter_signale_son_fichier(tmp_path):
    chemin = _ecrire(tmp_path, "01_brute.md", "Juste le texte de l'Offre.\n")

    with pytest.raises(DepotFileError) as erreur:
        load_golden_set(tmp_path)

    assert erreur.value.chemin == chemin


def test_un_label_go_n_a_pas_de_motif(tmp_path):
    _ecrire(tmp_path, "01.md", OFFRE_GO.replace("  valeur: go\n", "  valeur: go\n  motif: lieu\n"))

    with pytest.raises(DepotFileError, match="motif"):
        load_golden_set(tmp_path)


def test_un_motif_autre_exige_une_note(tmp_path):
    _ecrire(tmp_path, "01.md", OFFRE_ELIMINEE.replace("motif: contrat", "motif: autre"))

    with pytest.raises(DepotFileError, match="note"):
        load_golden_set(tmp_path)


def test_seul_un_no_go_motive_par_un_critere_eliminatoire_est_une_offre_eliminee(tmp_path):
    _ecrire(tmp_path, "01_go.md", OFFRE_GO)
    _ecrire(tmp_path, "02_eliminee.md", OFFRE_ELIMINEE)
    _ecrire(
        tmp_path,
        "03_autre.md",
        OFFRE_ELIMINEE.replace("motif: contrat", "motif: autre\n  note: projet peu ambitieux"),
    )

    go, eliminee, autre = load_golden_set(tmp_path)

    assert (go.label.eliminee, eliminee.label.eliminee, autre.label.eliminee) == (
        False,
        True,
        False,
    )


def test_un_fichier_absent_signale_son_chemin(tmp_path):
    chemin = tmp_path / "suivi.yaml"

    with pytest.raises(DepotFileError) as erreur:
        load_suivi(chemin)

    assert erreur.value.chemin == chemin


def test_une_offre_au_front_matter_vide_signale_son_fichier(tmp_path):
    chemin = _ecrire(tmp_path, "01_vide.md", "---\n---\nTexte de l'Offre.\n")

    with pytest.raises(DepotFileError) as erreur:
        load_golden_set(tmp_path)

    assert erreur.value.chemin == chemin


def test_un_golden_set_absent_signale_son_dossier(tmp_path):
    dossier = tmp_path / "golden_set"

    with pytest.raises(DepotFileError) as erreur:
        load_golden_set(dossier)

    assert erreur.value.chemin == dossier


def test_les_motifs_de_no_go_nomment_les_criteres_eliminatoires_d_attentes():
    assert set(get_args(NomCritereEliminatoire)) == set(CriteresEliminatoires.model_fields)


def test_attentes_refuse_des_poids_tous_nuls(tmp_path):
    noms = ["nature_technique", "ambition", "stack", "seniorite", "contrat"]
    noms += ["type_employeur", "trajet", "langue"]
    nuls = "\n".join(f"  {nom}: 0" for nom in noms)
    contenu = re.sub(r"poids:\n(  .*\n)+", f"poids:\n{nuls}\n", ATTENTES)

    with pytest.raises(DepotFileError, match="poids"):
        load_attentes(_ecrire(tmp_path, "attentes.yaml", contenu))


@pytest.mark.parametrize("mot", ["''", "'  '"])
def test_attentes_refuse_un_titre_exclu_vide(mot, tmp_path):
    contenu = ATTENTES.replace("[Lead, Staff, Principal]", f"[Lead, {mot}]")

    with pytest.raises(DepotFileError, match="titre"):
        load_attentes(_ecrire(tmp_path, "attentes.yaml", contenu))


def test_des_coordonnees_sans_ville_laissent_le_champ_vide(tmp_path):
    chemin = _ecrire(
        tmp_path,
        "profil.tex",
        "\\newcommand{\\nom}{Camille Martin}\n\\newcommand{\\signature}{C. M.}\n",
    )

    coordonnees = load_coordonnees(chemin)

    assert coordonnees.nom == "Camille Martin"
    assert coordonnees.ville is None
    assert coordonnees.macros == {"nom": "Camille Martin", "signature": "C. M."}


def test_attentes_sans_bloc_situation_restent_valides(tmp_path):
    situation = load_attentes(_ecrire(tmp_path, "attentes.yaml", ATTENTES)).situation

    assert situation.autorisation_travail.france is None
    assert situation.besoin_visa.ue is None
    assert situation.relocation is None
    assert situation.teletravail is None


def test_attentes_lisent_le_bloc_situation_dont_chaque_champ_est_facultatif(tmp_path):
    bloc = """\
situation:
  autorisation_travail: {france: true, ue: true}
  relocation: {ouverte: true, lieux: [Lyon]}
  teletravail: hybride
"""

    situation = load_attentes(_ecrire(tmp_path, "attentes.yaml", ATTENTES + bloc)).situation

    assert situation.autorisation_travail.ue is True
    assert situation.autorisation_travail.etats_unis is None
    assert situation.besoin_visa.france is None
    assert situation.relocation.ouverte is True and situation.relocation.lieux == ["Lyon"]
    assert situation.teletravail == "hybride"


def test_attentes_refusent_un_champ_de_situation_inconnu(tmp_path):
    chemin = _ecrire(tmp_path, "attentes.yaml", ATTENTES + "situation: {visa: false}\n")

    with pytest.raises(DepotFileError, match="situation"):
        load_attentes(chemin)
