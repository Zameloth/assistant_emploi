"""Critères éliminatoires : règles de code sur les champs extraits d'une Offre (#43)."""

from dataclasses import fields

import pytest

from assistant_emploi.adequation import ChampsOffre, evaluer_criteres_eliminatoires
from assistant_emploi.collecte.models import OffreCanonique
from assistant_emploi.collecte.vocabulaire import ChampsCollectes
from assistant_emploi.depot.fichiers import load_attentes


@pytest.fixture(scope="module")
def criteres(persona):
    return load_attentes(persona / "attentes.yaml").criteres_eliminatoires


@pytest.mark.parametrize("contrat", ["stage", "alternance"])
def test_stage_et_alternance_eliminent(contrat, criteres):
    eliminations = evaluer_criteres_eliminatoires(ChampsOffre(contrat=contrat), criteres)

    assert [e.critere for e in eliminations] == ["contrat"]


def test_le_contrat_pro_est_garde(criteres):
    assert evaluer_criteres_eliminatoires(ChampsOffre(contrat="contrat_pro"), criteres) == []


@pytest.mark.parametrize("annees", [4, 5, 10])
def test_une_experience_minimale_au_seuil_elimine(annees, criteres):
    eliminations = evaluer_criteres_eliminatoires(ChampsOffre(experience_min_ans=annees), criteres)

    assert [e.critere for e in eliminations] == ["experience"]


def test_une_fourchette_se_juge_sur_son_minimum(criteres):
    # « 3 à 5 ans » : minimum 3, sous le seuil de 4, l'Offre est gardée.
    assert evaluer_criteres_eliminatoires(ChampsOffre(experience_min_ans=3), criteres) == []


def test_senior_sans_chiffre_n_elimine_pas(criteres):
    offre = ChampsOffre(titre="Senior Machine Learning Engineer", experience_min_ans=None)

    assert evaluer_criteres_eliminatoires(offre, criteres) == []


@pytest.mark.parametrize(
    "titre", ["Lead Data Scientist", "Staff ML Engineer", "principal engineer"]
)
def test_les_titres_lead_staff_principal_eliminent(titre, criteres):
    eliminations = evaluer_criteres_eliminatoires(ChampsOffre(titre=titre), criteres)

    assert [e.critere for e in eliminations] == ["titre"]


def test_un_titre_ordinaire_est_garde(criteres):
    offre = ChampsOffre(titre="Ingénieur IA, équipe Leadership Produit")

    assert evaluer_criteres_eliminatoires(offre, criteres) == []


@pytest.mark.parametrize("teletravail", ["sur_site", "hybride"])
def test_sur_site_ou_hybride_hors_ile_de_france_elimine(teletravail, criteres):
    offre = ChampsOffre(teletravail=teletravail, region="Auvergne-Rhône-Alpes")

    eliminations = evaluer_criteres_eliminatoires(offre, criteres)

    assert [e.critere for e in eliminations] == ["lieu"]


def test_sur_site_en_ile_de_france_est_garde(criteres):
    offre = ChampsOffre(teletravail="hybride", region="île-de-france")

    assert evaluer_criteres_eliminatoires(offre, criteres) == []


def test_full_remote_hors_ile_de_france_est_garde(criteres):
    offre = ChampsOffre(teletravail="full_remote", region="Bretagne")

    assert evaluer_criteres_eliminatoires(offre, criteres) == []


@pytest.mark.parametrize(
    "offre",
    [
        ChampsOffre(teletravail="hybride", region=None),
        ChampsOffre(teletravail=None, region="Bretagne"),
        ChampsOffre(),
    ],
)
def test_un_lieu_ou_un_mode_inconnu_n_elimine_jamais(offre, criteres):
    assert evaluer_criteres_eliminatoires(offre, criteres) == []


def test_le_full_remote_est_elimine_si_les_attentes_ne_l_admettent_plus(criteres):
    strict = criteres.model_copy(
        update={"lieu": criteres.lieu.model_copy(update={"full_remote_admis": False})}
    )
    offre = ChampsOffre(teletravail="full_remote", region="Bretagne")

    assert [e.critere for e in evaluer_criteres_eliminatoires(offre, strict)] == ["lieu"]


def test_une_offre_cumulant_deux_motifs_les_signale_tous(criteres):
    offre = ChampsOffre(titre="Lead ML", contrat="stage", experience_min_ans=6)

    eliminations = evaluer_criteres_eliminatoires(offre, criteres)

    assert {e.critere for e in eliminations} == {"contrat", "experience", "titre"}


def test_l_offre_canonique_de_la_collecte_fournit_le_titre(criteres):
    offre = OffreCanonique(entreprise="Vectorielle Santé", titre="Staff Data Scientist")

    champs = ChampsOffre.depuis_offre_canonique(offre, contrat="cdi")

    assert champs.titre == "Staff Data Scientist"
    assert champs.contrat == "cdi"
    assert [e.critere for e in evaluer_criteres_eliminatoires(champs, criteres)] == ["titre"]


@pytest.mark.parametrize(
    "contrat", ["Stage", "STAGE", "Alternance", "apprentissage", "Alternance "]
)
def test_le_contrat_est_compare_sans_casse_et_l_apprentissage_vaut_alternance(contrat, criteres):
    eliminations = evaluer_criteres_eliminatoires(ChampsOffre(contrat=contrat), criteres)

    assert [e.critere for e in eliminations] == ["contrat"]


def test_le_vocabulaire_des_contrats_est_ferme():
    with pytest.raises(ValueError, match="contrat"):
        ChampsOffre(contrat="job d'été")


@pytest.mark.parametrize("region", ["Paris", "IDF", "Île de France", "Région parisienne", ""])
def test_une_region_non_reconnue_vaut_inconnue_et_n_elimine_pas(region, criteres):
    offre = ChampsOffre(teletravail="sur_site", region=region)

    assert evaluer_criteres_eliminatoires(offre, criteres) == []


@pytest.mark.parametrize("region", ["Occitanie", "Provence-Alpes-Côte d'Azur", "La Réunion"])
def test_une_region_reconnue_autre_que_l_ile_de_france_elimine(region, criteres):
    offre = ChampsOffre(teletravail="hybride", region=region)

    assert [e.critere for e in evaluer_criteres_eliminatoires(offre, criteres)] == ["lieu"]


@pytest.mark.parametrize(
    "titre", ["Ingénieur C++ confirmé", "Sr. ML Engineer", "LEAD  data", "Lead, Data"]
)
def test_les_mots_exclus_avec_ponctuation_ou_casse_sont_trouves(titre, criteres):
    strict = criteres.model_copy(
        update={"titre": criteres.titre.model_copy(update={"exclus": ["C++", "Sr.", "Lead"]})}
    )

    assert [
        e.critere for e in evaluer_criteres_eliminatoires(ChampsOffre(titre=titre), strict)
    ] == ["titre"]


def test_le_titre_ignore_les_accents(criteres):
    strict = criteres.model_copy(
        update={"titre": criteres.titre.model_copy(update={"exclus": ["Référent"]})}
    )

    assert evaluer_criteres_eliminatoires(ChampsOffre(titre="REFERENT data"), strict)


def test_un_titre_hors_mot_exclu_dans_un_mot_plus_long_est_garde(criteres):
    assert evaluer_criteres_eliminatoires(ChampsOffre(titre="Staffing Data"), criteres) == []


def test_le_contrat_stocke_sur_l_offre_canonique_prime_sur_le_contrat_extrait():
    offre = OffreCanonique(
        entreprise="Vectorielle Santé", titre="Data Scientist", contrat="cdd", teletravail=None
    )

    champs = ChampsOffre.depuis_offre_canonique(offre, contrat="stage", teletravail="hybride")

    assert (champs.contrat, champs.teletravail) == ("cdd", "hybride")


def test_les_champs_collectes_sont_des_champs_de_l_offre():
    # `avec_connus` copie ces champs par leur nom : un renommage doit casser ici.
    assert {f.name for f in fields(ChampsCollectes)} <= set(ChampsOffre.model_fields)


def test_depuis_offre_canonique_prend_des_parametres_nommes():
    offre = OffreCanonique(entreprise="Vectorielle Santé", titre="Data Scientist")

    champs = ChampsOffre.depuis_offre_canonique(
        offre, contrat="cdi", teletravail="hybride", region="Bretagne", experience_min_ans=2
    )

    assert (champs.contrat, champs.teletravail, champs.region, champs.experience_min_ans) == (
        "cdi",
        "hybride",
        "Bretagne",
        2,
    )
