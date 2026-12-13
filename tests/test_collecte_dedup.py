from datetime import UTC, datetime, timedelta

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
