# Assistance aux formulaires de candidature

> Recherche pour l'issue #3. Question : comment aider Théo à remplir les formulaires de candidature en ligne **en gardant sa supervision**, si possible **depuis son téléphone**, avec une étape locale dans le navigateur du poste de travail en repli ?
>
> Date : 2026-12-01. Sources primaires privilégiées (docs officielles, dépôts sources, CGU). Les affirmations non vérifiées sur une source primaire sont signalées par **[à valider]**.

## TL;DR

- **Aucune API « côté candidat » n'existe** pour soumettre une Candidature : les API de Greenhouse et Lever qui acceptent des candidatures exigent une clé détenue par l'employeur. Il faut donc passer par le **navigateur**, comme un humain.
- **La soumission finale doit rester un clic de Théo.** C'est le cœur de la supervision, et c'est aussi ce qui limite le risque vis-à-vis des CGU (LinkedIn, Indeed, HelloWork interdisent explicitement les robots) et des CAPTCHA (reCAPTCHA invisible chez Greenhouse, hCaptcha chez Oracle).
- **Option recommandée** : un **navigateur persistant sur le homelab** (Chromium dans un conteneur Neko, streamé en WebRTC), joignable via Tailscale. L'agent le pilote via CDP/Playwright, pré-remplit le formulaire depuis le Dossier de candidature (fichiers montés dans le conteneur, donc l'upload se fait côté serveur), puis **s'arrête avant « Envoyer »** et notifie Théo. Celui-ci ouvre le flux sur son téléphone, vérifie, corrige, gère CAPTCHA/connexion et soumet.
- **Socle indispensable, à faire en premier** : une **fiche de candidature mobile** (réponses prêtes à copier, PDF téléchargeables). Elle sert pour LinkedIn Easy Apply et Indeed, où l'automatisation est proscrite, et en secours partout ailleurs.
- **Repli sur le poste de travail** : Claude Code `--chrome` / Claude in Chrome en mode « Manually approve », ou l'extension gratuite Simplify Copilot, avec la soumission toujours faite par Théo.
- **Piste expérimentale** : `claude remote-control --chrome` permet de piloter depuis l'app mobile Claude une session Claude Code qui utilise Chrome sur la machine. À tester sur le homelab. Point bloquant : Claude in Chrome refuse de **créer des comptes**, ce que Workday exige souvent.

## 1. Contraintes structurantes

### 1.1 Pas d'API de soumission côté candidat

- **Greenhouse Job Board API** : seul l'endpoint de candidature (`POST https://boards-api.greenhouse.io/v1/boards/{board_token}/jobs/{id}`) est authentifié, en HTTP Basic avec la **clé API de l'employeur**. La doc recommande de passer par le serveur de l'employeur pour ne pas exposer la clé. Elle précise aussi que Greenhouse « will not reject applications that are missing required fields ». Source : [docs.greenhouse.io/job-board.html](https://docs.greenhouse.io/job-board.html)
- **Lever Postings API** : `POST /v0/postings/SITE/POSTING-ID?key=APIKEY`, avec une clé « qu'un Super Admin de votre compte peut générer ». Le CV n'est accepté qu'en multipart. Source : [github.com/lever/postings-api](https://github.com/lever/postings-api)
- Conclusion : ces API servent aux intégrations de l'employeur, pas au candidat. **Lecture seule possible** (les endpoints GET des job boards sont publics, ce qui est utile pour la découverte des Offres et pour connaître à l'avance les questions d'un formulaire), mais la soumission passe par le formulaire web.

### 1.2 Ce que disent les CGU des Sources

| Source | Clause | Conséquence |
|---|---|---|
| **LinkedIn** | Accord d'utilisation §8.2 : interdiction d'« utiliser des bots ou d'autres méthodes automatisées non autorisées pour accéder aux Services », et de développer ou utiliser des logiciels, scripts, robots ou modules de navigateur pour collecter des données. [linkedin.com/legal/user-agreement](https://www.linkedin.com/legal/user-agreement) | **Aucune automatisation d'Easy Apply.** Risque concret : restriction du compte LinkedIn, qui est un actif clé de la recherche. |
| **Indeed** | Conditions candidats, section « Postuler à des emplois » › « Limites » : « L'utilisation de technologies d'automatisation, d'écriture de scripts ou de bots […] en dehors des fournisseurs et des outils officiels d'Indeed est interdite. » [fr.indeed.com/legal](https://fr.indeed.com/legal) | Interdiction **explicite** de candidater par automatisation. |
| **HelloWork** | Art. 2 : « Automated systems or software accessing the Website are expressly considered as non-legitimate users ». [hellowork-group.com, CGU Emploi](https://www.hellowork-group.com/en/legal/terms-conditions-emploi-en/) | Accès automatisé réputé illégitime. |
| **Welcome to the Jungle** | Art. 10 : interdiction de « développer, soutenir ou utiliser tout logiciel, dispositif, script, robot ou tout autre moyen ou procédé » pour scraper, copier ou télécharger le site. Les candidatures automatisées ne sont pas mentionnées explicitement. [welcometothejungle.com/fr/pages/terms](https://www.welcometothejungle.com/fr/pages/terms) | Zone grise. La formulation générale « tout autre moyen ou procédé » peut être invoquée. |
| **ATS employeurs** (Workday, Greenhouse, Lever…) | Les CGU du site carrière de chaque employeur s'appliquent. Pas de clause type vérifiée **[à valider au cas par cas]**. | Risque surtout **réputationnel** : une Candidature bâclée ou incohérente. Les contrôles anti-bot (ci-dessous) pèsent davantage. |

Lecture pragmatique : un humain qui relit et **clique lui-même sur « Envoyer »**, aidé d'un pré-remplissage, reste proche d'un gestionnaire de mots de passe ou d'un autofill. C'est l'usage que promeut Simplify Copilot (§3.4). L'automatisation de bout en bout, en revanche, est clairement visée par LinkedIn et Indeed. Ceci n'est pas un avis juridique.

### 1.3 CAPTCHA et anti-bot

- **Greenhouse** utilise Google reCAPTCHA sur ses job boards. Par défaut il est invisible et analyse « mouse movements and typing patterns ». Selon la sensibilité choisie par l'employeur, le candidat peut devoir vérifier son e-mail par code. Si le contrôle invisible échoue à la soumission, un captcha visible s'affiche. Sources : [support Greenhouse 115005448066](https://support.greenhouse.io/hc/en-us/articles/115005448066), [release notes 2023-09-08](https://support.greenhouse.io/hc/en-us/articles/18529082909979-Release-Notes-2023-September-8)
- **Oracle Recruiting** (successeur de Taleo) propose hCaptcha sur les pages de candidature. Source : [docs.oracle.com, Enable hCaptcha](https://docs.oracle.com/en/cloud/saas/talent-management/23d/faimh/enable-hcaptcha.html) (page dynamique, contenu non lu intégralement **[à valider]**).
- Les solveurs automatiques de CAPTCHA ne sont fournis que par les **offres cloud** : Browser Use Cloud ([README](https://github.com/browser-use/browser-use)) et Skyvern Cloud, où les mesures anti-bot sont exclues de la licence AGPL ([README](https://github.com/Skyvern-AI/skyvern)). Claude in Chrome s'interdit de « bypass bot authorizations » ([guide des permissions](https://support.claude.com/en/articles/12902446-claude-in-chrome-permissions-guide)), et Claude Code « pauses and asks you to handle it manually » face à un CAPTCHA ([code.claude.com/docs/en/chrome](https://code.claude.com/docs/en/chrome)).
- **Conséquence pour le design** : le CAPTCHA est **une étape humaine**, traitée au moment où Théo supervise, juste avant la soumission. C'est cohérent avec reCAPTCHA invisible, qui évalue justement l'interaction au moment de l'envoi. Avantage du homelab : une IP résidentielle, mieux notée qu'une IP de datacenter **[à valider, comportement non documenté publiquement]**.

### 1.4 Comptes et sessions

- **Workday** : chaque employeur a son propre tenant et son propre compte « Candidate Home ». L'employeur peut **exiger ce compte pour toute candidature**. L'identifiant est l'e-mail ; la connexion via Google ou Apple est possible si l'employeur l'a activée, et dans ce cas il faut toujours se reconnecter par le même fournisseur. Sources : [doc.workday.com, Career Sites](https://doc.workday.com/admin-guide/en-us/human-capital-management/recruiting/career-sites/gtv1538650489786.html), [kb.wisconsin.edu/workday/152462](https://kb.wisconsin.edu/workday/152462). En pratique, il faut donc **un compte par employeur**, avec un gestionnaire de mots de passe.
- **LinkedIn, Indeed, WTTJ, HelloWork** : un compte unique par Source, avec une session persistante.
- **Greenhouse, Lever, Teamtailor, SmartRecruiters** : en général **sans compte**, via un formulaire public **[à valider par échantillonnage d'Offres réelles]**.
- **Implications** :
  - Le navigateur outillé doit avoir un **profil persistant** : `launch_persistent_context` ou `user_data_dir` côté Playwright ([doc Playwright](https://playwright.dev/python/docs/api/class-browsertype#browser-type-connect-over-cdp)), « persistent cookies » côté Neko ([README Neko](https://github.com/m1k1o/neko)).
  - **La connexion et la création de compte restent à la main de Théo.** Claude in Chrome les interdit d'ailleurs (« Creating accounts » figure parmi les actions prohibées, [guide des permissions](https://support.claude.com/en/articles/12902446-claude-in-chrome-permissions-guide)).
  - Les identifiants ne doivent pas transiter par le LLM. Stagehand met cela en avant : `observe()` renvoie des sélecteurs, « so credentials never reach the model » ([README Stagehand](https://github.com/browserbase/stagehand)).

### 1.5 Upload de fichiers

- Playwright : `set_input_files()` sur l'`<input type="file">`, ou `expect_file_chooser()` puis `set_files()` pour les inputs créés dynamiquement. On peut aussi passer un buffer en mémoire. [playwright.dev/python/docs/input#upload-files](https://playwright.dev/python/docs/input#upload-files)
- browser-use : `upload_file(selector, path)` pour les fichiers placés dans le `workspace` de l'agent ([README](https://github.com/browser-use/browser-use)).
- Claude Code + Chrome : « Claude Code reads the file and sends its contents to the browser, so uploads work in both local and remote sessions ». Limite de **10 Mo** par upload ([code.claude.com/docs/en/chrome](https://code.claude.com/docs/en/chrome)). L'extension Claude in Chrome seule ne documente que l'upload d'**images** ([getting started](https://support.claude.com/en/articles/12012173-getting-started-with-claude-in-chrome)).
- **Point clé pour le téléphone** : si le navigateur tourne sur le homelab, les PDF du Dossier de candidature y sont déjà, dans un volume monté. L'upload ne passe jamais par le téléphone. Inversement, l'image standalone `kasmweb/chrome` ne gère pas l'upload ou le download depuis le client sans l'orchestrateur Kasm Workspaces ([Docker Hub kasmweb/chrome](https://hub.docker.com/r/kasmweb/chrome)). C'est sans importance ici, puisque les fichiers sont côté serveur.
- Piège connu : le **parsing de CV** de certains ATS. Chez SmartRecruiters, l'upload du CV pré-remplit le formulaire et peut écraser des champs déjà saisis ([SAP KBA 3768717](https://userapps.support.sap.com/sap/support/knowledge/en/3768717), [SAP Learning](https://learning.sap.com/courses/smartrecruiters-for-sap-successfactors-academy/exploring-the-candidate-experience)). Ordre recommandé : **uploader le CV d'abord, puis vérifier et compléter les champs**.

## 2. Panorama des formulaires (ATS et Sources courants en France)

| ATS / Source | Compte requis | Forme typique du formulaire | Anti-bot connu | Automatisable (supervisé) ? |
|---|---|---|---|---|
| **Workday** | Souvent oui, un par employeur (Candidate Home) | Assistant **multi-étapes** (5 à 7 pages) : CV avec parsing, ressaisie expériences et formations, questions, auto-déclarations. Le plus long. | Variable **[à valider]** | Oui, mais c'est le plus coûteux. Le compte est créé par Théo. |
| **Taleo / Oracle Recruiting** | Souvent oui | Multi-étapes, parfois import LinkedIn/Indeed ([Oracle, Profile Import](https://docs.oracle.com/en/cloud/saas/taleo-enterprise/otcug/c-profileimportoptionsforcandidates.html)) | hCaptcha possible | Oui, difficile |
| **SmartRecruiters** | Non en général | Une page, parsing du CV, « Apply with LinkedIn » ([LinkedIn, intégration](https://business.linkedin.com/hire/hiring-integrations/smartrecruiters)) | **[à valider]** | Oui |
| **Teamtailor** (très répandu chez les startups et scale-ups françaises) | Non | Une page, champs personnels configurables, questions avec **logique conditionnelle**, questions vidéo possibles, « Apply with » profils sociaux ([support Teamtailor](https://support.teamtailor.com/en/articles/5187396-create-a-smooth-application-experience)) | **[à valider]** | Oui, simple. Une question vidéo reste humaine. |
| **Greenhouse** | Non | Une page : identité, CV, lettre, questions personnalisées, EEO (US) | reCAPTCHA invisible, code e-mail possible | Oui, simple. La soumission doit être humaine (reCAPTCHA). |
| **Lever** | Non | Une page : CV, liens, questions | **[à valider]** | Oui, simple |
| **Welcome to the Jungle** | Oui (compte WTTJ) | Formulaire WTTJ (CV, lettre, questions) **ou** redirection vers l'ATS de l'employeur **[à valider]** | **[à valider]** | Pré-remplissage possible mais zone grise CGU (§1.2). Préférer la fiche mobile ou la supervision stricte. |
| **LinkedIn Easy Apply** | Oui | Modale multi-étapes dans LinkedIn, questions de présélection | Oui (détection d'automatisation) | **Non** (CGU §8.2). Fiche mobile uniquement, Théo remplit dans l'app LinkedIn. |
| **Indeed (candidature simplifiée)** | Oui | Modale Indeed, profil et CV Indeed | Oui | **Non** (CGU explicites). Fiche mobile uniquement. |
| **HelloWork** | Oui | Formulaire HelloWork ou redirection | **[à valider]** | **Non** recommandé (CGU art. 2). Fiche mobile. |

Remarque : beaucoup d'Offres vues sur LinkedIn, WTTJ, HelloWork ou Indeed **redirigent vers l'ATS de l'employeur**. Dans ce cas, la Candidature se fait sur l'ATS, qui est automatisable en mode supervisé. Il faut que l'agent identifie la page de candidature finale (URL `myworkdayjobs.com`, `boards.greenhouse.io`, `jobs.lever.co`, `*.teamtailor.com`, `jobs.smartrecruiters.com`…) et choisisse le mode adapté.

## 3. État de l'art des outils

### 3.1 Claude in Chrome et Claude Code `--chrome`

- **Extension Claude in Chrome** : réservée aux plans payants (Pro, Max, Ultra, Team, Enterprise) et à **Chrome desktop uniquement**, « not supported on […] mobile devices ». Les sessions du panneau latéral sont rattachées au compte et visibles depuis l'app mobile Claude, mais piloter Chrome depuis une autre surface exige l'app Claude Desktop ouverte et connectée. [support.claude.com, getting started](https://support.claude.com/en/articles/12012173-getting-started-with-claude-in-chrome)
- **Permissions** : trois modes, « Manually approve » (validation de chaque action), « Automatically approve » (par défaut) et « Skip all approvals ». Dans tous les modes, une permission explicite est requise pour « inputting potentially sensitive information ». Sont **interdits** quelle que soit la configuration : achats, **création de comptes**, données de carte ou de pièce d'identité. [guide des permissions](https://support.claude.com/en/articles/12902446-claude-in-chrome-permissions-guide)
- **Claude Code + Chrome** (`claude --chrome`) : il partage la session de connexion du navigateur, agit dans une fenêtre visible, **met en pause sur login et CAPTCHA**, remplit des formulaires et uploade des fichiers locaux (10 Mo). Il fonctionne sous Linux (fichier native messaging `~/.config/google-chrome/NativeMessagingHosts/…`), pas sous WSL. Il exige une connexion claude.ai : pas de clé API. [code.claude.com/docs/en/chrome](https://code.claude.com/docs/en/chrome)
- **Remote Control** : `claude remote-control --chrome` lance un serveur dont les sessions peuvent **utiliser Chrome sur la machine** pendant qu'on travaille depuis un autre appareil. On s'y connecte depuis l'app mobile Claude (QR code) ou claude.ai/code. La machine et le processus `claude` doivent rester actifs. Plans Pro et supérieurs, pas de clé API. [code.claude.com/docs/en/remote-control](https://code.claude.com/docs/en/remote-control)
- **Intérêt** : un excellent outil de pré-remplissage, qui lit le Dossier de candidature et remplit sans code spécifique. **Limites** : interdiction de créer des comptes (Workday), dépendance à l'abonnement, usage hors serveur conçu pour un poste avec écran. Le montage sur un homelab headless (Chrome dans Xvfb ou un conteneur Neko, plus `claude` dans le même environnement) **n'est pas documenté** **[à valider par prototype]**.

### 3.2 Playwright + LLM (« fait maison »)

- Playwright (Python) pilote Chromium. `connect_over_cdp()` s'attache à un navigateur **déjà lancé**, par exemple celui du conteneur streamé, avec une « significantly lower fidelity » que le protocole Playwright natif. `launch_persistent_context()` conserve cookies et stockage dans un `user_data_dir`. [doc Playwright BrowserType](https://playwright.dev/python/docs/api/class-browsertype#browser-type-connect-over-cdp)
- Schéma : extraire le DOM ou l'arbre d'accessibilité du formulaire, demander au LLM un mapping champ → valeur depuis le Dossier de candidature (sortie JSON structurée), remplir via les locators, faire une capture, **puis s'arrêter**. Les sélecteurs connus par ATS (Greenhouse, Lever, Teamtailor ont des DOM stables) peuvent être codés en dur et le LLM réservé aux questions libres.
- C'est le plus maîtrisable : aucune soumission possible si le code ne clique jamais sur le bouton final, journalisation complète, coût LLM faible.

### 3.3 Frameworks d'agents navigateur

- **browser-use** (MIT, Python) : agent LLM sur CDP brut. Il peut piloter « the Chrome you have open, with your logins » ou un Chromium avec `user_data_dir` persistant. Supporte Anthropic, OpenAI, Google et Ollama. `upload_file`. La **live view** et le **solveur de CAPTCHA** sont réservés au cloud. L'« human approval for sensitive steps » est présentée comme une fonctionnalité **entreprise**. [github.com/browser-use/browser-use](https://github.com/browser-use/browser-use)
- **Stagehand** (MIT, TypeScript, Python, Go ; Browserbase) : primitives `act`, `observe`, `extract`, auto-réparation quand le site change. `observe()` renvoie des sélecteurs pour que les identifiants n'atteignent pas le modèle. Il tourne en local avec Chrome ; la mise en cache, les proxies et les enregistrements de session sont côté Browserbase. [github.com/browserbase/stagehand](https://github.com/browserbase/stagehand)
- **Skyvern** (AGPL-3.0, auto-hébergeable en `docker compose`) : cite explicitement « Automate the job application process » comme cas d'usage. Gère la 2FA (TOTP, e-mail, SMS) et **diffuse en direct le viewport** du navigateur. Solveurs de CAPTCHA et proxies uniquement dans le cloud. Plus lourd (Postgres, API, UI) et orienté exécution autonome. [github.com/Skyvern-AI/skyvern](https://github.com/Skyvern-AI/skyvern)
- Avis : pour **un seul utilisateur** et **une dizaine d'ATS**, un agent générique apporte surtout de la robustesse sur les formulaires inconnus (Workday). Playwright + LLM ciblé, éventuellement avec `act`/`observe` de Stagehand ou browser-use en secours sur les pages inconnues, offre le meilleur rapport contrôle/effort.

### 3.4 Extensions d'autofill

- **Simplify Copilot** (gratuit, sans limite) : remplit les formulaires sur « over 100 job boards and application portals », dont Workday, Greenhouse, iCIMS, Taleo, Avature, Lever et SmartRecruiters. Il génère des réponses IA aux questions spécifiques. **Le candidat relit et soumet lui-même** ; « Autopilot » est l'offre séparée qui soumet à sa place. [simplify.jobs/copilot](https://simplify.jobs/copilot)
- Limites : extension desktop, orientée marché US (champs EEO, autorisation de travail US) ; couverture des ATS français (Teamtailor, WTTJ) **[à valider]**. Le profil est stocké chez un tiers, sans lien avec le Dossier de candidature adapté à chaque Offre. Utile comme **repli local à effort zéro**.

### 3.5 Navigateur distant sur le homelab, streamé vers le téléphone

| Solution | Principe | Points forts | Limites |
|---|---|---|---|
| **Neko** ([github.com/m1k1o/neko](https://github.com/m1k1o/neko), [docs](https://neko.m1k1o.net/docs/v3/introduction)) | Navigateur virtuel auto-hébergé dans Docker, **streamé en WebRTC** (« smooth video […] not images sent over WebSockets ») | Images Chromium et Google Chrome prêtes (`ghcr.io/m1k1o/neko/chromium`), **contrôle multi-participants** (l'agent et Théo sur la même session), cookies persistants, extensions configurables | Ergonomie mobile non documentée **[à valider]**. WebRTC demande des ports UDP, à configurer pour Tailscale **[à valider]**. |
| **Kasm** (`kasmweb/chrome`) ([Docker Hub](https://hub.docker.com/r/kasmweb/chrome)) | Chrome accessible dans le navigateur web (port 6901, `VNC_PW`) | Démarrage en une commande | En standalone, pas d'upload, de download ni d'audio sans Kasm Workspaces. Profil non persistant par défaut. |
| **noVNC + Xvfb + Chromium** (montage maison) | VNC dans le navigateur | Simple, universel | Image moins fluide que WebRTC, saisie mobile médiocre **[à valider]** |
| **Browserless Live URL** ([docs Browserless](https://docs.browserless.io/baas/interactive-browser-sessions/hybrid-automation)) | `Browserless.liveURL` via CDP : lien éphémère où l'humain clique, tape et touche, avec boutons « Done » / « Couldn't do it » et l'événement `Browserless.liveComplete` | **Conçu exactement pour la reprise en main humaine** (login, 2FA, CAPTCHA). Viewport adapté à l'écran mobile, qualité réglable « useful on mobile ». | Documenté pour le cloud et le **self-hosted Enterprise** uniquement. Payant. |
| **Screencast CDP maison** ([Page.startScreencast](https://chromedevtools.github.io/devtools-protocol/tot/Page/#method-startScreencast)) | Images JPEG poussées par Chrome, réinjection des entrées via `Input.dispatch*Event` | Page web sur mesure, pensée mobile (aperçu, bouton « Valider », champs éditables) | Domaine marqué expérimental. Beaucoup de code pour une saisie correcte (clavier mobile, IME). |
| **Live view browser-use / Skyvern** | Lien de visualisation et de contrôle | Prêts à l'emploi | browser-use : cloud uniquement. Skyvern : vue de suivi, reprise en main peu documentée. |

**Accès depuis le téléphone** : exposer le service uniquement sur le tailnet (Tailscale sur le téléphone), sans exposition publique. Les liens de contrôle sont des secrets au porteur : « Anyone with the link can control the browser » (browser-use) et « Treat the link as a bearer secret » (Browserless).

## 4. Options viables, classées

Principe commun à toutes : **l'agent prépare, Théo soumet.** L'agent ne clique jamais sur le bouton final. Chaque Candidature consigne ce qui a été rempli (capture et valeurs) dans le Dépôt emploi.

### Option 1 : navigateur supervisé sur le homelab (recommandée)

- **Architecture** :
  1. Conteneur **Neko Chromium** avec un profil persistant (volume) et le dossier des Dossiers de candidature monté en lecture seule. Port CDP exposé **uniquement** au réseau Docker interne.
  2. Le service agent (Python) se connecte en `connect_over_cdp`, ouvre l'URL de candidature, uploade CV et lettre (`set_input_files` depuis le volume) et remplit les champs : sélecteurs connus par ATS, plus LLM pour le mapping et les questions libres.
  3. Il s'arrête **avant la soumission**, fait une capture plus un récapitulatif champ par champ, puis envoie une notification (même canal que le Digest) avec le lien Neko.
  4. Théo ouvre Neko sur son téléphone via Tailscale, prend le contrôle, corrige, se connecte ou crée le compte si besoin, résout le CAPTCHA et clique « Envoyer ».
  5. L'agent détecte la page de confirmation et met à jour la Candidature.
- **UX téléphone** : un vrai navigateur desktop sur petit écran ; le zoom et le clavier sont parfois laborieux. On peut l'améliorer en faisant **corriger les champs par l'agent sur demande textuelle** (« mets 45 k€ au salaire »), et en lisant le récapitulatif dans une page mobile avant d'ouvrir le flux.
- **Effort** : moyen. Environ 1 à 2 jours pour Neko + Tailscale + CDP + Greenhouse/Lever/Teamtailor, puis un effort incrémental par ATS (Workday : plusieurs jours, maintenance continue).
- **Limites** : Workday reste long et fragile. Fidélité CDP réduite. Le premier login ou la création de compte par employeur est manuel. Possibles détections anti-bot de Chromium piloté par CDP **[à valider]**. À **ne pas** utiliser sur LinkedIn, Indeed ou HelloWork.

### Option 2 : fiche de candidature mobile (socle, toujours disponible)

- L'agent produit, pour chaque Candidature, une page mobile servie sur le tailnet : réponses aux questions types, champs usuels (salaire, disponibilité, liens) avec **boutons « copier »**, et PDF téléchargeables. Théo remplit lui-même dans l'app ou le site (LinkedIn Easy Apply, Indeed, WTTJ, HelloWork).
- **UX téléphone** : la meilleure en fluidité pour les modales courtes (Easy Apply), sans risque CGU ni CAPTCHA.
- **Effort** : faible (moins d'une journée, réutilise le Dossier de candidature).
- **Limites** : aucun gain de saisie sur les formulaires longs (Workday) ; l'upload depuis le téléphone suppose d'avoir téléchargé les PDF.

### Option 3 : étape locale sur le poste de travail (repli)

- Variante A : **Claude Code `--chrome`** sur le poste, avec une consigne du type « remplis le formulaire à <URL> avec le Dossier X, ne soumets pas ». Mode « Manually approve » ou validation des permissions par site ; le login et le CAPTCHA reviennent à Théo.
- Variante B : **Simplify Copilot**, en un clic, puis relecture et collage des réponses spécifiques depuis le Dossier.
- **UX** : bureau uniquement, confortable, la meilleure fiabilité perçue.
- **Effort** : quasi nul.
- **Limites** : pas de téléphone. Claude in Chrome ne crée pas de comptes. Simplify ne connaît pas le Dossier adapté et cible le marché US.

### Option 4 : Claude Code Remote Control + Chrome sur le homelab (expérimentale)

- `claude remote-control --chrome` tourne sur le homelab, dans un environnement graphique (le conteneur Neko avec Chrome et l'extension Claude in Chrome). Théo dialogue et **approuve les actions depuis l'app mobile Claude**, et suit visuellement via Neko.
- **Intérêt** : presque aucun code de remplissage ; l'UX d'approbation mobile est native.
- **Limites** : montage headless non documenté (extension, native messaging, Xvfb) **[à valider]**. Interdiction de créer des comptes. Dépendance au plan Claude. Coût en tokens des actions par captures. Moins déterministe que l'option 1.

### Options écartées

- **Soumission par API** : impossible sans clé de l'employeur (§1.1).
- **Soumission entièrement autonome** (Skyvern ou browser-use en mode autonome, Simplify Autopilot) : contraire à l'exigence de supervision. Les CAPTCHA ne se résolvent qu'avec des solveurs cloud. Risque CGU élevé.
- **Automatisation de LinkedIn Easy Apply et d'Indeed** : interdite par les CGU, avec un risque pour le compte.

## 5. Recommandation

1. **Commencer par l'option 2** (fiche mobile) : faible coût, couvre toutes les Sources, sans risque.
2. **Construire l'option 1** pour les ATS « sans compte » à forte fréquence (Teamtailor, Greenhouse, Lever, SmartRecruiters), puis Workday si le volume le justifie. La **soumission reste toujours humaine**.
3. Garder l'**option 3** comme repli immédiat au bureau.
4. **Prototyper l'option 4** à l'occasion : si le montage fonctionne, elle peut remplacer le code de remplissage de l'option 1, en gardant Neko pour la vue.

## 6. Questions ouvertes à valider

- Ergonomie réelle de Neko sur téléphone (saisie, zoom, latence) via Tailscale, et configuration WebRTC (`NEKO_WEBRTC_*`, plage UDP, NAT 1:1 vers l'IP tailnet).
- Détection d'un Chromium piloté par CDP sur Workday et Greenhouse (score reCAPTCHA) depuis une IP résidentielle.
- Répartition réelle des ATS dans les Offres ciblées par Théo (AI Engineer, Paris) : un échantillonnage sur les Offres collectées par la découverte (issue liée) dira où investir.
- Fonctionnement de Claude in Chrome dans un Chrome conteneurisé, piloté par `claude remote-control --chrome`.
- Couverture de Simplify Copilot sur Teamtailor et WTTJ.

## Sources

- Greenhouse Job Board API : https://docs.greenhouse.io/job-board.html
- Greenhouse reCAPTCHA : https://support.greenhouse.io/hc/en-us/articles/115005448066 ; https://support.greenhouse.io/hc/en-us/articles/18529082909979-Release-Notes-2023-September-8
- Lever Postings API : https://github.com/lever/postings-api
- Workday Candidate Home : https://doc.workday.com/admin-guide/en-us/human-capital-management/recruiting/career-sites/gtv1538650489786.html ; https://kb.wisconsin.edu/workday/152462
- Oracle Recruiting / Taleo : https://docs.oracle.com/en/cloud/saas/talent-management/23d/faimh/enable-hcaptcha.html ; https://docs.oracle.com/en/cloud/saas/taleo-enterprise/otcug/c-profileimportoptionsforcandidates.html
- SmartRecruiters : https://business.linkedin.com/hire/hiring-integrations/smartrecruiters ; https://userapps.support.sap.com/sap/support/knowledge/en/3768717 ; https://learning.sap.com/courses/smartrecruiters-for-sap-successfactors-academy/exploring-the-candidate-experience
- Teamtailor : https://support.teamtailor.com/en/articles/5187396-create-a-smooth-application-experience
- CGU LinkedIn : https://www.linkedin.com/legal/user-agreement
- CGU Indeed : https://fr.indeed.com/legal
- CGU HelloWork : https://www.hellowork-group.com/en/legal/terms-conditions-emploi-en/
- CGU Welcome to the Jungle : https://www.welcometothejungle.com/fr/pages/terms
- Claude in Chrome : https://support.claude.com/en/articles/12012173-getting-started-with-claude-in-chrome ; https://support.claude.com/en/articles/12902446-claude-in-chrome-permissions-guide
- Claude Code + Chrome : https://code.claude.com/docs/en/chrome
- Claude Code Remote Control : https://code.claude.com/docs/en/remote-control
- Playwright : https://playwright.dev/python/docs/api/class-browsertype#browser-type-connect-over-cdp ; https://playwright.dev/python/docs/input#upload-files
- browser-use : https://github.com/browser-use/browser-use
- Stagehand : https://github.com/browserbase/stagehand
- Skyvern : https://github.com/Skyvern-AI/skyvern
- Simplify Copilot : https://simplify.jobs/copilot
- Neko : https://github.com/m1k1o/neko ; https://neko.m1k1o.net/docs/v3/introduction
- Kasm : https://hub.docker.com/r/kasmweb/chrome
- Browserless Live URL : https://docs.browserless.io/baas/interactive-browser-sessions/hybrid-automation
- Chrome DevTools Protocol, Page.startScreencast : https://chromedevtools.github.io/devtools-protocol/tot/Page/#method-startScreencast
