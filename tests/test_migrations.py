from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect
from sqlalchemy.orm import Session

from assistant_emploi.depot.factice import depot_factice
from assistant_emploi.suivi.cache import lire_candidature, mettre_a_jour_cache

RACINE = Path(__file__).resolve().parents[1]


def test_migrations_montent_et_redescendent(tmp_path, monkeypatch):
    url = f"sqlite:///{tmp_path / 'migrations.db'}"
    monkeypatch.setenv("DATABASE_URL", url)
    config = Config(str(RACINE / "alembic.ini"))

    command.upgrade(config, "head")
    tables_apres_upgrade = set(inspect(create_engine(url)).get_table_names())
    command.downgrade(config, "base")

    assert "alembic_version" in tables_apres_upgrade
    with create_engine(url).connect() as connexion:
        assert connexion.exec_driver_sql("SELECT count(*) FROM alembic_version").scalar() == 0


def test_les_modeles_correspondent_aux_migrations(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path / 'check.db'}")
    config = Config(str(RACINE / "alembic.ini"))
    command.upgrade(config, "head")

    # Lève CommandError si `alembic revision --autogenerate` produirait des changements.
    command.check(config)


def test_la_migration_du_texte_partiel_marque_les_apparitions_d_alerte_deja_en_base(
    tmp_path, monkeypatch
):
    url = f"sqlite:///{tmp_path / 'partiel.db'}"
    monkeypatch.setenv("DATABASE_URL", url)
    config = Config(str(RACINE / "alembic.ini"))
    command.upgrade(config, "0026")
    moteur = create_engine(url)
    with moteur.begin() as connexion:
        offre = connexion.exec_driver_sql(
            "INSERT INTO offre_canonique (entreprise, titre, ville, creee_le, derniere_vue_le)"
            " VALUES ('Acme', 'Data', 'Paris', '2026-12-01', '2026-12-01')"
        ).lastrowid
        for source, texte in (
            ("francetravail", "Un extrait..."),
            ("francetravail", None),
            ("credit_agricole", "Une description."),
            ("greenhouse", "Un texte complet."),
            ("linkedin", "Un texte de page."),
        ):
            connexion.exec_driver_sql(
                "INSERT INTO apparition (offre_id, source, texte, vue_le, mentions)"
                " VALUES (?, ?, ?, '2026-12-01', '[]')",
                (offre, source, texte),
            )

    command.upgrade(config, "head")

    with moteur.connect() as connexion:
        lignes = connexion.exec_driver_sql(
            "SELECT source, texte IS NOT NULL, texte_partiel FROM apparition ORDER BY id"
        ).all()
    assert [tuple(ligne) for ligne in lignes] == [
        ("francetravail", 1, 1),
        ("francetravail", 0, 0),  # sans texte : rien de partiel
        ("credit_agricole", 1, 1),
        ("greenhouse", 1, 0),
        ("linkedin", 1, 0),
    ]
    command.downgrade(config, "0026")


def test_la_migration_de_la_source_de_l_envoi_fait_relire_les_candidatures_deja_en_cache(
    tmp_path, monkeypatch
):
    url = f"sqlite:///{tmp_path / 'source_envoi.db'}"
    monkeypatch.setenv("DATABASE_URL", url)
    config = Config(str(RACINE / "alembic.ini"))
    command.upgrade(config, "0040")
    moteur = create_engine(url)
    depot = depot_factice(RACINE / "tests" / "fixtures" / "persona", tmp_path / "depot")
    with moteur.begin() as connexion:
        connexion.exec_driver_sql(
            "INSERT INTO candidature"
            " (dossier, etat, entreprise, entreprise_normalisee, intitule, envoyee_le)"
            " VALUES ('Lumen-Analytics_2026-10-14', 'envoyee', 'Lumen Analytics',"
            " 'lumen analytics', 'Data Scientist', '2026-10-14')"
        )
        connexion.exec_driver_sql(
            "INSERT INTO curseur_cache_suivi VALUES (?)", (depot.modifications_depuis(None).tete,)
        )

    command.upgrade(config, "head")
    # L'ancien worker, qui tourne encore pendant la migration, réécrit son curseur.
    with moteur.begin() as connexion:
        connexion.exec_driver_sql("DELETE FROM curseur_cache_suivi")
        connexion.exec_driver_sql(
            'INSERT INTO curseur_cache_suivi ("commit") VALUES (?)',
            (depot.modifications_depuis(None).tete,),
        )
    mettre_a_jour_cache(depot, moteur)

    with Session(moteur) as session:
        candidature = lire_candidature(session, "Lumen-Analytics_2026-10-14")
    assert candidature is not None
    assert candidature.source_envoi == "Greenhouse"
    assert candidature.importee is False
    command.downgrade(config, "0040")
