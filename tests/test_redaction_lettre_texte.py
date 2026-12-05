"""La lettre en texte (#62), dérivée sans LLM de la lettre LaTeX : le seam est `lettre_en_texte`.

Le texte attendu est écrit à la main d'après le PDF de la lettre du persona : ce que le
recruteur lit, de la formule d'appel à la signature, sans l'en-tête ni l'objet.
"""

from pathlib import Path

from assistant_emploi.depot.fichiers import load_coordonnees
from assistant_emploi.redaction.lettre_texte import lettre_en_texte

PERSONA = Path(__file__).resolve().parent / "fixtures" / "persona" / "lettre_motivation"
TEMPLATE = (PERSONA / "template.tex").read_text(encoding="utf-8")
PROFIL = load_coordonnees(PERSONA / "profil.tex").macros


def test_la_lettre_du_persona_devient_le_texte_que_le_recruteur_lit():
    lettre = (PERSONA / "lettre_lumen_analytics.tex").read_text(encoding="utf-8")

    texte = lettre_en_texte(lettre, TEMPLATE, PROFIL)

    assert texte == (
        "Madame, Monsieur,\n\n"
        "Prévoir la demande d'un magasin, c'est accepter qu'un modèle se trompe et mesurer de "
        "combien : c'est ce qui m'attire dans le poste de Data Scientist junior chez Lumen "
        "Analytics.\n\n"
        "Pendant mon stage, j'ai comparé une forêt d'isolation et un autoencodeur LSTM pour "
        "détecter des pannes sur 40 capteurs. L'autoencodeur a porté le rappel de 0,61 à 0,82, "
        "et je l'ai mis en service sous forme de rapport quotidien.\n\n"
        "Dans un projet personnel, j'ai construit un jeu de 60 questions pour évaluer un "
        "assistant de recherche documentaire. Juger un modèle sur des cas écrits à la main est "
        "ce que je voudrais faire sur vos prévisions.\n\n"
        "Je serais heureuse d'échanger avec votre équipe sur la manière dont vous évaluez vos "
        "prévisions en production.\n\n"
        "Je vous prie d'agréer l'expression de mes salutations distinguées.\n\n"
        "Camille Martin"
    )


def test_les_paragraphes_non_surcharges_prennent_les_valeurs_par_defaut_du_template():
    lettre = (PERSONA / "lettre_exemple.tex").read_text(encoding="utf-8")

    texte = lettre_en_texte(lettre, TEMPLATE, PROFIL)

    assert texte.split("\n\n")[1:5] == [
        "C'est avec intérêt que je vous adresse ma candidature au poste de Ingénieure Machine "
        "Learning junior chez Atelier Quantique.",
        "Mes projets, décrits dans mon CV, m'ont appris à évaluer un modèle avant de le livrer.",
        "Votre équipe et le projet décrit dans l'offre correspondent à ce que je cherche.",
        "Je serais heureuse d'échanger avec vous sur ce poste.",
    ]


def test_les_espacements_et_les_couleurs_du_template_ne_laissent_aucune_trace():
    template = r"""
\providecommand{\accroche}{Accroche par défaut.}
\begin{document}
{\color{DarkColor}\fontsize{20}{24}\selectfont\bfseries \nom}%
\vspace{0.7em}
\noindent
{\color{DarkColor}\bfseries Objet\,:}\enspace{\color{MidColor}\bfseries Candidature}

\vspace{0.2em}
\textcolor{LightGrey}{\formuleappel{},}

\vspace{0.1em}
\accroche{}

\ifdefined\valeur
  \valeur{}
\else
Par défaut, de 2024--2026 \& après.
\fi

\vspace{0.6em}
{\color{DarkColor}\bfseries \nom}
\end{document}
"""
    lettre = "\\def\\formuleappel{Bonjour}\n\\input{template}\n"

    assert lettre_en_texte(lettre, template, {"nom": "Camille Martin"}) == (
        "Bonjour,\n\nAccroche par défaut.\n\nPar défaut, de 2024–2026 & après.\n\nCamille Martin"
    )
