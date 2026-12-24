"""La campagne d'évaluation du matching (#69) : le golden set synthétique du persona passé dans le
vrai pipeline d'Adéquation (Dépôt du persona par MCP), sur cassettes.

Les cassettes sont enregistrées dans le test par un modèle scripté (`campagne_support`) puis
rejouées par le socle de production : aucune cassette n'est versionnée, qu'un changement de prompt
rendrait périmée, et aucun vrai appel n'est fait.
"""

import asyncio
import json
from dataclasses import replace
from decimal import Decimal

import pytest
from campagne_support import COUT_COMPLETE, COUT_PRE_TRI, ModelesScriptes
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from pydantic_ai.messages import ModelResponse, ToolCallPart
from pydantic_ai.models.function import FunctionModel

from assistant_emploi.adequation.agents import PromptsAdequation
from assistant_emploi.config import Settings
from assistant_emploi.depot.fichiers import load_golden_set
from assistant_emploi.evaluation.campagne import Configuration, bake_off, passer_golden_set
from assistant_emploi.evaluation.langfuse_campagne import DatasetCree
from assistant_emploi.evaluation.marqueurs import Marqueurs
from assistant_emploi.evaluation.metriques import calculer_metriques
from assistant_emploi.evaluation.rapport import rapport_passe
from assistant_emploi.llm import Cassettes, Etage, JournalCouts, SocleLLM, traces_du_processus


@pytest.fixture
def golden_set(persona):
    return load_golden_set(persona / "evaluation" / "golden_set")


@pytest.fixture
def reglages(url_depot, tmp_path) -> Settings:
    return Settings(
        _env_file=None,
        llm_mode="cassette",
        llm_cassettes=tmp_path / "cassettes",
        llm_effort_triage="low",
        llm_effort_redaction="low",
        depot_api_url=url_depot,
    )


def _scripte(engine, reglages=None):
    """Un socle dont le modèle scripté remplace les vrais appels (sans cassettes)."""
    return SocleLLM(
        ModelesScriptes(),
        JournalCouts(engine),
        efforts={Etage.TRIAGE: "low", Etage.REDACTION: "low"},
    )


def enregistrer(golden_set, reglages):
    """La première campagne : un modèle scripté enregistre les cassettes."""
    scripte = ModelesScriptes()
    modeles = {
        Etage.TRIAGE: reglages.llm_modele_triage,
        Etage.REDACTION: reglages.llm_modele_redaction,
    }

    def socle_enregistreur(engine, _reglages):
        return SocleLLM(
            Cassettes(reglages.llm_cassettes, modeles, enregistreur=scripte),
            JournalCouts(engine),
            efforts={Etage.TRIAGE: "low", Etage.REDACTION: "low"},
        )

    passe = asyncio.run(
        passer_golden_set(golden_set, reglages=reglages, fabrique_socle=socle_enregistreur)
    )
    return passe, scripte


def test_la_campagne_mesure_le_golden_set_synthetique_sur_cassettes(golden_set, reglages):
    enregistrer(golden_set, reglages)  # remplit les cassettes

    passe = asyncio.run(passer_golden_set(golden_set, reglages=reglages))
    m = calculer_metriques(passe.resultats)

    # 16 Offres : 6 go (01 à 06), 10 no-go. Les chiffres se comptent sur le scénario de
    # `campagne_support` : 03 est éliminée à tort (« 3 à 5 ans » lu comme 4), 04 sort « à
    # condition », 05 « passer » ; 08 (no-go) déclenche une fausse Alerte immédiate.
    assert (m.offres, m.sans_texte_complet, m.go, m.no_go) == (16, 0, 6, 10)
    assert m.taux_fausse_elimination == pytest.approx(1 / 6)
    assert m.rappel_go == pytest.approx(4 / 6)  # 01, 02, 04 (« à condition ») et 06
    assert m.precision_alerte == 0.75  # 01, 02, 06 (go) et 08 (no-go)
    assert m.auc == pytest.approx(21 / 25)
    assert m.seuil_alerte.seuil == pytest.approx(95 / 102.5 * 100)
    assert (m.seuil_alerte.precision, m.seuil_alerte.alertes) == (1.0, 3)
    assert m.matrice[("go", "postuler")] == 3
    assert m.matrice[("go", "postuler_sous_condition")] == 1
    assert m.matrice[("go", "passer")] == 1
    assert m.matrice[("go", "eliminee")] == 1
    assert m.matrice[("no-go", "postuler")] == 1
    assert m.matrice[("no-go", "passer")] == 4
    assert m.matrice[("no-go", "eliminee")] == 5
    assert m.taux_drapeau == 0.1  # 11 (Orme) : « passer » à 87,8, sur 10 Adéquations complètes
    assert m.taux_citations_introuvables == 0.25  # 1 sur 4 citations (04)


def test_la_campagne_d_enregistrement_mesure_le_cout_et_la_latence_par_offre(golden_set, reglages):
    passe, scripte = enregistrer(golden_set, reglages)

    m = calculer_metriques(passe.resultats)

    # 10 Offres vont jusqu'à l'Adéquation complète (2 appels), les 6 éliminées au Pré-tri n'en
    # coûtent qu'un.
    assert scripte.appels == 26
    total = 16 * Decimal(str(COUT_PRE_TRI)) + 10 * Decimal(str(COUT_COMPLETE))
    assert m.cout_moyen == total / 16
    # Le coût du Pré-tri ne compte que ses appels : un par Offre, éliminée ou non.
    assert [r.cout_pre_tri for r in passe.resultats] == [Decimal(str(COUT_PRE_TRI))] * 16
    assert m.cout_pre_tri_moyen == Decimal(str(COUT_PRE_TRI))
    assert m.taux_no_go_elimines_pre_tri == 0.5  # 5 des 10 no-go (comptées sur le scénario)
    # Les 5 no-go de motif éliminatoire (12 à 16 : contrat, contrat, lieu, titre, expérience) sont
    # toutes éliminées au Pré-tri ; les 5 de motif « autre » (07 à 10) n'y sont pas.
    assert [r.motif_eliminatoire for r in passe.resultats if r.label == "no-go"].count(True) == 5
    assert m.taux_no_go_eliminatoires_elimines_pre_tri == 1.0
    assert m.latence_moyenne_ms is not None


def test_un_rejeu_sur_cassettes_donne_les_memes_metriques_sans_cout(golden_set, reglages):
    enregistree, _ = enregistrer(golden_set, reglages)

    rejouee = asyncio.run(passer_golden_set(golden_set, reglages=reglages))

    assert (
        calculer_metriques(rejouee.resultats).auc == calculer_metriques(enregistree.resultats).auc
    )
    assert [r.verdict for r in rejouee.resultats] == [r.verdict for r in enregistree.resultats]
    assert all(r.cout is None for r in rejouee.resultats)


def test_une_offre_sans_texte_complet_est_comptee_a_part(golden_set, reglages):
    atelier = next(o for o in golden_set if o.id.startswith("06_"))
    resume_seul = atelier.model_copy(
        update={"id": "17_resume_seul", "intitule": "Ingénieur MLOps (résumé seul)", "texte": ""}
    )

    passe = asyncio.run(
        passer_golden_set([atelier, resume_seul], reglages=reglages, fabrique_socle=_scripte)
    )
    m = calculer_metriques(passe.resultats)

    assert (m.offres, m.sans_texte_complet) == (1, 1)
    assert [r.sans_texte_complet for r in passe.resultats] == [False, True]


def test_une_offre_a_texte_partiel_est_evaluee_comme_en_production_et_mesuree_a_part(
    golden_set, reglages
):
    atelier = next(o for o in golden_set if o.id.startswith("06_"))
    extrait = atelier.model_copy(
        update={
            "id": "17_extrait",
            "intitule": "Ingénieur MLOps (extrait)",
            "url": None,
            "texte": "Un extrait coupé de l'annonce...",
            "texte_partiel": True,
        }
    )
    modeles = ModelesScriptes()

    def fabrique(engine, _reglages):
        return SocleLLM(
            modeles,
            JournalCouts(engine),
            efforts={Etage.TRIAGE: "low", Etage.REDACTION: "low"},
        )

    passe = asyncio.run(
        passer_golden_set([atelier, extrait], reglages=reglages, fabrique_socle=fabrique)
    )

    # L'extrait est mesuré comme le texte complet, et résumé à part.
    assert [r.sans_texte_complet for r in passe.resultats] == [False, False]
    assert [r.partiel for r in passe.resultats] == [False, True]
    m = calculer_metriques(passe.resultats)
    assert (m.offres, m.sans_texte_complet, m.partielles) == (2, 0, 1)
    assert "Dont 1 Offres à texte partiel" in rapport_passe(passe)
    avertis = [c for c in modeles.contenus if "Texte partiel" in c]
    assert len(avertis) == 1 and "Un extrait coupé de l'annonce..." in avertis[0]


def test_le_bake_off_repete_chaque_configuration_avec_ses_modeles_son_effort_et_ses_cassettes(
    golden_set, reglages
):
    vus = []

    def fabrique(engine, reglages_de_la_passe):
        vus.append(reglages_de_la_passe)
        return _scripte(engine)

    configurations = [
        Configuration("modele/a", "modele/c", "low", "low"),
        Configuration("modele/b", "modele/c", "low", "high"),
    ]

    resultats = asyncio.run(
        bake_off(
            golden_set[:2],
            configurations,
            reglages=reglages,
            repetitions=3,
            fabrique_socle=fabrique,
            prefixe_du_run="essai",
        )
    )

    assert [r.configuration for r in resultats] == configurations
    assert [len(r.passes) for r in resultats] == [3, 3]
    assert [p.nom_du_run for p in resultats[1].passes] == [
        "essai-pretri-modele/b-low-adeq-modele/c-high-r1",
        "essai-pretri-modele/b-low-adeq-modele/c-high-r2",
        "essai-pretri-modele/b-low-adeq-modele/c-high-r3",
    ]
    # Le Pré-tri tourne à l'étage triage, l'Adéquation complète à l'étage « rédaction » de la
    # passe : la campagne n'écrit aucune lettre, cet étage ne sert qu'à elle.
    assert [
        (
            v.llm_modele_triage,
            v.llm_modele_redaction,
            v.llm_effort_triage,
            v.llm_effort_redaction,
            v.llm_etage_adequation,
        )
        for v in vus
    ] == (
        [("modele/a", "modele/c", "low", "low", "redaction")] * 3
        + [("modele/b", "modele/c", "low", "high", "redaction")] * 3
    )
    # Une cassette ne garde qu'un effort : un dossier par couple d'efforts sous `LLM_CASSETTES`,
    # nommé par l'effort commun quand les deux passes ont le même (les cassettes déjà
    # enregistrées restent valables), sinon `<effort pré-tri>-<effort adéquation>`.
    assert [v.llm_cassettes for v in vus] == (
        [reglages.llm_cassettes / "low"] * 3 + [reglages.llm_cassettes / "low-high"] * 3
    )
    marqueurs = resultats[1].passes[0].marqueurs
    assert (marqueurs.modele_pre_tri, marqueurs.effort_pre_tri) == ("modele/b", "low")
    assert (marqueurs.modele_adequation, marqueurs.effort_adequation) == ("modele/c", "high")
    assert resultats[0].dispersion["rappel_go"].ecart_type == 0.0  # un rejeu scripté ne varie pas


def test_chaque_offre_a_sa_trace_d_experience_marquee_du_run_des_prompts_des_modeles_et_efforts(
    golden_set, reglages
):
    exporteur = InMemorySpanExporter()
    lumen = golden_set[0]

    with traces_du_processus(reglages, exporteur=exporteur):
        passe = asyncio.run(
            passer_golden_set(
                [lumen],
                reglages=reglages,
                fabrique_socle=_scripte,
                nom_du_run="essai-low",
                dataset=DatasetCree(nom="golden-set-x", id="dataset-1"),
            )
        )

    spans = exporteur.get_finished_spans()
    [racine] = [s for s in spans if s.name == "evaluation_matching"]
    attributs = racine.attributes
    assert attributs["session.id"] == "essai-low"
    assert attributs["langfuse.trace.metadata.id_golden"] == lumen.id
    assert attributs["langfuse.trace.metadata.label"] == "go"
    assert attributs["langfuse.trace.metadata.modele_pre_tri"] == reglages.llm_modele_triage
    assert attributs["langfuse.trace.metadata.effort_pre_tri"] == "low"
    assert attributs["langfuse.trace.metadata.version_prompt_pre_tri"] == "v2"
    assert attributs["langfuse.trace.metadata.modele_adequation"] == reglages.llm_modele_redaction
    assert attributs["langfuse.trace.metadata.effort_adequation"] == "low"
    assert attributs["langfuse.trace.metadata.version_prompt_adequation"] == "v5"
    assert set(attributs["langfuse.trace.tags"]) == {
        "campagne-matching",
        f"modele-pre-tri:{reglages.llm_modele_triage}",
        "effort-pre-tri:low",
        f"modele-adequation:{reglages.llm_modele_redaction}",
        "effort-adequation:low",
        "prompt:v2+v5",
    }
    # Le lien trace <-> expérience de Langfuse v4 : des attributs OTel d'expérience (le POST
    # `dataset-run-items` n'écrit plus rien en mode `events_only`).
    assert attributs["langfuse.experiment.name"] == "essai-low"
    assert attributs["langfuse.experiment.dataset.id"] == "dataset-1"
    assert attributs["langfuse.experiment.item.id"] == f"golden-set-x:{lumen.id}"
    assert attributs["langfuse.experiment.item.expected_output"] == '{"label": "go"}'
    assert attributs["langfuse.experiment.item.root_observation_id"] == format(
        racine.context.span_id, "016x"
    )
    assert attributs["langfuse.experiment.metadata.modele_adequation"] == (
        reglages.llm_modele_redaction
    )
    assert attributs["langfuse.environment"] == "sdk-experiment"
    # La comparaison des items d'une expérience lit l'entrée et la sortie sur la ligne racine :
    # ni le texte de l'Offre, ni le Label (déjà en sortie attendue).
    assert json.loads(attributs["langfuse.observation.input"]) == {
        "id_golden": lumen.id,
        "intitule": lumen.intitule,
        "entreprise": lumen.entreprise,
    }
    sortie = json.loads(attributs["langfuse.observation.output"])
    assert sortie == {
        "verdict": "postuler",
        "score": passe.resultats[0].score,
        "elimination": None,
        "alerte_immediate": True,
    }
    assert lumen.texte[:30] not in attributs["langfuse.observation.input"]
    experiment_id = attributs["langfuse.experiment.id"]
    # Les appels du pipeline, dans la même trace, portent les mêmes attributs : Langfuse range
    # les observations à plat et en tire coût et latence de l'expérience.
    enfants = [s for s in spans if s.context.trace_id == racine.context.trace_id and s != racine]
    assert enfants
    for enfant in enfants:
        assert enfant.attributes["langfuse.experiment.id"] == experiment_id
        assert enfant.attributes["session.id"] == "essai-low"
    assert passe.marqueurs == Marqueurs.depuis_reglages(reglages)
    # La passe garde de quoi noter l'Offre et le run dans Langfuse après coup.
    assert passe.resultats[0].trace_id == format(racine.context.trace_id, "032x")
    assert passe.resultats[0].span_racine_id == format(racine.context.span_id, "016x")
    assert passe.experience_id == experiment_id


def test_la_passe_garde_le_seuil_d_alerte_immediate_actuel_du_depot(golden_set, reglages):
    passe = asyncio.run(
        passer_golden_set(golden_set[:1], reglages=reglages, fabrique_socle=_scripte)
    )

    assert passe.seuil_alerte_immediate_actuel == 80  # attentes.yaml du persona


def test_un_modele_du_bake_off_peut_imposer_son_hebergeur_sans_repli(reglages):
    base = reglages.model_copy(
        update={"llm_fournisseurs_triage": ["anthropic"], "llm_fournisseurs_redaction": ["openai"]}
    )

    passe = Configuration("deepseek/flash@deepinfra", "openai/luna", "low", "low").reglages(base)

    # Le modèle part sans son hébergeur ; l'hébergeur est le seul fournisseur de son étage, sans
    # repli : une panne de DeepInfra ne doit pas envoyer le Profil à un autre hébergeur.
    assert (passe.llm_modele_triage, passe.llm_fournisseurs_triage) == (
        "deepseek/flash",
        ["deepinfra"],
    )
    # Sans hébergeur, le fournisseur d'origine du modèle, quels que soient les réglages du worker.
    assert (passe.llm_modele_redaction, passe.llm_fournisseurs_redaction) == ("openai/luna", None)
    assert passe.llm_fournisseurs_repli is False


def test_sans_hebergeur_impose_le_bake_off_garde_le_repli_du_worker(reglages):
    passe = Configuration("anthropic/haiku", "openai/luna", "low", "low").reglages(reglages)

    assert passe.llm_fournisseurs_triage is None
    assert passe.llm_fournisseurs_repli is reglages.llm_fournisseurs_repli


def test_les_marqueurs_nomment_l_hebergeur_impose(reglages):
    passe = Configuration("deepseek/flash@deepinfra", "openai/luna", "high", "high").reglages(
        reglages
    )

    marqueurs = Marqueurs.depuis_reglages(passe)

    assert marqueurs.modele_pre_tri == "deepseek/flash@deepinfra"
    assert marqueurs.modele_adequation == "openai/luna"
    assert marqueurs.nom_du_run("essai", 1) == (
        "essai-pretri-deepseek/flash@deepinfra-high-adeq-openai/luna-high-r1"
    )


class _JournalEspion(JournalCouts):
    """Le journal des coûts, qui garde aussi (tâche, effort) de chaque appel : la base jetable de la
    campagne est effacée à la fin de la passe."""

    def __init__(self, engine, vus):
        super().__init__(engine)
        self._vus = vus

    def enregistrer(self, appel, cout, **options):
        self._vus.append((appel.tache, appel.effort))
        super().enregistrer(appel, cout, **options)


def test_la_campagne_envoie_l_effort_propre_de_l_adequation_et_le_nomme_dans_ses_marqueurs(
    golden_set, reglages
):
    vus = []

    def fabrique(engine, r):
        return SocleLLM(
            ModelesScriptes(),
            _JournalEspion(engine, vus),
            efforts={Etage.TRIAGE: r.llm_effort_triage, Etage.REDACTION: r.llm_effort_redaction},
        )

    base = reglages.model_copy(
        update={
            "llm_etage_adequation": "triage",
            "llm_effort_triage": "low",
            "llm_effort_adequation": "high",
        }
    )

    passe = asyncio.run(passer_golden_set(golden_set[:1], reglages=base, fabrique_socle=fabrique))

    assert vus == [("pre_tri", "low"), ("adequation_complete", "high")]
    assert (passe.marqueurs.effort_pre_tri, passe.marqueurs.effort_adequation) == ("low", "high")


class _PreTriRenomme(ModelesScriptes):
    """Un Pré-tri dont le prompt porte un autre nom : le scénario le joue comme `pre_tri`."""

    def modele(self, etage, prompt):
        return super().modele(
            etage, replace(prompt, nom="pre_tri") if prompt.nom == "pre_tri_court" else prompt
        )


def test_le_cout_du_pre_tri_suit_le_prompt_de_pre_tri_du_pipeline_de_la_passe(golden_set, reglages):
    defaut = PromptsAdequation.par_defaut()
    prompts = PromptsAdequation(
        pre_tri=replace(defaut.pre_tri, nom="pre_tri_court"), complete=defaut.complete
    )

    passe = asyncio.run(
        passer_golden_set(
            golden_set[:2],
            reglages=reglages,
            prompts=prompts,
            fabrique_socle=lambda engine, _r: SocleLLM(
                _PreTriRenomme(), JournalCouts(engine), efforts={Etage.TRIAGE: "low"}
            ),
        )
    )

    assert [r.cout_pre_tri for r in passe.resultats] == [Decimal(str(COUT_PRE_TRI))] * 2


def test_l_effort_propre_de_l_adequation_est_celui_que_les_marqueurs_nomment(reglages):
    # Adéquation complète à l'étage triage (Haiku) : `LLM_EFFORT_ADEQUATION` ne vaut que pour elle.
    base = reglages.model_copy(
        update={
            "llm_etage_adequation": "triage",
            "llm_effort_triage": "low",
            "llm_effort_adequation": "high",
        }
    )

    marqueurs = Marqueurs.depuis_reglages(base)

    assert (marqueurs.effort_pre_tri, marqueurs.effort_adequation) == ("low", "high")
    sans = Marqueurs.depuis_reglages(base.model_copy(update={"llm_effort_adequation": None}))
    assert (sans.effort_pre_tri, sans.effort_adequation) == ("low", "low")


def test_le_bake_off_ignore_l_effort_propre_de_l_adequation_du_worker(reglages):
    worker = reglages.model_copy(update={"llm_effort_adequation": "medium"})

    passe = Configuration("modele/a", "modele/c", "low", "high").reglages(worker)

    assert passe.llm_effort_adequation is None  # l'effort de la configuration seul compte
    assert Marqueurs.depuis_reglages(passe).effort_adequation == "high"


class _SortieInvalide(ModelesScriptes):
    """Le modèle de l'Adéquation complète rend une sortie que le schéma refuse, même relancé :
    ce qu'a fait Mistral Small au calibrage (« inconnu » pour le contrat, puis une clé abîmée)."""

    def modele(self, etage, prompt):
        if prompt.nom == "pre_tri":
            return super().modele(etage, prompt)

        def repondre(messages, info):
            self.appels += 1
            return ModelResponse(
                parts=[ToolCallPart(info.output_tools[0].name, {"champs": {"contrat": "inconnu"}})],
                model_name="scripte/invalide",
                provider_details={"cost": COUT_COMPLETE},
            )

        return FunctionModel(repondre, model_name="scripte/invalide")


def test_une_sortie_invalide_compte_comme_echec_de_sortie_sans_arreter_la_passe(
    golden_set, reglages
):
    modeles = _SortieInvalide()

    passe = asyncio.run(
        passer_golden_set(
            golden_set,
            reglages=reglages,
            fabrique_socle=lambda engine, _r: SocleLLM(
                modeles,
                JournalCouts(engine),
                efforts={Etage.TRIAGE: "low", Etage.REDACTION: "low"},
            ),
        )
    )

    # Toutes les Offres sont passées : celles que le Pré-tri élimine sont mesurées, les autres
    # échouent à l'Adéquation complète, avec leurs appels payés (Pré-tri, essai et relance).
    assert len(passe.resultats) == len(golden_set)
    echecs = [r for r in passe.resultats if r.echec_sortie]
    eliminees = [r for r in passe.resultats if r.elimination == "pre_tri"]
    assert echecs and eliminees
    assert len(echecs) + len(eliminees) == len(golden_set)
    assert all(r.verdict is None for r in echecs)
    assert {r.cout for r in echecs} == {Decimal(str(COUT_PRE_TRI + 2 * COUT_COMPLETE))}
    assert calculer_metriques(passe.resultats).echecs_sortie == len(echecs)


def test_sans_traces_exportees_la_passe_n_a_ni_trace_ni_experience(golden_set, reglages):
    passe = asyncio.run(
        passer_golden_set(
            golden_set[:1], reglages=reglages, fabrique_socle=_scripte, nom_du_run="essai"
        )
    )

    assert passe.resultats[0].trace_id is None
    assert passe.resultats[0].span_racine_id is None
    assert passe.experience_id is not None  # le run est nommé, même sans traces


def test_le_bake_off_appelle_noter_apres_chaque_passe(golden_set, reglages):
    notees = []

    resultats = asyncio.run(
        bake_off(
            golden_set[:2],
            [Configuration("modele/a", "modele/c", "low", "low")],
            reglages=reglages,
            repetitions=2,
            fabrique_socle=_scripte,
            prefixe_du_run="essai",
            noter=notees.append,
        )
    )

    assert notees == resultats[0].passes
    assert [p.nom_du_run for p in notees] == [
        "essai-pretri-modele/a-low-adeq-modele/c-low-r1",
        "essai-pretri-modele/a-low-adeq-modele/c-low-r2",
    ]
    assert len({p.experience_id for p in notees}) == 2
