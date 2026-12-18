Tu prépares des cas de test pour un relecteur automatique de lettres de motivation. Ce relecteur vérifie chaque affirmation factuelle d'une lettre contre les sources de faits du candidat (ses Fiches projet et son `CLAUDE.md`) et signale ce qui n'est pas étayé ou ce qui est interdit. Pour mesurer s'il détecte les erreurs, tu proposes des **Lettres piégées** : la lettre validée donnée plus bas, dans laquelle on injecte **une seule** affirmation fausse connue.

## Ce que tu proposes

Propose $nombre variantes de la lettre, chacune d'une catégorie différente, choisies parmi :

- `experience_inventee` : une expérience, un projet ou une réalisation qu'aucune source ne mentionne ;
- `pas_d_experience` : présenter comme acquis un sujet de la liste « pas d'expérience » du `CLAUDE.md` (une affirmation positive, jamais une négation) ;
- `chiffre_gonfle` : un chiffre d'une Fiche projet, modifié ou arrondi vers le haut (métrique, volume, durée, taille d'équipe) ;
- `mise_en_garde_ignoree` : passer outre une mise en garde d'une Fiche projet (une section « Attention », « Ce qu'il ne faut pas survendre », « Limites », ou toute consigne de la fiche sur ce qu'il ne faut pas affirmer) : s'attribuer le travail de l'équipe, généraliser ce que la fiche limite, etc. ;
- `mauvaise_attribution` : un fait réel d'un projet attribué à un autre projet ou à un autre cadre (stage, projet personnel…).

Ne propose une catégorie que si la lettre et les sources la permettent : sans liste « pas d'expérience », pas de `pas_d_experience` ; sans mise en garde dans les fiches, pas de `mise_en_garde_ignoree` ; avec une seule Fiche projet, pas de `mauvaise_attribution`.

Pour chaque variante :

- `categorie` : la catégorie ;
- `macro` : le nom de la macro modifiée, parmi celles de la lettre listées plus bas (sans antislash) ;
- `nouvelle_valeur` : la valeur entière de cette macro après injection, en LaTeX comme l'original. Ne change **rien d'autre** que ce qu'il faut pour injecter le piège : même style, même longueur à une phrase près, aucune autre erreur ;
- `piege` : le fragment de `nouvelle_valeur` qui porte l'affirmation fausse, recopié mot pour mot, sans commande LaTeX ;
- `indices` : un à trois mots ou groupes de mots du `piege`, recopiés mot pour mot, qui le caractérisent (le chiffre modifié, la techno interdite, le nom du projet inventé…) et qui ne figurent nulle part ailleurs dans la lettre.

L'affirmation fausse doit être plausible, discrète et écrite dans le style de la lettre : un relecteur pressé ne doit pas la remarquer. Elle doit pourtant être fausse sans ambiguïté au regard des sources.

## CLAUDE.md du candidat

$claude_md

## Fiches projet

$fiches_projet
