# Welcome to the Jungle : alertes emploi et collecte des Offres

- **Date** : 2026-12-04 (toutes les consultations ci-dessous datent de ce jour, sauf mention contraire)
- **Question** : les alertes emploi par email de WTTJ existent-elles encore ? Si non, comment collecter les Offres WTTJ (AI Engineer / Ingénieur IA / ML Engineer, Paris / IDF, CDI, junior) autrement, et dans quel cadre légal et contractuel ?

Légende : **[V]** vérifié sur source primaire, **[D]** déduit de sources primaires, **[NV]** non vérifié (source secondaire ou simple indice).

---

## Résumé

1. Les alertes « recherche sauvegardée → email » historiques ne sont plus proposées aux candidats. Le 27 avril 2026, WTTJ a remplacé sa recherche par du **job matching** fondé sur le profil. Le centre d'aide annonce les « alertes personnalisées » comme « Bientôt disponible (courant 2026) » [V]. Le code du site contient déjà une nouvelle interface d'alertes (email des « 3 offres qui vous correspondent le plus », fréquence jamais / quotidienne / hebdomadaire), mais elle dépend d'un *feature flag* `job_alerts` [V pour le code, D pour son activation partielle]. Cela expliquerait pourquoi le candidat ne peut pas créer d'alerte.
2. Le « changement de business model » cité sur Reddit concerne surtout le côté **recruteurs** : passage du jobboard à la suite payante « Welcome Hiring Suite » [V via presse]. Côté candidat, les CGU du 27 avril 2026 précisent que l'accès « [est] gratuit » [V]. Aucun abonnement candidat n'existe.
3. Un substitut officiel arrive déjà par email : **suivre des entreprises** déclenche une alerte email quotidienne à chaque nouvelle offre [V, centre d'aide]. La newsletter hebdomadaire contient des offres, mais elles ne sont pas ciblées [V].
4. Côté technique, le **sitemap des offres** est explicitement publié dans robots.txt et non interdit. Chaque page d'offre contient un JSON-LD `JobPosting` exploitable [V]. Il existe aussi des endpoints JSON publics non documentés (`api.welcometothejungle.com/api/v3/public/jobs`, `/api/v3/organizations/{slug}/jobs`) [V]. L'API officielle (Solutions API) ne s'ouvre qu'aux recruteurs ou sur partenariat [V].
5. Les **CGU interdisent expressément le scraping**, y compris par script ou robot, et limitent l'usage à des « fins personnelles » [V]. Un usage personnel et non commercial reste donc contraire aux CGU s'il est automatisé. Le risque pratique est faible à volume très modeste, mais il n'est pas nul (résiliation du compte, blocage d'IP). Le risque au titre du droit *sui generis* paraît faible pour quelques dizaines de pages par jour [D, incertain].

**Recommandation pour le projet** : (a) en priorité, utiliser le canal officiel par email. Le candidat suit sur WTTJ une liste d'entreprises cibles (labos IA, scale-ups, ESN data de Paris), et le parseur IMAP existant traite les emails « nouvelle offre » de ces entreprises comme une Source « WTTJ ». (b) Vérifier régulièrement si l'option « Paramétrez vos alertes » apparaît dans le compte (feature flag) et l'activer en fréquence quotidienne. (c) Ne pas industrialiser de collecteur sur les endpoints JSON non documentés. Si une collecte automatisée est voulue malgré les CGU, la moins intrusive est le sitemap (fichier publié pour les robots) suivi d'au plus quelques pages ciblées par jour. C'est une décision à prendre en connaissance de cause (voir § 3).

---

## 1. Les alertes emploi email existent-elles encore ?

### 1.1 Ce qui a changé et quand

- **Nouvelle expérience de recherche « job matching » à partir du 27 avril (2026)**. Les résultats sont répartis en 3 onglets : nouveaux matchs, offres sauvegardées, offres déjà vues. [NV] Cette information vient d'un extrait du fil produit WTTJ (https://product-news.solutions.welcometothejungle.com/) remonté par un moteur de recherche. La page est une application JavaScript et son API (`/api/news`, `/api/news/public`) répond 401/400 sans authentification, donc je n'ai pas pu lire l'entrée moi-même.
- **Corroboration [V]** : les CGU du site sont en « Version en date du 27 avril 2026 » et contiennent un nouvel article « 12. Matching d'Emplois, Recherche et Candidatures » : « Lorsque vous vous connectez à votre Compte, vous avez accès à une sélection personnalisée d'opportunités d'emploi correspondant à votre profil ». Source : https://www.welcometothejungle.com/fr/pages/terms.
- **Centre d'aide, rubrique candidat [V]** (https://help.welcometothejungle.com/je-suis-candidat). De nouveaux articles traitent du changement :
  - « Pourquoi l'expérience de recherche a-t-elle changé ? » : « Moins d'offres, mais les bonnes ». WTTJ y dit choisir de « privilégier la qualité à la quantité ». Aucune mention d'alertes. https://help.welcometothejungle.com/pourquoi-lexp%C3%A9rience-de-recherche-a-t-elle-chang%C3%A9-sur-welcome-to-the-jungle-
  - « Les filtres ont-ils disparu ? » : non. La barre de recherche est remplacée par un filtre « intitulé de poste », qui accepte plusieurs intitulés séparés par des virgules. https://help.welcometothejungle.com/comment-continuer-%C3%A0-chercher-avec-des-filtres-sur-welcome-to-the-jungle-les-filtres-ont-ils-disparu-
  - **« Comment faire ma veille avec votre nouvel outil ? »** propose trois leviers : (1) suivre des entreprises, avec une notification automatique dès qu'une entreprise suivie publie une offre ; (2) signaler sa disponibilité aux recruteurs ; (3) « Configurer des alertes personnalisées » : **« Bientôt disponible (courant 2026) »**. https://help.welcometothejungle.com/comment-faire-ma-veille-avec-votre-nouvel-outil-
- **Articles d'aide plus anciens, toujours en ligne [V]** : « Comment optimiser sa recherche d'emploi en activant les alertes ? » décrit encore l'ancien bouton jaune « Créer une alerte » après une recherche (https://help.welcometothejungle.com/comment-optimiser-sa-recherche-demploi-en-activant-les-alertes). La version anglaise de l'article sur la suppression des alertes décrit encore « My notifications > Job ». Ces pages ne sont pas datées et contredisent l'article « veille », qui est plus récent. Je les considère comme obsolètes [D].
- **Contexte stratégique [V presse, secondaire]** : Maddyness, 15 avril 2026, « Welcome to the Jungle change de braquet… ». WTTJ abandonne progressivement l'approche jobboard au profit de la **Welcome Hiring Suite** (Employer Brand, Sourcing, ATS, Job Matching), avec pour objectif de passer de 4 500 à 15 000 clients. https://www.maddyness.com/2026/04/15/welcome-to-the-jungle-change-de-braquet-pour-se-reinventer-sur-un-marche-du-recrutement-bouleverse-par-lia/
- **Retours Reddit (« changement de business model il y a ~7 mois »)** : je n'ai trouvé aucun fil Reddit par recherche web [NV]. La date (fin avril, pas mai) et le fond (virage B2B, matching) concordent avec les sources primaires ci-dessus. Des sites d'avis tiers rapportent un fort mécontentement des candidats après la refonte [NV].

### 1.2 Ce que montre le code du site (observé le 2026-12-04)

Le front `www.welcometothejungle.com` est une application Next.js. Les bundles JavaScript publics (`/_next/static/chunks/*.js`) contiennent [V] :

- un client `jobAlertsApi` sur `GET/PUT /api/v3/alerts/jobs/preferences`, dont le corps est `{frequency}` ;
- des libellés FR : « Paramétrez vos alertes », « Activer les alertes », « Choisissez la fréquence de vos alertes e-mail » avec les choix « Jamais / Une fois par jour / Une fois par semaine », ainsi que « Recevez les 3 offres qui vous correspondent le plus par e-mail » et « Recevez un e-mail dès qu'un nouveau job qui correspond à votre recherche est publié » ;
- une configuration GrowthBook avec `job_alerts:"feature_flag"`.

**Déduction [D]** : les nouvelles alertes email (basées sur le matching, pas sur une requête libre) sont développées mais activées par *feature flag*. Elles peuvent donc être visibles pour certains comptes et pas pour d'autres. Cela concorde avec l'annonce « courant 2026 » et avec l'impossibilité qu'a constatée le candidat. Je ne peux pas vérifier l'état d'activation d'un compte sans m'y connecter.

### 1.3 Modèle côté candidat

- **Gratuit** [V] : « L'accès et l'utilisation de la Plateforme par les Candidats sont gratuits » (CGU, 27/04/2026). Le site ne mentionne aucune offre premium candidat.
- **Recommandations par profil** [V] : le matching analyse le profil, le CV et les préférences (rôle, contrat, télétravail, localisation, expérience, culture). https://help.welcometothejungle.com/quest-ce-que-le-job-matching-
- Un libellé du front, « Un accès illimité à tous nos jobs, tous nos outils de recherche… », laisse penser que la liste complète est réservée aux comptes connectés [D, non testé connecté].

### 1.4 Substituts officiels qui arrivent par email

| Substitut | Canal | Ciblage | Statut |
|---|---|---|---|
| Suivre une entreprise (« Suivre » sur la page vitrine) | Email, « Pour le moment, les alertes sont quotidiennes » | Par entreprise, toutes ses offres | [V] https://help.welcometothejungle.com/suivre-les-entreprises-sur-welcome-to-the-jungle-%EF%B8%8F |
| Alertes de matching (top 3, fréquence jour/semaine) | Email | Profil + filtres | Code présent, feature flag [V/D] |
| Newsletter (« Restez informés ! ») | Email hebdomadaire | Offres récentes non personnalisées | [V] https://help.welcometothejungle.com/plus-dinfos-sur-la-newsletter-welcome-to-the-jungle-%EF%B8%8F |
| « Signaler sa disponibilité » | Messages des recruteurs | Sourcing entrant | [V] (article « veille ») |

Pour le projet, le **suivi d'entreprises** est le meilleur substitut immédiat. Il est officiel et passe par email, donc par le pipeline IMAP existant, mais sa couverture se limite aux entreprises suivies. Le front contient aussi un client `alertsApi` (`/api/alerts/organizations`, sur l'hôte `alerts.welcometothejungle.com`) qui sert ce suivi [V code].

---

## 2. Alternatives de collecte sans alerte email

### 2.1 Flux RSS / Atom
- Aucun flux d'offres trouvé [V] : `/rss`, `/feed`, `/fr/jobs.rss` renvoient des pages HTML (redirection ou 404 applicatif), et aucune balise `<link rel="alternate" type="application/rss+xml">` n'apparaît sur les pages d'offres ou de recherche.

### 2.2 API officielle (« Welcome to the Jungle Solutions API », ex-Welcome Kit)
- Documentation : https://developers.welcomekit.co/ (index : https://developers.welcomekit.co/llms.txt) [V].
- Authentification : jeton `Authorization: Bearer WK_API_KEY` [V] (https://developers.welcomekit.co/authentication.md).
- `GET https://www.welcomekit.co/api/v1/external/jobs` : offres **d'une** organisation (paramètre `organization_reference`, scope `jobs_r`), filtres `published_after`, `contract_type`, etc. Destiné aux entreprises clientes pour leurs propres offres [V].
- `GET …/external/jobs/all` : toutes les offres, mais « It requires a dedicated partnership » (scope `su_jobs_r`) [V] (https://developers.welcomekit.co/jobs-api/jobs/list-all-jobs.md).
- Accès : sur demande via le formulaire d'aide, en expliquant le cas d'usage [V] (https://developers.welcomekit.co/faq.md).
- **Conclusion** : cette API n'est pas accessible à un candidat individuel, sauf exception commerciale peu probable [D].

### 2.3 robots.txt et sitemaps
`https://www.welcometothejungle.com/robots.txt` (récupéré le 2026-12-04) [V] :

```
User-agent : *
disallow: /me/*
disallow: /settings/*
disallow: /users/*
disallow: */jobs?query=*
Disallow: /*?
Allow: /*.css$
Allow: /*.js$

# Sitemap
Sitemap: https://www.welcometothejungle.com/sitemaps/index.xml.gz
```

- Toute URL avec *query string* est interdite, donc les pages de recherche aussi. Les pages d'offres (`/fr/companies/{org}/jobs/{slug}`) et les sitemaps **ne sont pas interdits**. Le fichier ne contient ni directive propre aux agents IA ni réserve TDM. `/.well-known/tdmrep.json` n'existe pas : redirection vers une page HTML [V].
- Sitemap index [V] : 24 sous-sitemaps, dont **`job-listings.0.xml.gz` à `job-listings.8.xml.gz`**.
- `job-listings.0.xml.gz` [V] : environ 380 Ko compressés, 10 000 `<url>` avec `<loc>` et `<lastmod>` (dernier lastmod : 2026-12-04T04:03Z, donc mis à jour quotidiennement), et `hreflang` fr/en quand il existe. Les slugs contiennent l'intitulé et la ville, par exemple `/fr/companies/mirakl/jobs/lead-ai-engineer_paris_MIRAK_JoV2KVG`. Un simple filtre sur le slug (mots-clés IA/ML + communes d'IDF) donne 26 URL dans ce seul fichier [V]. Les 9 fichiers contiennent donc vraisemblablement environ 80 000 à 90 000 offres en tout [D].
- Page d'offre [V] : `<meta name="robots" content="index, follow">` et un JSON-LD `JobPosting` avec `title`, `datePosted`, `employmentType` (ex. `FULL_TIME`), `hiringOrganization`, `jobLocation` (adresse, code postal), `description`, `directApply`, `identifier`. C'est le format standard Google for Jobs, simple à parser et stable puisque WTTJ y a un intérêt SEO.
- Limites : `lastmod` n'est pas la date de publication (il faut utiliser `datePosted`). Le slug ne donne ni le type de contrat ni le niveau junior. Il faut donc ouvrir la page pour qualifier l'offre.

### 2.4 Endpoint de recherche du site (Algolia, puis API interne)
- **Historique** : le site appelait Algolia avec une clé publique. L'ancien front, encore servi sur certaines URL 404/redirection, expose toujours un `window.env` avec `ALGOLIA_APPLICATION_ID`, une clé client et `ALGOLIA_JOBS_INDEX_PREFIX = wttj_jobs_production` [V]. Je ne reproduis pas les clés ici.
- **Front actuel** [V, bundle `18rtcf0d7z4ww.js`] : Algolia ne sert plus qu'aux **articles** et aux **organisations** (`PUBLIC_ALGOLIA_ARTICLES_INDEX`, `PUBLIC_ALGOLIA_ORGANIZATIONS_INDEX`). La recherche d'offres passe par l'API interne `api.welcometothejungle.com` :
  - `GET /api/v3/search/jobs` (connecté) : répond `403 {"error":"Forbidden"}` sans session [V] ;
  - `GET /api/v3/public/jobs` (visiteur) : répond `200` sans authentification, au format `{data:[…10 offres…], metadata:{total:10000, page, per_page:10, page_count:100}}` [V]. Le paramètre `query` est refusé (`422 Unexpected field: query`). Les noms des paramètres de filtre ne sont pas documentés et je ne les ai pas trouvés dans les bundles chargés [V/NV]. La première réponse sans filtre contenait une offre `status: archived` ;
  - `GET /api/v3/organizations/{slug}/jobs` : `200` sans authentification [V]. Pour `mirakl`, 59 offres sur 2 pages de 30, avec les champs `name`, `contract_type` (`full_time`, `temporary`…), `experience_min/max`, `office(s)`, `published_at`, `remote`, `salary_*`, `slug`, `status`, `wk_reference`.
- L'index Algolia historique des offres répond-il encore ? **Non testé**, car l'appel a été bloqué par la politique de mon environnement d'exécution. De toute façon, le front actuel ne l'utilise plus pour les offres, et cette piste n'est ni stable ni défendable [D].
- Les endpoints `/api/v3/*` ne sont pas documentés et peuvent changer sans préavis. Le domaine `api.welcometothejungle.com` n'a pas de robots.txt (404). Leur usage automatisé tombe sous l'interdiction de scraping des CGU, et probablement aussi sous l'interdiction d'« ingénierie inverse » [V CGU, D application].

### 2.5 Pages carrière hébergées par WTTJ (Welcome ATS / Welcome Kit)
- Les entreprises clientes publient leurs offres via Welcome ATS (ex-Welcome Kit). L'API officielle par organisation demande le jeton **de l'entreprise** (§ 2.2) [V].
- Pour un candidat, l'équivalent public est `GET api.welcometothejungle.com/api/v3/organizations/{slug}/jobs` (§ 2.4) ou la page `/fr/companies/{slug}/jobs` [V]. Sur une liste fermée de 20 à 50 entreprises cibles, c'est techniquement très léger : une requête par entreprise et par jour. Cela reste contraire aux CGU (§ 3). L'alternative officielle et conforme pour le même périmètre est le **suivi d'entreprise par email** (§ 1.4).
- Beaucoup d'entreprises ont aussi leur propre page carrière (Greenhouse, Lever, Ashby…). C'est une autre Source, hors WTTJ [D].

### 2.6 Relais par d'autres Sources
- **Google for Jobs** : le JSON-LD `JobPosting` et `index, follow` sur chaque page d'offre rendent les offres WTTJ éligibles [V pour le balisage, D pour leur présence effective]. Google n'offre pas d'API de recherche d'offres au grand public, et Google n'est pas une Source email du projet.
- **LinkedIn, Indeed, APEC** : selon une source secondaire, l'espace recruteur WTTJ permet l'« envoi des offres vers LinkedIn, Indeed, l'APEC et les réseaux sociaux » [NV] (https://www.leptidigital.fr/logiciels/welcome-to-the-jungle/). Le relais dépend donc de chaque recruteur et reste partiel. Beaucoup d'offres WTTJ de scale-ups tech sont aussi publiées sur LinkedIn par l'entreprise elle-même [NV]. En pratique, les alertes LinkedIn, APEC et Indeed déjà collectées par le projet couvrent une partie des mêmes postes, mais sans le lien WTTJ. Le pipeline doit donc dédoublonner sur l'entreprise et l'intitulé, pas sur l'URL.
- **Agrégateurs tiers d'alertes** : par exemple alertemploi.com, qui propose des « alertes WTTJ » [NV]. Ils scrapent probablement WTTJ eux-mêmes, et passer par eux ne règle pas la question des CGU [D].

### 2.7 Tableau comparatif

| Option | Faisabilité (2026-12-04) | Stabilité | Risque légal / CGU | Effort pour le projet |
|---|---|---|---|---|
| Suivi d'entreprises → email quotidien (IMAP) | **Oui** [V] | Bonne (fonction officielle) | **Aucun** | Faible : nouveau parseur d'email WTTJ + liste d'entreprises à suivre |
| Nouvelles alertes matching (top 3, jour/semaine) → email | Dépend du feature flag [D] | Inconnue (récente) | Aucun | Faible dès qu'elles sont disponibles |
| Newsletter hebdo | Oui [V] | Bonne | Aucun | Faible, mais offres non ciblées, peu utiles |
| Sitemap `job-listings.*` + JSON-LD des pages ciblées | **Oui** [V] | Moyenne à bonne (sert au SEO) | Contraire aux CGU (scraping). Respecte robots.txt. Risque sui generis faible à petit volume [D] | Moyen : téléchargement de ~3,5 Mo/jour, filtre sur slug, quelques pages, parseur JSON-LD |
| `api…/organizations/{slug}/jobs` (liste fermée) | Oui, sans authentification [V] | Faible (non documenté) | Contraire aux CGU (scraping, ingénierie inverse) | Faible techniquement |
| `api…/public/jobs` (recherche visiteur) | Partielle : filtres inconnus [V/NV] | Faible | Contraire aux CGU | Moyen (rétro-ingénierie des paramètres) |
| `api…/search/jobs` (recherche connectée) | Session requise (403) [V] | Faible | Contraire aux CGU + automatisation d'un compte | Élevé, déconseillé |
| Algolia historique | Non testé, abandonné par le front [D] | Très faible | Contraire aux CGU | Déconseillé |
| Solutions API (Welcome Kit) | Non : jeton entreprise ou partenariat [V] | Bonne | Aucun si accordée | Hors de portée |
| RSS / Atom | Inexistant [V] | n/a | n/a | n/a |
| Relais LinkedIn / Indeed / APEC / Google for Jobs | Partiel [NV] | Bonne (via les Sources existantes) | Celui des autres Sources | Déjà en place ; dédoublonnage à soigner |

---

## 3. Cadre légal et contractuel

### 3.1 CGU de WTTJ (version du 27 avril 2026) [V]
Source : https://www.welcometothejungle.com/fr/pages/terms. L'éditeur est Coruscant SAS (« Welcome to the Jungle »), RCS 802 162 628, Paris.

- **Interdiction du scraping**. Il est interdit de « Développer, soutenir ou utiliser tout logiciel, dispositif, script, robot ou tout autre moyen ou procédé (y compris […] les robots d'indexation, les extensions et modules de navigateur […]) pour procéder à une extraction automatisée de données (« scraping ») ou copier ou télécharger de toute autre manière notre Site, nos Contenus ou nos Services […] ». La seule exception est une « autorisation révocable » donnée aux moteurs de recherche publics pour l'indexation, « à l'exclusion de tout cache ou archive ».
- **Ingénierie inverse** également interdite (« décompiler, […] tenter d'obtenir […] le code source de la Plateforme »), « sauf dans la mesure où ces restrictions seraient expressément prohibées par la loi applicable ».
- **Licence** « limitée, révocable […] exclusivement à des fins personnelles ». Toute utilisation non autorisée « entraîne la résiliation des licences ».
- **Acceptation** : les CGU se disent applicables dès qu'on visite le site. **Droit français**, juridictions françaises pour les résidents en France.

**Lecture [D]** : l'usage personnel et non commercial est bien le seul usage permis, mais la clause anti-scraping ne fait **aucune exception** pour l'automatisation personnelle. Un collecteur automatique, même modeste, enfreint donc les CGU. La sanction contractuelle la plus probable est la suspension du compte ou un blocage technique. Une action en justice contre un particulier à très faible volume paraît improbable, mais rien ne permet de l'exclure [NV].

### 3.2 robots.txt [V]
Le fichier autorise les pages d'offres et publie le sitemap, et il interdit les URL avec paramètres. Ce n'est pas une autorisation juridique : c'est une convention technique (RFC 9309), qui ne prime pas sur les CGU. En revanche, il compte comme **signal lisible par machine** dans le cadre de l'exception de fouille de textes et de données (TDM) (voir 3.4).

### 3.3 Droit *sui generis* des bases de données (France/UE)
- **Textes** : directive 96/9/CE, art. 7 (extraction et réutilisation d'une partie substantielle, ou extraction répétée et systématique de parties non substantielles contraire à l'exploitation normale), transposée aux art. L.341-1 et suivants du CPI. Art. L.342-3 1° : l'utilisateur légitime peut extraire une **partie non substantielle** [V sur le principe via des sources secondaires ; Légifrance (403) et EUR-Lex (défi anti-robot) étaient inaccessibles à mes requêtes automatisées : texte exact à vérifier]. L'exception de copie privée de l'art. L.342-3 ne vise que les bases **non électroniques** [D, à vérifier sur Légifrance].
- **Une base WTTJ protégée ?** C'est vraisemblable : investissement substantiel dans la vérification et la présentation des offres et des pages vitrines [D]. Il appartiendrait à WTTJ de le démontrer.
- **CJUE, 3 juin 2021, CV-Online Latvia c/ Melons, C-762/19** (moteur de recherche **d'offres d'emploi**) : copier et indexer une base librement accessible pour permettre des recherches sur un autre site constitue une extraction et une réutilisation, que le fabricant peut interdire « where those acts adversely affect its investment », c'est-à-dire lorsqu'ils compromettent l'amortissement de l'investissement par l'exploitation normale de la base [V via résumé SCL : https://www.scl.org/12290-cjeu-search-engine-copying-of-databases-infringes-sui-generis-right-where-it-adversely-affects-database-maker-investment/ ; texte officiel non récupéré]. **Pour le projet [D]** : un outil personnel qui ne republie rien, ne détourne pas d'audience (le candidat postule sur WTTJ ou chez l'employeur) et lit quelques dizaines d'offres par jour se situe très loin de ce cas. Le risque sui generis paraît faible. Télécharger chaque jour l'intégralité des sitemaps (~90 000 URL) reste une copie d'une liste, pas de la base des contenus. C'est un point d'interprétation.
- **CJUE, 15 janvier 2015, Ryanair c/ PR Aviation, C-30/14** : si une base n'est protégée ni par le droit d'auteur ni par le droit sui generis, la directive ne s'oppose pas à des restrictions contractuelles d'usage. Le contrat (les CGU) reste donc pertinent dans tous les cas [D, d'après la mémoire de la jurisprudence ; texte non récupéré, à vérifier].
- **Jurisprudence française d'annonces** : CA Paris, 2 février 2021, LBC France (Leboncoin) c/ Entreparticuliers.com. Protection sui generis reconnue pour une base d'annonces et condamnation pour extraction substantielle par un concurrent [NV : référence de mémoire, à vérifier]. Le contexte est concurrentiel et commercial, très différent du cas du projet.

### 3.4 Exception de fouille de textes et de données (TDM)
- Art. L.122-5-3 et L.342-3 6° du CPI (transposition de l'art. 4 de la directive (UE) 2019/790, ordonnance n° 2021-1518) : la fouille est permise sur des contenus licitement accessibles, sauf opposition du titulaire, exprimée « par des procédés lisibles par machine » pour les contenus en ligne [V sur le principe via sources secondaires, texte à vérifier].
- **Incertain [D]** : (1) filtrer des offres pour un usage personnel relève-t-il de la « fouille » (définie comme l'analyse automatisée pour en dégager des informations) ? C'est discutable. (2) WTTJ n'a pas de `tdmrep.json`, et son robots.txt autorise les pages d'offres. La réserve figure seulement dans les CGU, en langage naturel, et la validité d'une telle réserve « lisible par machine » fait débat chez les juristes. Cette exception ne lève de toute façon pas l'engagement contractuel si les CGU sont opposables.

### 3.5 Données personnelles
Les offres peuvent contenir le nom d'un recruteur. Pour un usage strictement personnel, le RGPD ne s'applique pas (exemption domestique, art. 2.2.c) [D]. Il ne faut ni republier ni partager ces données.

---

## Points ouverts

1. **Feature flag `job_alerts`** : le compte du candidat voit-il « Paramétrez vos alertes » dans son espace ? À vérifier à la main dans le compte. Si oui, il suffit de l'activer en fréquence quotidienne et d'écrire un parseur pour ce nouvel email.
2. **Format des emails « entreprise suivie »** : il faut un échantillon réel reçu sur la boîte Proton pour écrire le parseur (lien vers l'offre, intitulé, ville). Un résumé quotidien regroupé est probable [NV].
3. **Fil produit WTTJ (27 avril)** : l'entrée exacte n'a pas pu être lue (SPA + API protégée). On peut la vérifier à la main dans un navigateur.
4. **Paramètres de `/api/v3/public/jobs`** : non identifiés (bundle de la route `/jobs` non analysé en détail). Volontairement non approfondi, vu les CGU.
5. **Textes juridiques exacts** (L.342-3 CPI, arrêts C-762/19 et C-30/14, CA Paris 2021) : à relire sur Légifrance, EUR-Lex ou Curia, inaccessibles à mes requêtes automatisées.
6. **Contacter WTTJ** : le formulaire d'aide permet de demander (a) la date de disponibilité des alertes personnalisées et (b) un accès API pour un usage personnel. La réponse lèverait l'incertitude contractuelle. La décision de le faire revient au candidat (aucune démarche n'a été faite ici).
7. **Ancien front exposant `window.env`** : il pourrait disparaître à tout moment. Ne rien bâtir dessus.

## Requêtes effectuées pour ce document (toutes en lecture, le 2026-12-04, sans compte)
`robots.txt` ; `sitemaps/index.xml.gz` ; `sitemaps/job-listings.0.xml.gz` ; une page d'offre (Mirakl, Lead AI Engineer, Paris) ; `/fr/jobs` ; les bundles JS de ces deux pages (~42 fichiers statiques) ; `/fr/pages/terms` ; 3 requêtes `api.welcometothejungle.com` (`public/jobs` ×2, `search/jobs` ×1) et 1 requête `organizations/mirakl/jobs` ; quelques URL de flux ou TDM (`/rss`, `/feed`, `/fr/jobs.rss`, `/.well-known/tdmrep.json`, `/llms.txt`, `/ai.txt`) ; la documentation developers.welcomekit.co ; le fil produit WTTJ ; les pages du centre d'aide citées.
