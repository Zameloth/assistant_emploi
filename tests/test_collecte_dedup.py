from datetime import UTC, datetime, timedelta

from assistant_emploi.collecte.dedup import (
    Candidat,
    Niveau,
    OffreConnue,
    dedupliquer,
)

AUJOURDHUI = datetime(2026, 12, 2, tzinfo=UTC)


def candidat(**champs) -> Candidat:
    base = {
        "entreprise": "Acme",
        "titre": "Data Engineer",
        "ville": "Paris",
        "vue_le": AUJOURDHUI,
    }
    return Candidat(**{**base, **champs})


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
        candidat(cle_ats="ats:acme:123", entreprise="Acme", titre="Data Engineer"), [existante]
    )

    assert correspondance is not None
    assert (correspondance.offre_id, correspondance.niveau) == (1, Niveau.ATS)


def test_meme_id_source_est_la_meme_offre():
    existante = connue(cles_source=frozenset({"linkedin:42"}), titre="Tout autre titre")

    correspondance = dedupliquer(candidat(cle_source="linkedin:42"), [existante])

    assert correspondance is not None
    assert (correspondance.offre_id, correspondance.niveau) == (1, Niveau.SOURCE)


def test_id_source_identique_sur_deux_sources_differentes_nest_pas_confondu():
    existante = connue(cles_source=frozenset({"linkedin:42"}), titre="Designer")

    assert dedupliquer(candidat(cle_source="indeed:42"), [existante]) is None


def test_cle_floue_dans_la_fenetre_est_la_meme_offre():
    existante = connue(derniere_vue_le=AUJOURDHUI - timedelta(days=29))

    correspondance = dedupliquer(
        candidat(entreprise="ACME SAS", titre="Data Engineer (H/F)", ville="Paris 9e"),
        [existante],
        fenetre=timedelta(days=30),
    )

    assert correspondance is not None
    assert correspondance.niveau == Niveau.FLOUE


def test_cle_floue_hors_de_la_fenetre_est_une_nouvelle_offre():
    existante = connue(derniere_vue_le=AUJOURDHUI - timedelta(days=31))

    assert dedupliquer(candidat(), [existante], fenetre=timedelta(days=30)) is None


def test_entreprises_aux_noms_proches_ne_sont_pas_confondues():
    existante = connue(entreprise="Acme Labs")

    assert dedupliquer(candidat(entreprise="Acme Lab"), [existante]) is None
    assert dedupliquer(candidat(entreprise="Acme"), [existante]) is None


def test_ville_ou_titre_differents_ne_sont_pas_confondus():
    existante = connue()

    assert dedupliquer(candidat(ville="Lyon"), [existante]) is None
    assert dedupliquer(candidat(titre="Data Scientist"), [existante]) is None


def test_lid_ats_prime_sur_la_cle_floue():
    floue = connue(id=1)
    par_ats = connue(id=2, cle_ats="ats:acme:9", titre="Autre")

    correspondance = dedupliquer(candidat(cle_ats="ats:acme:9"), [floue, par_ats])

    assert correspondance is not None
    assert (correspondance.offre_id, correspondance.niveau) == (2, Niveau.ATS)


def test_la_similarite_de_description_peut_infirmer_une_correspondance_floue():
    existante = connue()

    def refuse(_candidat: Candidat, _offre: OffreConnue) -> bool:
        return False

    assert dedupliquer(candidat(), [existante], confirmer=refuse) is None


def test_sans_entreprise_ou_titre_pas_de_correspondance_floue():
    existante = connue(entreprise="", titre="")

    assert dedupliquer(candidat(entreprise="", titre=""), [existante]) is None
