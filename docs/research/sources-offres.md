# Sources d'Offres d'emploi accessibles

> Recherche pour l'issue #2. Date : 2026-12-01. Contexte : CDI AI Engineer à Paris, assistant auto-hébergé (homelab, Python), pas de SaaS mais coûts d'API acceptables.
>
> Légende fiabilité : **[vérifié]** = constaté dans la doc officielle ou par un appel réel le 2026-12-01 ; **[secondaire]** = source tierce, à confirmer ; **[à vérifier]** = hypothèse à valider sur un échantillon réel.

## 1. Synthèse

| Source | Voie recommandée | Description complète ? | Risque CGU |
|---|---|---|---|
| LinkedIn | Emails d'alerte (IMAP/Gmail) | Non (titre, entreprise, lieu, lien) | Faible (lecture de sa propre boîte mail) |
| WTTJ | Emails d'alerte + ATS de l'entreprise | Non dans l'email ; oui via l'ATS | Faible / nul |
| HelloWork | Emails d'alerte | Non dans l'email [à vérifier] | Faible |
| Indeed | Emails d'alerte | Non (extrait au mieux) | Faible |
| France Travail | Emails d'alerte (API suspendue) ; demande d'accès API en parallèle | Oui via API si accès obtenu | Nul via API |
| Pages carrière (Greenhouse, Lever, Ashby, SmartRecruiters, Workable, Teamtailor, Recruitee) | API publiques JSON, liste d'entreprises cibles | Oui | Nul (API publiques prévues pour la diffusion) |
| Agrégateurs (Adzuna, Google Jobs via SerpApi) | Optionnel, en complément | Extrait seulement | Faible à modéré |
| Scraping (JobSpy, etc.) | À éviter pour LinkedIn/WTTJ/HelloWork/Indeed | Oui | Élevé (CGU + droit sui generis) |

Idée centrale : **les emails d'alerte servent de détecteur** (savoir qu'une Offre existe), **les API ATS publiques servent d'enrichisseur** (récupérer la description complète), puisque la plupart des Offres AI/ML parisiennes publiées sur LinkedIn ou WTTJ renvoient vers un ATS (Greenhouse, Lever, Ashby…) qui expose la même Offre via une API publique.

## 2. Cadre juridique (France / UE)

- **CGU des plateformes** : toutes les Sources prioritaires interdisent l'extraction automatisée (détail par Source ci-dessous). Violer les CGU expose surtout à la fermeture du compte (grave pour LinkedIn, qui est aussi le canal de candidature et de réseau) et à une action contractuelle.
- **Droit sui generis du producteur de base de données** (Directive 96/9/CE, transposée aux art. L. 341-1 et s. du Code de la propriété intellectuelle) : protège contre l'extraction ou la réutilisation d'une partie substantielle, ou répétée et systématique, d'une base. La CJUE l'a appliqué précisément à un site d'**offres d'emploi** indexé par un moteur de recherche spécialisé (CJUE, 3 juin 2021, *CV-Online Latvia c. Melons*, C-762/19, ECLI:EU:C:2021:434) : il y a atteinte si l'extraction compromet l'investissement du producteur. HelloWork invoque explicitement ces articles dans ses CGU (art. 9.3). [secondaire pour le résumé de l'arrêt : [SCL](https://www.scl.org/12290-cjeu-search-engine-copying-of-databases-infringes-sui-generis-right-where-it-adversely-affects-database-maker-investment/), [Bird & Bird](https://www.twobirds.com/en/insights/2021/uk/cv-online-latvia-cjeu-complicates-the-enforcement-of-database-rights)]
- **Pénal** : l'art. 323-3 du Code pénal réprime l'extraction frauduleuse de données d'un système de traitement automatisé ; le risque est surtout théorique pour un usage personnel à faible volume, mais devient réel si l'on contourne des protections (anti-bot, comptes multiples, proxies).
- **RGPD** : les Offres contiennent parfois des données personnelles (nom du recruteur). Un usage strictement personnel relève de l'exemption domestique (art. 2.2.c RGPD). La CNIL a publié en 2025 des fiches sur le moissonnage, qui rappellent de respecter les limitations posées par les sites (robots.txt, CGU) ; elles visent surtout l'entraînement d'IA. [[CNIL, focus moissonnage](https://www.cnil.fr/fr/focus-interet-legitime-collecte-par-moissonnage)]
- **Contentieux récents** (illustrent l'agressivité des plateformes) : LinkedIn a gagné sur le terrain contractuel contre hiQ Labs (2022, après des années de procédure) ; Google poursuit SerpApi depuis décembre 2025 pour contournement de ses protections anti-scraping ([blog Google](https://blog.google/technology/safety-security/serpapi-lawsuit/)).

Conclusion juridique : lire **ses propres emails** et appeler des **API publiées pour la diffusion** (ATS) est sans risque ; scraper les job boards est contraire aux CGU dans tous les cas et juridiquement exposé dans l'UE (droit sui generis), même si le risque réel pour un particulier à faible volume est surtout la perte du compte.

## 3. Par Source prioritaire

### 3.1 LinkedIn

- **API officielle** : aucune API de recherche d'Offres pour les particuliers. La *Job Posting API* sert aux ATS partenaires à **publier** des Offres, et l'accès passe par un formulaire de partenariat Talent Solutions. [[Microsoft Learn, Job Posting API](https://learn.microsoft.com/en-us/linkedin/talent/job-postings/api/overview)] [vérifié]
- **CGU** : la User Agreement §8.2 interdit de « développer, soutenir ou utiliser des logiciels, appareils, scripts, robots ou tout autre moyen » (crawlers, extensions de navigateur inclus) pour scraper ou copier les Services, ainsi que les bots et méthodes automatisées non autorisées. Droit irlandais pour les utilisateurs UE, sous réserve des protections impératives du consommateur. [[User Agreement](https://www.linkedin.com/legal/user-agreement)] Le robots.txt rappelle que tout accès automatisé sans permission expresse est « strictly prohibited ». [vérifié]
- **Emails d'alerte** : jusqu'à 20 alertes, fréquence quotidienne ou hebdomadaire, par email et/ou notification. [[Aide LinkedIn](https://www.linkedin.com/help/linkedin/answer/a511279)] [vérifié]
  - Contenu : liste d'Offres avec **intitulé, entreprise, lieu** et un lien `https://www.linkedin.com/comm/jobs/view/<id numérique>` ; **pas de description complète**. [[analyse d'un email LinkedIn](https://wooduk.github.io/portfolio/lifilter)] [secondaire ; à vérifier sur un email réel, champs possibles en plus : « Easy Apply », nombre de candidats, salaire]
  - L'ID numérique est un identifiant stable, utile pour la déduplication.
- **Scraping** (JobSpy utilise les pages « guest » de LinkedIn) : techniquement faisable, réponses 429 dès les rafales selon le README de JobSpy ([JobSpy](https://github.com/speedyapply/JobSpy)) ; contraire aux CGU ; **risque de perte du compte personnel** si on le fait connecté.
- **Recommandation** : emails d'alerte uniquement. Pour la description complète, chercher l'Offre dans l'ATS de l'entreprise (§4) ; sinon, Théo ouvre le lien manuellement, ou l'assistant évalue l'Adéquation sur les seuls champs de l'email en signalant l'incertitude.

### 3.2 Welcome to the Jungle (WTTJ)

- **API officielle** : aucune API publique de recherche pour les candidats. WTTJ édite aussi un ATS (« Welcome Kit » / Welcome ATS) destiné aux recruteurs. [[aide WTTJ](https://help.welcometothejungle.com/en/how-to-create-job-post-in-welcome-ats)]
- **CGU** (version du 27 avril 2026), art. 10 : interdiction de « développer, soutenir ou utiliser tout logiciel, dispositif, script, robot ou tout autre moyen » d'extraction automatisée ; seule exception, une autorisation révocable aux moteurs de recherche publics pour l'indexation. Art. 19 : licence limitée à un usage personnel, droits sur les bases de données réservés. [[CGU WTTJ](https://www.welcometothejungle.com/fr/pages/terms)] [vérifié]
- **Emails d'alerte** : WTTJ propose des alertes sur recherche sauvegardée ; leur contenu exact (titre, entreprise, contrat, lieu, lien) n'est pas documenté publiquement. [à vérifier sur un email réel]
- **Particularité utile** : beaucoup d'entreprises tech/IA sur WTTJ utilisent un ATS tiers (Lever, Greenhouse, Ashby…) ou affichent leurs Offres WTTJ sur leur propre page carrière ; la même Offre est donc souvent récupérable légalement à la source.
- **Scraping** : WTTJ s'appuie sur un moteur de recherche côté client (index exposé au front), souvent exploité par des scrapers tiers [à vérifier] ; c'est de toute façon contraire à l'art. 10 des CGU.
- **Recommandation** : emails d'alerte + suivi direct des ATS des entreprises repérées sur WTTJ.

### 3.3 HelloWork

- **API officielle** : aucune pour les candidats.
- **CGU** : les plus explicites. Art. 1 : « Les systèmes automatisés ou un logiciel accédant au Site sont expressément considérés comme des utilisateurs non légitimes ». Art. 9.2 : interdiction d'utiliser des systèmes automatisés pour extraire des données (web scraping, screen scraping nommés), sauf licence écrite. Art. 9.3 : invoque les art. L. 342-1 et s. CPI (droit du producteur de base de données). Art. 6 : usage commercial réservé à HelloWork. Les « Notifications » (email, SMS, push) font partie du service candidat (art. 1, 5.2). [[CGU HelloWork](https://www.hellowork-group.com/fr/legal/cgu-hellowork/)] [vérifié]
- **JobSpy** supporte désormais HelloWork ([JobSpy](https://github.com/speedyapply/JobSpy)) ; c'est un scraping contraire aux CGU ci-dessus.
- **Emails d'alerte** : existent (« alerte emploi » par email), contenu non documenté publiquement. [à vérifier]
- **Recommandation** : emails d'alerte. HelloWork est surtout utile pour les Offres d'ESN/cabinets et de PME qui ne publient pas ailleurs ; la description complète se consulte manuellement.

### 3.4 Indeed

- **API officielle** : l'ancienne Publisher API (recherche d'Offres) n'est plus proposée ; les API Indeed actuelles visent les employeurs/ATS, et leur usage est plafonné et surveillé (« We monitor and limit API usage… »). [[Indeed legal](https://www.indeed.com/legal)] [vérifié pour les clauses ; la fin de la Publisher API est de notoriété publique mais non retrouvée dans une page officielle datée]
- **CGU** : interdisent l'automatisation d'Indeed Apply et le scraping (« scraping the database… is strictly prohibited » dans la partie Smart Sourcing). [[Indeed legal](https://www.indeed.com/legal)] [vérifié] Le robots.txt de fr.indeed.com interdit notamment `/emploi/` à tous les robots. [vérifié]
- **Emails d'alerte** : quotidien ou hebdomadaire, **email uniquement**, envoyé seulement s'il y a de nouvelles Offres ; une alerte « lieu exact » peut inclure des Offres dans un rayon d'environ 40 km. Expéditeurs : indeed.com, indeedemail.com, indeedmail.com. [[aide Indeed alertes](https://www.indeed.com/help/job-seekers/articles/204488890-starting-stopping-and-managing-job-alerts), [vérifier les emails Indeed](https://uk.indeed.com/help/job-seekers/articles/211829163-how-to-verify-emails-from-indeed)] [vérifié]
  - Contenu : titre, entreprise, lieu, parfois salaire et un court extrait ; lien contenant la clé d'Offre `jk=<hex>` (identifiant unique Indeed). [secondaire, à vérifier] Les liens passent souvent par un redirecteur de tracking : extraire `jk` avant de suivre le lien.
- **Recommandation** : emails d'alerte. Indeed apporte surtout des doublons d'Offres déjà vues ailleurs (Indeed agrège les pages carrière) : priorité basse.

### 3.5 France Travail

- **API Offres d'emploi v2** : historiquement gratuite, OAuth2 *client credentials* (scope `api_offresdemploiv2`), recherche `https://api.francetravail.io/partenaire/offresdemploi/v2/offres/search` (filtres `motsCles`, `commune`, `departement`, `typeContrat`, `minCreationDate`…), 150 résultats par page et 1 150 max par requête, **10 appels/s**, description complète et code ROME. [[jobspipe](https://jobspipe.dev/blog/france-travail-api.md)] [secondaire pour les détails techniques]
- **Statut actuel [vérifié via l'API data.gouv.fr, 2026-12-01]** : « L'API Offre d'emploi de France Travail n'est actuellement plus exposée sur www.francetravail.io le temps d'une analyse des modalités de distribution et de réutilisation du service », à la suite d'« usages automatisés massifs par certaines solutions d'intelligence artificielle ». Accès « restreint », sur demande via le [formulaire de contact](https://francetravail.io/contact). [[data.gouv.fr, API Offres d'emploi](https://www.data.gouv.fr/dataservices/api-offres-demploi)]
- **Contenu** : les Offres collectées par France Travail **et ses partenaires** (dont des job boards ayant consenti), donc nombreux doublons ; pour l'AI Engineer à Paris, volume utile modeste.
- **Alertes** : l'espace candidat propose des recherches enregistrées avec alertes email. [à vérifier : contenu de l'email]
- **Recommandation** : envoyer une demande d'accès (usage personnel, faible volume) ; en attendant, alertes email. Priorité basse pour ce profil.

## 4. Pages carrière via les API publiques des ATS (la meilleure source de descriptions complètes)

Toutes ces API sont **publiques, sans authentification, en JSON**, conçues pour que les entreprises affichent leurs Offres sur leur site : aucune question de CGU. Elles nécessitent en revanche une **liste d'entreprises cibles** (slug par ATS), à constituer à la main puis enrichir au fil des emails d'alerte.

| ATS | Endpoint liste | Description dans la liste ? | Champs notables | Statut |
|---|---|---|---|---|
| Greenhouse | `GET https://boards-api.greenhouse.io/v1/boards/{token}/jobs?content=true` | Oui avec `content=true` | `id`, `title`, `updated_at`, `location`, `absolute_url`, `departments`, `offices` ; `first_published` dans le détail | [vérifié] doc + appel (dataiku → 200) [[doc](https://docs.greenhouse.io/job-board.html)] |
| Lever | `GET https://api.lever.co/v0/postings/{site}?mode=json` (UE : `api.eu.lever.co`) | Oui (HTML + texte) | `categories` (lieu, équipe, contrat), `workplaceType`, `salaryRange`, `hostedUrl`, `lists` | [vérifié] doc [[postings-api](https://github.com/lever/postings-api)] |
| Ashby | `GET https://api.ashbyhq.com/posting-api/job-board/{board}?includeCompensation=true` | Oui (`descriptionHtml`, `descriptionPlain`) | `publishedAt`, `employmentType`, `workplaceType`, `isRemote`, `address`, `compensation` | [vérifié] doc + appels (photoroom, hcompany → 200) [[doc](https://developers.ashbyhq.com/docs/public-job-posting-api)] |
| SmartRecruiters | `GET https://api.smartrecruiters.com/v1/companies/{id}/postings` | Non (détail via `/postings/{id}`) | `releasedDate`, `location`, `typeOfEmployment`, `experienceLevel`, `ref` | [vérifié] appel sans clé (ubisoft2 → 200) ; la doc officielle mentionne aussi un mode authentifié pour les Offres internes |
| Workable | `GET https://apply.workable.com/api/v1/widget/accounts/{account}` | Non (titre, lieu, dates, URL) | `shortcode`, `published_on`, `telecommuting`, `employment_type` | [vérifié] appel (huggingface → 200) ; endpoint « widget » non documenté officiellement |
| Teamtailor | flux `https://{entreprise}.teamtailor.com/jobs.rss` | Selon flux | — | [secondaire] |
| Recruitee | `https://{entreprise}.recruitee.com/api/offers/` | Oui | — | [secondaire] ; doc Recruitee contradictoire sur l'auth |

- **Fraîcheur** : temps réel (c'est la source primaire). Un polling toutes les 1 à 6 h est largement suffisant et reste poli ; aucune limite chiffrée n'est documentée (« may be rate limited »).
- **Coût** : nul. **Fragilité** : faible (API stables, versionnées) ; le seul entretien est la liste des slugs.
- **Découverte des slugs** : l'URL de candidature d'une Offre LinkedIn/WTTJ pointe souvent vers `job-boards.greenhouse.io/<slug>`, `jobs.lever.co/<slug>`, `jobs.ashbyhq.com/<slug>`… ; l'assistant peut ajouter automatiquement l'entreprise à la liste suivie dès qu'il voit un tel lien.
- **Données structurées** : beaucoup de pages carrière exposent aussi un bloc JSON-LD `schema.org/JobPosting` (`title`, `hiringOrganization`, `datePosted`, `validThrough`, `jobLocation`, `employmentType`, `baseSalary`) — utile pour les pages carrière « maison ». [[schema.org](https://schema.org/JobPosting)]

## 5. Agrégateurs et bibliothèques

- **Adzuna API** : clé gratuite (`app_id`, `app_key`) ; usage « personal job search » autorisé par les CGU ; **description tronquée** (« only provide a snippet ») ; champs `title`, `company`, `location`, `created`, `salary_min/max`, `contract_type`, `redirect_url` ; attribution requise si affichage. Couverture France (adzuna.fr) [pays `fr` à confirmer dans l'activedocs]. [[doc search](https://developer.adzuna.com/docs/search), [CGU API](https://developer.adzuna.com/docs/terms_of_service)] Intérêt : un filet de sécurité légal et gratuit, mais redondant avec les alertes.
- **Google Jobs via SerpApi** (payant) : `gl=fr`, `hl=fr` ; champs `title`, `company_name`, `location`, `via` (Source d'origine), `description`, `apply_options` (liens vers chaque Source où l'Offre est publiée), `job_id`. [[SerpApi Google Jobs](https://serpapi.com/google-jobs-api)] Très bon pour la déduplication (une Offre = plusieurs `apply_options`), mais SerpApi est poursuivi par Google depuis décembre 2025 : dépendance fragile. Optionnel.
- **JobSpy** (`python-jobspy`, MIT) : scrape LinkedIn, Indeed, Glassdoor, HelloWork, etc. ; paramètres `hours_old`, `country_indeed`, `fetch_description` ; sortie DataFrame normalisé (`job_url`, `title`, `company`, `location`, `date_posted`, `min_amount`, `max_amount`, `is_remote`, `description`…). [[JobSpy](https://github.com/speedyapply/JobSpy)] Pratique mais c'est du scraping, contraire aux CGU des Sources visées ; fragile (blocages, 429). **Non recommandé** comme voie principale ; au mieux, une expérimentation ponctuelle sur Indeed sans compte.
- **APEC** : pas d'API publique connue ; la page CGU renvoie 403 aux clients automatisés (non lue). Alertes email disponibles pour les cadres. [à vérifier] Pertinent pour les postes cadres en CDI : ajouter une alerte email.

## 6. Parsing des emails d'alerte (voie commune)

- **Accès** : boîte dédiée (ou libellé/filtre) ; lecture via IMAP (`imaplib`/`imapclient`) ou Gmail API (OAuth, scope `gmail.readonly`). Les deux tournent sur le homelab sans SaaS.
- **Filtrage** : par expéditeur (domaines Indeed listés ci-dessus ; `linkedin.com`, `welcometothejungle.com`, `hellowork.com`, `francetravail.fr`, `apec.fr` à confirmer sur les emails réels).
- **Extraction** : préférer la partie `text/plain` quand elle existe (LinkedIn l'a), sinon HTML via BeautifulSoup. Un email = N Offres. Extraire en priorité **l'identifiant Source** dans l'URL (LinkedIn `jobs/view/<id>`, Indeed `jk=`), puis titre / entreprise / lieu.
- **Robustesse** : les gabarits changent sans préavis. Deux options : (a) parseurs par Source + tests sur des emails réels archivés (fixtures) ; (b) extraction par LLM (email → JSON d'Offres), plus tolérante aux changements de gabarit, coût de quelques centimes par jour. Recommandé : LLM avec validation de schéma, et parseur regex minimal pour l'ID (vérifiable).
- **Fraîcheur** : quotidienne au mieux (LinkedIn, Indeed), parfois plus rapide (LinkedIn « dès publication » à vérifier). Suffisant pour un Digest ; limite pour une Alerte immédiate.
- **Limite principale** : pas de description complète. D'où l'enrichissement via ATS (§4) ou une consultation manuelle.

## 7. Déduplication d'une même Offre entre Sources

Proposition en cascade, de la clé la plus forte à la plus faible :

1. **Identifiant ATS** : si l'URL de candidature ou l'Offre provient d'un ATS, clé = `(ats, slug, job_id)` (ex. `greenhouse:dataiku:6266602004`). Clé canonique la plus fiable, car LinkedIn/WTTJ/Indeed redirigent souvent vers l'ATS.
2. **Identifiant Source** : `(linkedin, id)`, `(indeed, jk)`, etc. Déduplique les répétitions intra-Source (une même Offre réapparaît dans plusieurs alertes).
3. **Clé floue** : `entreprise_normalisée + titre_normalisé + ville`, avec normalisation (minuscules, accents, suffixes « SAS », « (H/F) », « F/H/X », « - CDI », niveaux « Senior/Sr »), et similarité (ex. `rapidfuzz` token_set_ratio ≥ 90) sur une fenêtre de 30 à 45 jours.
4. **Similarité de description** (quand on a deux descriptions) : MinHash ou embeddings, seuil élevé ; sert à confirmer les cas ambigus de l'étape 3.

Modèle de données : une Offre canonique avec plusieurs « apparitions » (Source, URL, ID, date vue). On garde la description la plus complète (en pratique celle de l'ATS) et la date de première apparition. Attention aux faux positifs : une entreprise peut publier plusieurs postes au même intitulé (équipes différentes) ; en cas de doute, fusionner seulement si l'étape 1 ou 4 confirme.

## 8. Recommandation par Source

| Priorité | Source | Voie | Fréquence | Coût |
|---|---|---|---|---|
| 1 | LinkedIn | Alertes email (quotidiennes, plusieurs recherches : « AI Engineer », « ML Engineer », « LLM », Paris/Île-de-France, CDI) → parsing → enrichissement ATS | Quotidien | 0 € |
| 2 | WTTJ | Alertes email + ajout automatique des ATS des entreprises repérées | Quotidien | 0 € |
| 3 | HelloWork | Alertes email | Quotidien | 0 € |
| 4 | Indeed | Alertes email (priorité basse, surtout des doublons) | Quotidien | 0 € |
| 5 | France Travail | Alertes email ; demande d'accès à l'API en parallèle | Quotidien | 0 € |
| + | Pages carrière (Greenhouse, Lever, Ashby, SmartRecruiters, Workable…) | Polling des API publiques sur une liste d'entreprises IA à Paris (constituée à la main, puis enrichie automatiquement) | 1 à 6 h | 0 € |
| + | APEC | Alerte email | Quotidien | 0 € |
| option | Adzuna / Google Jobs (SerpApi) | Filet de sécurité si la couverture s'avère insuffisante | Quotidien | 0 € / payant |
| non | Scraping LinkedIn, WTTJ, HelloWork, Indeed (JobSpy & co) | Écarté : contraire aux CGU, droit sui generis, risque sur le compte LinkedIn, fragile | — | — |

### Points à valider en implémentation

- Capturer 2 ou 3 emails réels de chaque Source (LinkedIn, WTTJ, HelloWork, Indeed, France Travail, APEC) pour figer les champs effectivement présents et servir de fixtures de test.
- Vérifier si les emails WTTJ/HelloWork contiennent un identifiant d'Offre stable dans l'URL.
- Constituer la liste initiale d'entreprises cibles et leur ATS (Mistral AI, Hugging Face, H Company, Photoroom, Dataiku, etc.) ; un appel à chaque endpoint suffit à identifier le bon ATS.
