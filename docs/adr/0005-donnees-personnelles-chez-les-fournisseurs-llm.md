# Les fournisseurs LLM ne gardent rien et ne reçoivent que des jetons à la place des données personnelles

Le Profil, les Fiches projet, les lettres passées et les emails reçus partent chez les fournisseurs LLM via OpenRouter. C'est le seul canal de sortie que l'ADR 0004 ne contrôlait pas ([#120](https://github.com/Zameloth/assistant_emploi/issues/120)). Deux règles s'y ajoutent.

**Pas de rétention.** Chaque requête porte `provider.data_collection: "deny"` (pas de fournisseur qui garde les prompts ou s'en sert pour l'entraînement) et `provider.zdr: true` (seulement des endpoints Zero Data Retention). OpenRouter filtre les endpoints avant de router : le repli (`allow_fallbacks`) ne contourne pas la règle, et sans endpoint conforme la requête échoue.

**Pseudonymisation.** Ce qui ne sert pas au jugement est remplacé par un jeton avant l'appel, puis remis à sa vraie valeur dans ce que le modèle rend : le nom et le prénom du candidat, son email, son téléphone, ses identifiants LinkedIn et GitHub, et, s'ils figurent dans le Profil, sa date de naissance, sa nationalité, sa situation familiale et son âge. Le Socle LLM le fait pour tous les agents (`llm.pseudonymes.ModelePseudonymise`). Les valeurs sont lues au Dépôt (`profil.tex` et Profil, relus au plus toutes les 10 minutes). Le classement des emails masque en plus la partie locale de l'adresse de l'expéditeur, le nom du recruteur et les numéros de téléphone ; le domaine reste, il sert au rattachement. Restent en clair, parce que le jugement en a besoin : les écoles, les entreprises, les dates d'expérience (ce sont des durées) et la ville (pour la distance).

## Fournisseurs disponibles par étage (relevé du 2026-12-23, `GET /api/v1/endpoints/zdr`)

| Modèle | Étage | Endpoints ZDR | Absent |
|---|---|---|---|
| `anthropic/claude-haiku-5.5` | `triage` | Google Vertex (`google-vertex/global`), Amazon Bedrock | Anthropic en direct, Azure, Claude Platform on AWS |
| `anthropic/claude-sonnet-5.5` | `redaction` | Google Vertex (`google-vertex/global`), Amazon Bedrock | Anthropic en direct, Azure, Claude Platform on AWS |
| `deepseek/deepseek-v4.1-flash` (bake-off #69) | – | DeepInfra (`deepinfra/fp8`) et une quarantaine d'autres | – |
| `mistralai/mistral-5-flash`, `mistral-5-nano` (bake-off #69) | – | Mistral (`mistral/zdr`) | `mistral/contributor` |

Le prix est le même chez Vertex, Bedrock et Anthropic, en entrée, en sortie et en cache. Un modèle `anthropic/…` est donc routé par défaut vers `google-vertex` puis `amazon-bedrock` (`ORDRE_PAR_AUTEUR`), un ordre fixe pour que le cache de prompt se relise (#69). `LLM_FOURNISSEURS_*` peut toujours imposer un autre ordre, et `zdr` filtre de toute façon.

## Considered Options

- **`data_collection: deny` seul** : rejeté. Il écarte les fournisseurs qui collectent les prompts, sans garantir qu'aucun ne les garde un temps ; ZDR ne coûte rien de plus ici.
- **`zdr` en réglage désactivé par défaut** : rejeté. La règle est faite pour ne pas être oubliée.
- **Anonymiser (sans retour aux vraies valeurs)** : rejeté. La lettre et les réponses de formulaire doivent porter le vrai nom ; on garde la correspondance côté code.
- **Masquer aussi les entreprises et les écoles** : rejeté. L'Adéquation et la rédaction en ont besoin.

## Consequences

- Les outils de la façade MCP n'offrent plus `lire_coordonnees`, et leurs descriptions ne nomment personne. Les coordonnées sont posées par le code : par les templates (`profil.tex`, `cv_main.tex`) dans les brouillons compilés, par les Champs usuels dans les formulaires.
- Les arguments d'un appel d'outil sont démasqués avant l'exécution : un brouillon écrit par `ecrire_lettre` porte le vrai nom. Un jeton que le modèle invente ou abîme (`[[ NOM ]]`) reste dans le texte et la vérification `jetons` le signale.
- Les traces Langfuse sont prises autour de l'agent : elles gardent les vraies valeurs, et restent sur le tailnet (ADR 0004).
- Une Offre n'est pas un Profil : on n'y cherche pas les valeurs du candidat (« fondée il y a 27 ans » reste). Seul le recruteur y devient un jeton : son nom quand un libellé le présente (« Contact : », « Recruteur : », « Hiring manager: »…) ou que son adresse le dit (`julie.morel@…`), son email, ses numéros. Le code marque l'Offre dans le message (`en_clair`, au Pré-tri, à l'Adéquation complète, à la rédaction et aux Réponses de formulaire). Une page capturée pour l'extraction est marquée `page_capturee` : son recruteur et le candidat y sont masqués, car le bandeau d'une page connectée peut nommer le candidat. La Passe de vérification ne reçoit pas le texte de l'Offre ; elle le passe marqué `recruteurs_de`, que le Socle LLM lit pour reconnaître le recruteur, puis retire du message. Seuls les Pièges anti-IA de l'Offre partent, marqués `en_clair` ([#121](https://github.com/Zameloth/assistant_emploi/issues/121)). Les recruteurs sont appris sur toute la requête avant tout masquage, numérotés dans l'ordre où ils apparaissent (`[[RECRUTEUR]]`, `[[RECRUTEUR2]]`, `[[CONTACT]]`, `[[NUMERO]]`), et masqués partout, avant le candidat : une recruteuse « Camille Durand » reste un seul jeton. Ils sont démasqués comme ceux du candidat : une lettre « À l'attention de » porte le vrai nom. Un recruteur nommé seulement dans les exemples d'un autre Dossier (Réponses validées) n'est pas connu, et part en clair. Un nom présenté par un libellé qui n'est pas une personne (« Recruteur : Lumen Analytics ») devient aussi un jeton. Hors des Offres, le remplacement est littéral. Le nom d'un recruteur n'est connu que par la partie locale de son adresse : derrière une adresse générique (`rh@…`), un nom en signature reste en clair.
- Le changement de requêtes a obligé à réenregistrer les cassettes qui contenaient le persona. Le routage, lui, ne fait pas partie de la clé d'une cassette.
- Si Vertex et Bedrock tombent ensemble, les étages Claude échouent au lieu de partir chez un fournisseur qui garde les données.
