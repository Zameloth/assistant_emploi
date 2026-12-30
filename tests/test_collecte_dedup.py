from datetime import UTC, datetime, timedelta

import pytest

from assistant_emploi.collecte.dedup import (
    Niveau,
    OffreConnue,
    OffreEntrante,
    dedupliquer,
)

AUJOURDHUI = datetime(2026, 12, 2, tzinfo=UTC)


def entrante(**champs) -> OffreEntrante:
    base = {
        "entreprise": "Acme",
        "titre": "Data Engineer",
        "ville": "Paris",
        "vue_le": AUJOURDHUI,
    }
    return OffreEntrante(**{**base, **champs})


def connue(id: int = 1, **champs) -> OffreConnue:
    base = {
        "id": id,
        "entreprise": "Acme",
        "titre": "Data Engineer",
        "ville": "Paris",
        "derniere_vue_le": AUJOURDHUI,
    }
    return OffreConnue(**{**base, **champs})


def test_meme_id_ats_vu_par_deux_sources_est_la_meme_offre():
    existante = connue(cle_ats="ats:acme:123", entreprise="Autre", titre="Autre titre")

    correspondance = dedupliquer(
        entrante(cle_ats="ats:acme:123", entreprise="Acme", titre="Data Engineer"), [existante]
    )

    assert correspondance is not None
    assert (correspondance.offre_id, correspondance.niveau) == (1, Niveau.ATS)


def test_meme_id_source_est_la_meme_offre():
    existante = connue(cles_source=frozenset({"linkedin:42"}), titre="Tout autre titre")

    correspondance = dedupliquer(entrante(cle_source="linkedin:42"), [existante])

    assert correspondance is not None
    assert (correspondance.offre_id, correspondance.niveau) == (1, Niveau.SOURCE)


def test_id_source_identique_sur_deux_sources_differentes_nest_pas_confondu():
    existante = connue(cles_source=frozenset({"linkedin:42"}), titre="Designer")

    assert dedupliquer(entrante(cle_source="indeed:42"), [existante]) is None


def test_cle_floue_dans_la_fenetre_est_la_meme_offre():
    existante = connue(derniere_vue_le=AUJOURDHUI - timedelta(days=29))

    correspondance = dedupliquer(
        entrante(entreprise="ACME SAS", titre="Data Engineer (H/F)", ville="Paris 9e"),
        [existante],
        fenetre=timedelta(days=30),
    )

    assert correspondance is not None
    assert correspondance.niveau == Niveau.FLOUE


def test_cle_floue_hors_de_la_fenetre_est_une_nouvelle_offre():
    existante = connue(derniere_vue_le=AUJOURDHUI - timedelta(days=31))

    assert dedupliquer(entrante(), [existante], fenetre=timedelta(days=30)) is None


def test_entreprises_aux_noms_proches_ne_sont_pas_confondues():
    existante = connue(entreprise="Acme Labs")

    assert dedupliquer(entrante(entreprise="Acme Lab"), [existante]) is None
    assert dedupliquer(entrante(entreprise="Acme"), [existante]) is None


def test_ville_ou_titre_differents_ne_sont_pas_confondus():
    existante = connue()

    assert dedupliquer(entrante(ville="Lyon"), [existante]) is None
    assert dedupliquer(entrante(titre="Data Scientist"), [existante]) is None


def test_lid_ats_prime_sur_la_cle_floue():
    floue = connue(id=1)
    par_ats = connue(id=2, cle_ats="ats:acme:9", titre="Autre")

    correspondance = dedupliquer(entrante(cle_ats="ats:acme:9"), [floue, par_ats])

    assert correspondance is not None
    assert (correspondance.offre_id, correspondance.niveau) == (2, Niveau.ATS)


def test_la_similarite_de_description_peut_infirmer_une_correspondance_floue():
    existante = connue()

    def refuse(_entrante: OffreEntrante, _offre: OffreConnue) -> bool:
        return False

    assert dedupliquer(entrante(), [existante], confirmer=refuse) is None


def test_sans_entreprise_ou_titre_pas_de_correspondance_floue():
    existante = connue(entreprise="", titre="")

    assert dedupliquer(entrante(entreprise="", titre=""), [existante]) is None


def test_deux_offres_de_meme_intitule_dans_un_meme_ats_restent_distinctes():
    existante = connue(cle_ats="greenhouse:acme:1")

    assert dedupliquer(entrante(cle_ats="greenhouse:acme:2"), [existante]) is None


def test_deux_id_de_la_meme_source_ne_fusionnent_jamais_par_la_cle_floue():
    for source in ("francetravail", "hellowork", "linkedin"):
        existante = connue(cles_source=frozenset({f"{source}:1"}))

        assert dedupliquer(entrante(cle_source=f"{source}:2"), [existante]) is None, source


def test_deux_id_de_sources_differentes_fusionnent_par_la_cle_floue():
    existante = connue(cles_source=frozenset({"hellowork:1"}))

    correspondance = dedupliquer(entrante(cle_source="francetravail:2"), [existante])

    assert correspondance is not None
    assert correspondance.niveau == Niveau.FLOUE


def test_l_offre_deja_fusionnee_de_deux_sources_refuse_un_troisieme_id_de_l_une_d_elles():
    existante = connue(cles_source=frozenset({"hellowork:1", "francetravail:2"}))

    assert dedupliquer(entrante(cle_source="francetravail:3"), [existante]) is None


def test_une_offre_sans_id_de_source_fusionne_par_la_cle_floue_avec_une_offre_a_id():
    existante = connue(cles_source=frozenset({"hellowork:1"}))

    assert dedupliquer(entrante(), [existante]) is not None


def test_la_cle_floue_rattache_une_offre_sans_id_ats_a_une_offre_avec_id_ats():
    existante = connue(cle_ats="greenhouse:acme:1")

    correspondance = dedupliquer(entrante(), [existante])

    assert correspondance is not None
    assert correspondance.niveau == Niveau.FLOUE


def test_la_meme_url_est_la_meme_offre_meme_sans_entreprise_ni_titre():
    existante = connue(urls=frozenset({"https://example.com/careers/1"}), titre="Autre")

    correspondance = dedupliquer(
        entrante(entreprise="", titre="", url="https://example.com/careers/1"), [existante]
    )

    assert correspondance is not None
    assert (correspondance.offre_id, correspondance.niveau) == (1, Niveau.URL)


def test_acme_sas_et_acme_sont_la_meme_entreprise():
    existante = connue(entreprise="Acme")

    correspondance = dedupliquer(entrante(entreprise="ACME SAS"), [existante])

    assert correspondance is not None
    assert correspondance.niveau == Niveau.FLOUE


def test_une_offre_revue_en_continu_reste_la_meme_offre():
    # La fenêtre se mesure depuis la dernière vue, pas depuis la première.
    existante = connue(derniere_vue_le=AUJOURDHUI - timedelta(days=20))

    correspondance = dedupliquer(entrante(), [existante], fenetre=timedelta(days=30))

    assert correspondance is not None


# --- Forme compacte, alias, ville vide (#111) ------------------------------------------------


def test_une_entreprise_ecrite_avec_ou_sans_espace_est_la_meme():
    existante = connue(entreprise="Lumen Analytics")

    correspondance = dedupliquer(entrante(entreprise="LumenAnalytics"), [existante])

    assert correspondance is not None
    assert correspondance.niveau == Niveau.FLOUE


def test_un_alias_se_rapproche_du_nom_de_l_entreprise_cible():
    existante = connue(entreprise="Nébuleuse Data")

    correspondance = dedupliquer(
        entrante(entreprise="Nebuleuse"), [existante], alias=[("Nébuleuse", "Nébuleuse Data")]
    )

    assert correspondance is not None
    assert correspondance.niveau == Niveau.FLOUE


def test_un_alias_vaut_des_deux_cotes():
    # L'Offre canonique a été créée par une alerte sous l'alias ; le polling la revoit sous le nom.
    existante = connue(entreprise="Nébuleuse")

    correspondance = dedupliquer(
        entrante(entreprise="Nébuleuse Data SAS"),
        [existante],
        alias=[("Nébuleuse", "Nébuleuse Data")],
    )

    assert correspondance is not None


def test_un_alias_revendique_par_deux_entreprises_est_ignore():
    existante = connue(entreprise="Nébuleuse Data")

    alias = [("Nébuleuse", "Nébuleuse Data"), ("Nebuleuse", "Nébuleuse Conseil")]
    assert dedupliquer(entrante(entreprise="Nébuleuse"), [existante], alias=alias) is None


def test_un_alias_qui_est_le_nom_d_une_autre_entreprise_cible_est_ignore():
    existante = connue(entreprise="Nébuleuse Data")

    alias = [
        ("Nébuleuse Data", "Nébuleuse Data"),  # chaque nom est son propre alias
        ("Nébuleuse Conseil", "Nébuleuse Conseil"),
        ("Nébuleuse Data", "Nébuleuse Conseil"),
    ]
    assert dedupliquer(entrante(entreprise="Nébuleuse Conseil"), [existante], alias=alias) is None


def test_sans_alias_un_nom_court_ne_se_rapproche_pas_du_nom_long():
    existante = connue(entreprise="Nébuleuse Data")

    assert dedupliquer(entrante(entreprise="Nébuleuse"), [existante]) is None


def test_une_ville_vide_se_rapproche_de_l_unique_candidat():
    existante = connue(ville="Lyon")

    correspondance = dedupliquer(entrante(ville=""), [existante])

    assert correspondance is not None
    assert correspondance.niveau == Niveau.FLOUE


def test_une_offre_connue_sans_ville_se_rapproche_si_elle_est_l_unique_candidat():
    existante = connue(ville="Remote")
    sans_ville = connue(id=2, ville="", entreprise="Lumen Analytics")

    correspondance = dedupliquer(
        entrante(entreprise="LumenAnalytics", ville="Lyon"), [existante, sans_ville]
    )

    assert correspondance is not None
    assert correspondance.offre_id == 2


def test_une_ville_vide_face_a_deux_candidats_ne_fusionne_pas():
    a_paris = connue(id=1, ville="Paris")
    a_lyon = connue(id=2, ville="Lyon")

    assert dedupliquer(entrante(ville=""), [a_paris, a_lyon]) is None


def test_une_ville_vide_face_a_deux_candidats_dont_un_sans_ville_ne_fusionne_pas():
    sans_ville = connue(id=1, ville="")
    a_lyon = connue(id=2, ville="Lyon")

    assert dedupliquer(entrante(ville="Bordeaux"), [sans_ville, a_lyon]) is None


def test_le_meme_poste_dans_deux_villes_differentes_ne_fusionne_pas():
    existante = connue(ville="Lyon")

    assert dedupliquer(entrante(ville="Paris"), [existante]) is None


def test_une_ville_vide_ne_contourne_pas_la_garde_meme_source():
    existante = connue(ville="Lyon", cles_source=frozenset({"indeed:1"}))

    assert dedupliquer(entrante(ville="", cle_source="indeed:2"), [existante]) is None


def test_un_candidat_ecarte_par_une_garde_ne_compte_pas():
    # L'Offre de la même Source n'est pas candidate : l'autre est la seule.
    meme_source = connue(id=1, ville="Paris", cles_source=frozenset({"indeed:1"}))
    autre = connue(id=2, ville="Lyon", cles_source=frozenset({"linkedin:9"}))

    correspondance = dedupliquer(entrante(ville="", cle_source="indeed:2"), [meme_source, autre])

    assert correspondance is not None
    assert correspondance.offre_id == 2


def test_la_banlieue_ne_se_rapproche_pas_de_paris():
    existante = connue(ville="Paris")

    assert dedupliquer(entrante(ville="Puteaux"), [existante]) is None


def test_la_correspondance_exacte_prime_sur_la_ville_vide():
    sans_ville = connue(id=1, ville="")
    a_lyon = connue(id=2, ville="Lyon")

    correspondance = dedupliquer(entrante(ville="Lyon"), [sans_ville, a_lyon])

    assert correspondance is not None
    assert correspondance.offre_id == 2


# --- Mention de genre des alertes, « Ville de Paris » (#151) -----------------------------------


@pytest.mark.parametrize(
    ("alerte", "ats"),
    [
        (
            "Senior ai Engineer - Patient Team - M H/F",
            "Senior AI Engineer - Patient Team (x/f/m)",
        ),
        (
            "Senior Machine Learning Engineer - Applied ai & Llms - M H/F",
            "Senior Machine Learning Engineer - Applied AI & LLMs (x/f/m)",
        ),
        (
            "Senior Machine Learning Engineer - Orchestration - Applied ai & Llms - M H/F",
            "Senior Machine Learning Engineer - Orchestration - Applied AI & LLMs (x/f/m)",
        ),
        (
            "Senior - Staff ai Engineer - Python - M H/F",
            "Senior/Staff AI Engineer - Python (x/f/m)",
        ),
    ],
)
def test_une_offre_d_alerte_au_titre_en_m_h_f_rejoint_celle_de_l_ats(alerte, ats):
    de_l_ats = connue(titre=ats, cle_ats="greenhouse:acme:1")

    correspondance = dedupliquer(entrante(titre=alerte, cle_source="hellowork:1"), [de_l_ats])

    assert correspondance is not None
    assert (correspondance.offre_id, correspondance.niveau) == (1, Niveau.FLOUE)


@pytest.mark.parametrize(
    ("avec_m", "sans_m"),
    [
        ("Consultant SAP M H/F", "Consultant SAP"),
        ("Analyste M&A H/F", "Analyste A"),
        ("Data Engineer - M", "Data Engineer"),
        ("Data Engineer - M Lab H/F", "Data Engineer - Lab"),
        ("Ingénieur R&D H/F", "Ingénieur R"),
    ],
)
def test_une_lettre_qui_fait_partie_du_titre_reste(avec_m, sans_m):
    assert dedupliquer(entrante(titre=avec_m), [connue(titre=sans_m)]) is None


def test_deux_id_d_un_meme_ats_ou_d_une_meme_source_restent_distincts_malgre_la_mention_de_genre():
    alerte, ats = "Data Engineer - M H/F", "Data Engineer (x/f/m)"

    d_un_ats = connue(titre=ats, cle_ats="greenhouse:acme:1")
    assert dedupliquer(entrante(titre=alerte, cle_ats="greenhouse:acme:2"), [d_un_ats]) is None

    d_une_source = connue(titre=ats, cles_source=frozenset({"hellowork:1"}))
    assert dedupliquer(entrante(titre=alerte, cle_source="hellowork:2"), [d_une_source]) is None


def test_ville_de_paris_est_paris():
    correspondance = dedupliquer(entrante(ville="Ville de Paris"), [connue(ville="Paris")])

    assert correspondance is not None
    assert correspondance.niveau == Niveau.FLOUE


def test_une_commune_dont_le_nom_commence_par_ville_garde_son_nom():
    assert dedupliquer(entrante(ville="Ville-d'Avray"), [connue(ville="Avray")]) is None
