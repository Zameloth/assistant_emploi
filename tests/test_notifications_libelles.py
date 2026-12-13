"""Les libellés que partagent les notifications, pour une Offre dont l'entreprise est inconnue
(France Travail ne la donne pas toujours) : aucun séparateur ne reste pendant."""

from assistant_emploi.notifications.libelles import (
    corps_alerte_aveugle,
    corps_dossier_pret,
    intitule_offre,
)


def test_l_intitule_d_une_offre_ecrit_son_score_son_titre_et_son_entreprise():
    assert intitule_offre(88.0, "Ingénieur data", "Pixelia") == "88 · Ingénieur data · Pixelia"


def test_l_intitule_d_une_offre_sans_entreprise_n_a_pas_de_separateur_pendant():
    assert intitule_offre(88.0, "Ingénieur data", "") == "88 · Ingénieur data"


def test_le_corps_d_une_alerte_a_labelliser_n_a_pas_de_separateur_pendant_sans_entreprise():
    assert corps_alerte_aveugle("Ingénieur data", "Pixelia") == "Ingénieur data · Pixelia"
    assert corps_alerte_aveugle("Ingénieur data", "") == "Ingénieur data"


def test_le_corps_d_un_dossier_pret_dit_chez_qui_quand_l_entreprise_est_connue():
    assert corps_dossier_pret("Ingénieur data", "Pixelia") == "Ingénieur data chez Pixelia"
    assert corps_dossier_pret("Ingénieur data", "") == "Ingénieur data"
