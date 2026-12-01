# Recensement initial des Entreprises cibles

> Recherche pour l'issue #24 (décision de cadrage : #23). Relevé du 2026-12-01/02. Contexte : CDI AI Engineer / ML / LLM, junior à confirmé, Île-de-France.
>
> Toutes les lignes des tableaux viennent d'un **appel réel** à l'API publique de l'ATS (HTTP 200 et JSON valide). Les chiffres sont une photo à date : ils bougent d'une semaine à l'autre et servent seulement à élaguer la liste.

## 1. Synthèse

- **99 slugs vérifiés** par appel réel, dont **98 avec au moins une Offre en Île-de-France** au relevé.
- Répartition des 98 : Ashby 30, Teamtailor 21, Lever 20 (dont 1 sur l'instance UE), Greenhouse 16, SmartRecruiters 8, Recruitee 2, Workable 1.
- **48 entreprises** ont au moins un poste IA en Île-de-France (tableau A) ; c'est la liste candidate proposée pour `entreprises_cibles.yaml` (§6). Les 50 autres (tableau B) ont des Offres en IDF mais aucun poste IA au relevé : à garder seulement si Théo les vise pour d'autres raisons.
- Les plus gros viviers IA en IDF : Mistral AI (36 postes IA hors stages), Theodo (19), Devoteam (18), Alten (15), Doctolib (10), Cohere (10), Talan (10), OpenAI (7), Datadog (6), Helsing (5), Sopra Steria (5).
- **Teamtailor et Recruitee ont bien une API publique sans clé** (§4) : on peut les ajouter aux ATS supportés. Teamtailor pèse lourd chez les startups françaises (21 entreprises ici).
- Plusieurs entreprises IA parisiennes en vue **n'ont pas d'ATS interrogeable** : Kyutai, LightOn, Bioptimus, Giskard (board Workable vide en IDF, Offres sur Welcome to the Jungle), Wandercraft, Criteo, Withings, etc. (§5). Elles ne passeront que par les emails d'alerte.

## 2. Méthode

1. **Liste de départ** : près de 300 noms (avec recoupements) d'entreprises (startups IA parisiennes, scale-ups tech, labos IA étrangers avec bureau à Paris, ESN et grands groupes), écrite à la main puis complétée par la lecture des pages carrière.
2. **Découverte du slug** :
   - pour chaque nom, essai des slugs plausibles (`nom`, `nom-sans-espace`, variantes de casse) sur chaque endpoint public ;
   - pour les noms sans résultat, lecture de la page carrière et recherche des domaines ATS dans le HTML (`jobs.ashbyhq.com/<slug>`, `jobs.lever.co/<slug>`, `boards.greenhouse.io/embed/job_board/js?for=<slug>`, `<slug>.teamtailor.com`…). C'est ainsi qu'on a trouvé `mistral.ai` (Ashby), `aircallioinc` (Greenhouse), `shifttechnology` (Greenhouse), `qevlar-1721317262` (Teamtailor).
3. **Vérification** : un `GET` par slug et par ATS, avec un délai de 0,3 à 0,35 s entre deux appels (moins de 3 requêtes/s). Endpoints :

   | ATS | Endpoint | Slug inconnu |
   |---|---|---|
   | Greenhouse | `https://boards-api.greenhouse.io/v1/boards/<slug>/jobs` | 404 |
   | Lever | `https://api.lever.co/v0/postings/<slug>?mode=json` (UE : `api.eu.lever.co`) | 404 |
   | Ashby | `https://api.ashbyhq.com/posting-api/job-board/<slug>` | 404 |
   | SmartRecruiters | `https://api.smartrecruiters.com/v1/companies/<slug>/postings` | **200 avec `totalFound: 0`** |
   | Workable | `https://apply.workable.com/api/v1/widget/accounts/<slug>` | 404 ; un compte dormant renvoie 200 avec `jobs: []` |
   | Teamtailor | `https://<slug>.teamtailor.com/jobs.json` | 404 |
   | Recruitee | `https://<slug>.recruitee.com/api/offers/` | 404 |

   Comme SmartRecruiters ne renvoie jamais 404, un slug n'y compte comme vérifié que s'il renvoie au moins une Offre qui correspond bien à l'entreprise.
4. **Comptage** :
   - *Offres (board)* : toutes les Offres publiées. Pour SmartRecruiters, seulement les Offres en France (paramètre `country=fr`), parce que les gros comptes dépassent 1 000 Offres dans le monde.
   - *Offres IDF* : lieu (champ `location`, lieux secondaires, adresse) qui contient Paris, Île-de-France ou une commune d'IDF (La Défense, Boulogne, Issy, Palaiseau, Saclay, Saint-Mandé…). Une Offre multi-sites qui inclut Paris compte. Les postes « Remote France » sans ville ne comptent pas.
   - *Postes IA* : titre qui contient un mot-clé IA (AI, IA, ML, LLM, NLP, MLOps, GenAI, machine learning, data scientist, computer vision, research scientist/engineer, agentic, inference, member of technical staff…) **et** un métier technique (engineer, ingénieur, scientist, research, developer, architect…), **sans** un métier non technique (sales, account executive, marketing, legal, product manager, support, consultant…). Les stages, alternances et thèses sont comptés à part, entre parenthèses. C'est une heuristique sur le titre : elle sert à trier et non à juger l'Adéquation.
5. **Identité** : pour les slugs génériques (`alma`, `hexa`, `sunday`, `sweep`, `dust`…), le lieu des Offres a servi à vérifier qu'il s'agit bien de l'entreprise parisienne. Les cas douteux sont signalés.

## 3. Tableaux

### A. Offres IDF avec au moins un poste IA

| Entreprise | ATS | Slug | Vérifié | Offres (board) | Offres IDF | Postes IA (IDF) |
|---|---|---|---|---|---|---|
| Mistral AI | ashby | `mistral.ai` | oui | 274 | 169 | 36 (+5 stage) |
| Alten | smartrecruiters | `Alten` | oui | 709 (France) | 206 | 15 (+7 stage) |
| Theodo | lever | `theodo` | oui | 137 | 122 | 19 (+2 stage) |
| Devoteam | smartrecruiters | `Devoteam` | oui | 345 (France) | 209 | 18 |
| Doctolib | ashby | `doctolib` | oui | 146 | 51 | 10 (+2 stage) |
| Cohere | ashby | `cohere` | oui | 119 | 11 | 10 |
| Talan | smartrecruiters | `Talan` | oui | 287 (France) | 179 | 10 |
| Sopra Steria | smartrecruiters | `SopraSteria1` | oui | 1013 (France) | 349 | 5 (+4 stage) |
| OpenAI | ashby | `openai` | oui | 866 | 14 | 7 |
| Datadog | greenhouse | `datadog` | oui | 388 | 26 | 6 |
| Helsing | greenhouse | `helsing` | oui | 172 | 12 | 5 (+1 stage) |
| Illuin Technology | ashby | `illuin` | oui | 14 | 14 | 4 |
| Qonto | ashby | `qonto` | oui | 69 | 38 | 4 |
| Artefact | greenhouse | `artefact` | oui | 82 | 31 | 4 |
| Shift Technology | greenhouse | `shifttechnology` | oui | 12 | 4 | 3 (+1 stage) |
| Veepee | lever | `veepee` | oui | 78 | 48 | 2 (+2 stage) |
| H Company | ashby | `hcompany` | oui | 26 | 16 | 3 |
| Doctrine | lever | `doctrine` | oui | 42 | 34 | 3 |
| Kpler | lever | `kpler` | oui | 105 | 4 | 3 |
| Ubisoft | smartrecruiters | `ubisoft2` | oui | 73 (France) | 42 | 3 |
| Linkup | ashby | `linkup` | oui | 14 | 10 | 2 |
| Back Market | ashby | `backmarket` | oui | 27 | 16 | 2 |
| Voodoo | ashby | `voodoo` | oui | 108 | 73 | 2 |
| Anthropic | greenhouse | `anthropic` | oui | 642 | 8 | 2 |
| Databricks | greenhouse | `databricks` | oui | 886 | 21 | 2 |
| Scaleway | lever | `scaleway` | oui | 37 | 34 | 2 |
| Ekimetrics | lever | `ekimetrics` | oui | 26 | 8 | 1 (+1 stage) |
| Aqemia | teamtailor | `aqemia` | oui | 11 | 11 | 2 |
| Pasqal | teamtailor | `pasqal` | oui | 34 | 23 | 2 |
| Descartes Underwriting | teamtailor | `descartesunderwriting` | oui | 7 | 5 | 0 (+2 stage) |
| Nabla | ashby | `nabla` | oui | 10 | 7 | 1 |
| Owkin | ashby | `owkin` | oui | 8 | 5 | 1 |
| Photoroom | ashby | `photoroom` | oui | 7 | 7 | 1 |
| Ledger | ashby | `ledger` | oui | 19 | 19 | 1 |
| Pennylane | ashby | `pennylane` | oui | 205 | 52 | 1 |
| Inato | ashby | `inato` | oui | 4 | 2 | 1 |
| Hexa | ashby | `hexa` | oui | 22 | 13 | 1 |
| Algolia | greenhouse | `algolia` | oui | 27 | 11 | 1 |
| Aircall | greenhouse | `aircallioinc` | oui | 92 | 21 | 1 |
| Pigment | lever | `pigment` | oui | 123 | 39 | 0 (+1 stage) |
| Alice & Bob | lever | `alice-bob` | oui | 44 | 24 | 1 |
| Gojob | lever | `gojob` | oui | 84 | 16 | 1 |
| Saint-Gobain | smartrecruiters | `SaintGobain` | oui | 9 (France) | 5 | 1 |
| Hugging Face | workable | `huggingface` | oui | 9 | 1 | 1 |
| PayFit | teamtailor | `payfit` | oui | 9 | 4 | 1 |
| Deezer | teamtailor | `deezer` | oui | 15 | 15 | 0 (+1 stage) |
| Hublo | teamtailor | `hublo` | oui | 26 | 26 | 1 |
| Ornikar | teamtailor | `ornikar` | oui | 20 | 20 | 1 |

### B. Offres IDF, aucun poste IA au relevé

| Entreprise | ATS | Slug | Vérifié | Offres (board) | Offres IDF | Postes IA (IDF) |
|---|---|---|---|---|---|---|
| Alan | ashby | `alan` | oui | 143 | 70 | 0 |
| Malt | lever | `malt` | oui | 33 | 27 | 0 |
| Dust | ashby | `dust` | oui | 34 | 19 | 0 |
| Alma | ashby | `alma` | oui | 30 | 19 | 0 |
| Qevlar AI | teamtailor | `qevlar-1721317262` | oui | 22 | 18 | 0 |
| Mirakl | greenhouse | `mirakl` | oui | 23 | 15 | 0 |
| Yousign | teamtailor | `yousign` | oui | 21 | 15 | 0 |
| Legora | ashby | `legora` | oui | 336 | 13 | 0 |
| Brevo | lever | `brevo` | oui | 17 | 12 | 0 |
| Prophesee | teamtailor | `prophesee` | oui | 11 | 11 | 0 |
| Diabolocom | lever (UE) | `diabolocom` | oui | 12 | 10 | 0 |
| Believe | smartrecruiters | `believe` | oui | 10 (France) | 10 | 0 |
| Ivalua | greenhouse | `ivalua` | oui | 33 | 9 | 0 |
| Sunday | teamtailor | `sunday` | oui | 13 | 9 | 0 |
| Lifen | ashby | `lifen` | oui | 8 | 8 | 0 |
| Snowflake | ashby | `snowflake` | oui | 385 | 8 | 0 |
| Botify | teamtailor | `botify` | oui | 17 | 8 | 0 |
| Padoa | teamtailor | `padoa` | oui | 8 | 8 | 0 |
| Contentsquare | lever | `contentsquare` | oui | 26 | 7 | 0 |
| Indy | teamtailor | `indy` | oui | 10 | 7 | 0 |
| Stripe | greenhouse | `stripe` | oui | 763 | 6 | 0 |
| BlaBlaCar | lever | `blablacar` | oui | 8 | 6 | 0 |
| Swile | lever | `swile` | oui | 23 | 6 | 0 |
| Vestiaire Collective | lever | `vestiairecollective` | oui | 12 | 6 | 0 |
| Notion | ashby | `notion` | oui | 179 | 5 | 0 |
| MongoDB | greenhouse | `mongodb` | oui | 424 | 5 | 0 |
| Raidium | lever | `raidium` | oui | 5 | 5 | 0 |
| Equativ | lever | `equativ` | oui | 19 | 5 | 0 |
| Deepki | teamtailor | `deepki` | oui | 7 | 5 | 0 |
| Mytraffic | teamtailor | `mytraffic` | oui | 5 | 5 | 0 |
| Lunii | teamtailor | `lunii` | oui | 5 | 5 | 0 |
| Akur8 | ashby | `akur8` | oui | 12 | 4 | 0 |
| Synthesia | ashby | `synthesia` | oui | 22 | 4 | 0 |
| Harvey | ashby | `harvey` | oui | 377 | 3 | 0 |
| Figma | greenhouse | `figma` | oui | 137 | 3 | 0 |
| Canva | smartrecruiters | `canva` | oui | 3 (France) | 3 | 0 |
| Shine | teamtailor | `shine` | oui | 32 | 3 | 0 |
| Sorare | ashby | `sorare` | oui | 2 | 2 | 0 |
| Elastic | greenhouse | `elastic` | oui | 364 | 2 | 0 |
| Sweep | teamtailor | `sweep` | oui | 5 | 2 | 0 |
| Wakam | teamtailor | `wakam` | oui | 5 | 2 | 0 |
| Livestorm | recruitee | `livestorm` | oui | 2 | 2 | 0 |
| Hiflow | recruitee | `hiflow` | oui | 2 | 2 | 0 |
| Ankorstore | ashby | `ankorstore` | oui | 1 | 1 | 0 |
| Upflow | ashby | `upflow` | oui | 1 | 1 | 0 |
| Dataiku | greenhouse | `dataiku` | oui | 16 | 1 | 0 |
| Flowdesk | greenhouse | `flowdesk` | oui | 10 | 1 | 0 |
| Agicap | lever | `agicap` | oui | 22 | 1 | 0 |
| Cardiologs | lever | `cardiologs` | oui | 1 | 1 | 0 |
| Kili Technology | teamtailor | `kilitechnology` | oui | 1 | 1 | 0 |

### C. Slug vérifié, aucune Offre IDF au relevé

| Entreprise | ATS | Slug | Vérifié | Offres (board) | Offres IDF | Postes IA (IDF) |
|---|---|---|---|---|---|---|
| Giskard | workable | `giskard` | oui | 1 | 0 | 0 |


### Remarques sur certaines lignes

- **Shine** (`shine`, Teamtailor) : identité douteuse. La plupart des Offres sont à Amsterdam, Madrid, Berlin ou Porto, ce qui ne correspond pas à la néobanque parisienne. À vérifier avant de l'ajouter.
- **Dust**, **Alan**, **Pigment** : aucun poste IA d'ingénierie hors stage au relevé avec le filtre strict (Pigment n'a qu'un stage) (Dust publie surtout des « AI Support Engineer » ou « AI Deployment », classés comme support ou conseil). Ce sont pourtant des entreprises très orientées IA : à garder si Théo les vise.
- **Dataiku** (`dataiku`, Greenhouse) : une seule Offre IDF sur ce board. Un compte SmartRecruiters `dataiku` existe aussi (1 Offre), sans doute un résidu ; c'est Greenhouse qui fait foi.
- **Hugging Face** (`huggingface`, Workable) : la seule Offre IA rattachée à l'IDF est « EMEA Remote ». La plupart des postes sont en remote.
- **Grands comptes étrangers** (OpenAI, Anthropic, Cohere, Datadog, Databricks, Helsing) : le board est mondial (plusieurs centaines d'Offres) et seule une petite part concerne Paris. Le filtre de lieu du polling sera indispensable.
- **ESN** (Devoteam, Talan, Alten, Sopra Steria, Theodo, Artefact, Ekimetrics, Illuin) : gros volume d'Offres IA à Paris. Beaucoup sont des postes de conseil ou en régie, ce qui sera filtré au Pré-tri.
- **Slugs non évidents** : `mistral.ai` (Mistral AI, avec le point), `aircallioinc` (Aircall), `SopraSteria1` (Sopra Steria), `ubisoft2` (Ubisoft), `qevlar-1721317262` (Qevlar AI), `diabolocom` sur l'instance **UE** de Lever (`api.eu.lever.co`). Le format de `entreprises_cibles.yaml` doit pouvoir indiquer l'instance UE de Lever.

## 4. Teamtailor et Recruitee

**Teamtailor** : l'API publique d'administration (`api.teamtailor.com/v1`) exige une clé et un en-tête `X-Api-Version` ; un appel anonyme renvoie 406. En revanche, chaque page carrière expose deux flux publics sans clé, vérifiés par appel réel (aqemia, payfit, deezer, pasqal…) :

- `https://<slug>.teamtailor.com/jobs.json` : un JSON Feed 1.1 dont chaque item contient `id`, `title`, `url`, `date_published`, `content_html` (description complète) et un bloc `_jobposting` au format schema.org/JobPosting (`jobLocation` avec adresse, `employmentType`, `datePosted`, `hiringOrganization`) ;
- `https://<slug>.teamtailor.com/jobs.rss` : le même contenu en RSS, avec une extension `tt:locations` (ville, code postal, pays) et `tt:department`.

Un slug inconnu renvoie 404. Le slug n'est pas toujours le nom de l'entreprise (`qevlar-1721317262`) : il faut le relever dans le lien de la page carrière. Certaines entreprises utilisent un domaine personnalisé (`careers.aqemia.com`), mais le sous-domaine `<slug>.teamtailor.com` répond quand même.

Recommandation : **ajouter Teamtailor aux ATS supportés** via `jobs.json`, qui contient la description complète. Le flux n'est pas documenté comme une API : il peut changer sans préavis, comme l'endpoint « widget » de Workable.

**Recruitee** : `https://<slug>.recruitee.com/api/offers/` répond sans clé avec `{"offers": [...]}`, où chaque Offre contient `title`, `location`, `city`, `country`, `locations[]`, `department` et la description. Vérifié sur `bunq`, `livestorm` et `hiflow`. Un slug inconnu renvoie 404, et un compte sans Offre renvoie `{"offers": []}` (datagalaxy, zenchef, deepomatic). Recruitee pèse peu en IDF dans cet échantillon (2 entreprises, 0 poste IA) : on peut le supporter, mais ce n'est pas prioritaire.

## 5. Non trouvés ou exclus

**Aucun board interrogeable trouvé** (slugs plausibles testés sur les 7 ATS, page carrière lue quand elle répondait) : Kyutai, LightOn, Bioptimus, Iktos, Gleamer, Zelros, Pleias, Sanas, Zama, Cosmian, Preligens, Exotec, Withings (403 sur la page carrière), Criteo (403), Lydia/Sumeria, Wandercraft et Akur8 (pages carrière vers Welcome to the Jungle, bien qu'Akur8 ait aussi un board Ashby, voir tableau B), Giskard (board Workable avec 1 Offre hors IDF ; Offres sur Welcome to the Jungle), InstaDeep (compte Workable vide), Spendesk (board Ashby vide), Capgemini, Accenture, Wavestone, Sia Partners, Thales, BNP Paribas, Société Générale, AXA, Sanofi (ATS propriétaire ou Workday).

**Welcome to the Jungle** (Welcome Kit) est l'ATS de nombreuses startups françaises (Giskard, Wandercraft, Descartes Underwriting en partie…) et n'a pas d'API publique : ces entreprises ne seront couvertes que par les emails d'alerte.

**Slug vérifié mais aucune Offre en IDF** (exclus des tableaux A et B) : Poolside, ElevenLabs, Perplexity, Scale AI, Wayve, PolyAI, Speechmatics, Glean, Attio, Lovable, Abridge, Cloudflare, Mozilla, Miro, Adaptive ML (`adaptive` sur Ashby, identité non confirmée), Swan, Moonshot, Homa, Sodexo, Keyrus. Plusieurs (Poolside, ElevenLabs) ont un bureau à Paris : ils pourront entrer plus tard si une Offre IDF passe le Pré-tri, selon le critère d'entrée de #23.

## 6. Proposition d'extrait pour `entreprises_cibles.yaml`

Les 48 entreprises du tableau A, de la plus fournie en postes IA à la moins fournie. Les 50 du tableau B sont à ajouter au cas par cas. Le champ `region: eu` est une proposition pour l'instance UE de Lever.

```yaml
entreprises_cibles:
  - nom: "Mistral AI"
    ats: ashby
    slug: "mistral.ai"
  - nom: "Alten"
    ats: smartrecruiters
    slug: "Alten"
  - nom: "Theodo"
    ats: lever
    slug: "theodo"
  - nom: "Devoteam"
    ats: smartrecruiters
    slug: "Devoteam"
  - nom: "Doctolib"
    ats: ashby
    slug: "doctolib"
  - nom: "Cohere"
    ats: ashby
    slug: "cohere"
  - nom: "Talan"
    ats: smartrecruiters
    slug: "Talan"
  - nom: "Sopra Steria"
    ats: smartrecruiters
    slug: "SopraSteria1"
  - nom: "OpenAI"
    ats: ashby
    slug: "openai"
  - nom: "Datadog"
    ats: greenhouse
    slug: "datadog"
  - nom: "Helsing"
    ats: greenhouse
    slug: "helsing"
  - nom: "Illuin Technology"
    ats: ashby
    slug: "illuin"
  - nom: "Qonto"
    ats: ashby
    slug: "qonto"
  - nom: "Artefact"
    ats: greenhouse
    slug: "artefact"
  - nom: "Shift Technology"
    ats: greenhouse
    slug: "shifttechnology"
  - nom: "Veepee"
    ats: lever
    slug: "veepee"
  - nom: "H Company"
    ats: ashby
    slug: "hcompany"
  - nom: "Doctrine"
    ats: lever
    slug: "doctrine"
  - nom: "Kpler"
    ats: lever
    slug: "kpler"
  - nom: "Ubisoft"
    ats: smartrecruiters
    slug: "ubisoft2"
  - nom: "Linkup"
    ats: ashby
    slug: "linkup"
  - nom: "Back Market"
    ats: ashby
    slug: "backmarket"
  - nom: "Voodoo"
    ats: ashby
    slug: "voodoo"
  - nom: "Anthropic"
    ats: greenhouse
    slug: "anthropic"
  - nom: "Databricks"
    ats: greenhouse
    slug: "databricks"
  - nom: "Scaleway"
    ats: lever
    slug: "scaleway"
  - nom: "Ekimetrics"
    ats: lever
    slug: "ekimetrics"
  - nom: "Aqemia"
    ats: teamtailor
    slug: "aqemia"
  - nom: "Pasqal"
    ats: teamtailor
    slug: "pasqal"
  - nom: "Descartes Underwriting"
    ats: teamtailor
    slug: "descartesunderwriting"
  - nom: "Nabla"
    ats: ashby
    slug: "nabla"
  - nom: "Owkin"
    ats: ashby
    slug: "owkin"
  - nom: "Photoroom"
    ats: ashby
    slug: "photoroom"
  - nom: "Ledger"
    ats: ashby
    slug: "ledger"
  - nom: "Pennylane"
    ats: ashby
    slug: "pennylane"
  - nom: "Inato"
    ats: ashby
    slug: "inato"
  - nom: "Hexa"
    ats: ashby
    slug: "hexa"
  - nom: "Algolia"
    ats: greenhouse
    slug: "algolia"
  - nom: "Aircall"
    ats: greenhouse
    slug: "aircallioinc"
  - nom: "Pigment"
    ats: lever
    slug: "pigment"
  - nom: "Alice & Bob"
    ats: lever
    slug: "alice-bob"
  - nom: "Gojob"
    ats: lever
    slug: "gojob"
  - nom: "Saint-Gobain"
    ats: smartrecruiters
    slug: "SaintGobain"
  - nom: "Hugging Face"
    ats: workable
    slug: "huggingface"
  - nom: "PayFit"
    ats: teamtailor
    slug: "payfit"
  - nom: "Deezer"
    ats: teamtailor
    slug: "deezer"
  - nom: "Hublo"
    ats: teamtailor
    slug: "hublo"
  - nom: "Ornikar"
    ats: teamtailor
    slug: "ornikar"
```

## 7. Limites et constats techniques

- **Workable limite fortement le débit** : après une centaine d'appels espacés de 0,35 s, l'endpoint widget a renvoyé des 429 (Hugging Face inclus). Le passage final a dû espacer les appels de 3 s, avec plusieurs tentatives. Pour le polling, il faudra un backoff sur 429. Les autres ATS n'ont jamais renvoyé de 429.
- **SmartRecruiters** : un slug inconnu renvoie 200 et une liste vide. Il faut donc vérifier l'identité à l'ajout. La casse du slug n'y compte pas (`Devoteam` = `devoteam`), pas plus que sur Ashby (`Linkup` = `linkup`).
- **Instance UE de Lever** : un board peut n'exister que sur `api.eu.lever.co` (Diabolocom). Le client doit essayer les deux instances, ou bien l'instance doit être stockée dans la liste.
- **Comptage IDF** : il repose sur le texte du lieu. Une Offre « Remote France » ou « Europe » n'est pas comptée, et un intitulé multi-sites qui contient Paris compte même si le poste est surtout ailleurs.
- **Classification IA** : c'est une heuristique sur le titre seul. Elle rate les intitulés vagues (« Software Engineer » dans une équipe IA) et compte parfois des postes IA mais non visés (« AI Architect » en conseil). Le Pré-tri et l'Adéquation font le vrai tri.
- **Photo à date** : les relevés datent des 1er et 2 décembre 2026. Le nombre d'Offres varie vite, surtout dans les startups (un board à 1 ou 2 Offres peut être vide la semaine suivante).

## Sources

- Docs officielles des API : [Greenhouse Job Board API](https://developers.greenhouse.io/job-board.html), [Lever Postings API](https://github.com/lever/postings-api), [Ashby Public Job Posting API](https://developers.ashbyhq.com/docs/public-job-posting-api), [SmartRecruiters Posting API](https://developers.smartrecruiters.com/docs/posting-api), [Teamtailor API](https://docs.teamtailor.com/) (authentifiée), [Recruitee Careers Site API](https://docs.recruitee.com/reference/intro-to-careers-site-api).
- Endpoint Workable widget et flux Teamtailor `jobs.json`/`jobs.rss` : non documentés officiellement, constatés par appel réel.
- Recherche précédente : `docs/research/sources-offres.md` (branche `research/sources-offres`, issue #2).
- Toutes les lignes des tableaux : appels réels du 2026-12-01/02.
