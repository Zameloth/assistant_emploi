# LinkedIn et l'extension navigateur : détection, contrat, sanctions

- **Date** : 2026-12-28 (toutes les consultations datent de ce jour)
- **Question** ([#122](https://github.com/Zameloth/assistant_emploi/issues/122)) : que risque l'utilisateur si l'extension lit une page LinkedIn dans son navigateur, et quelles règles réduisent ce risque ?

Légende : **[V]** vérifié sur source primaire, **[D]** déduit de sources primaires, **[NV]** non vérifié (source secondaire, ou partie en litige). Ceci n'est pas un avis juridique.

---

## Résumé

1. LinkedIn chercherait des extensions Chrome connues, par leur identifiant et un fichier `web_accessible_resources` [NV]. Une extension qui n'expose aucun fichier échappe à cette méthode [D].
2. La sonde serait limitée aux navigateurs Chromium [NV]. Sous Firefox, l'UUID aléatoire empêche de toute façon de reconnaître une extension par son adresse [V].
3. L'Accord d'utilisation interdit nommément les extensions qui copient des données, modifient l'apparence du site ou automatisent une activité [V]. **Une lecture sur un geste n'y échappe pas clairement** [D].
4. La sanction prévue est la restriction, la suspension ou la fermeture du compte [V]. Le procès contre Proxycurl visait une activité d'une autre nature : une revente de données à grande échelle, avec de faux comptes [D].

**Conséquence pour le projet** : les règles de l'[ADR 0006](../adr/0006-extension-navigateur-remplace-neko.md) (geste, lecture seule, rien d'injecté, l'ATS d'abord) réduisent la détection et le volume. Elles ne rendent pas la lecture conforme : c'est un risque accepté.

---

## 1. La sonde des extensions

### 1.1 Ce qui est rapporté

La description la plus détaillée vient de Fairlinked e.V., qui dit avoir lu le bundle JavaScript de LinkedIn de décembre 2025 (https://browsergate.eu/how-it-works/, modifiée le 2026-03-09) :

- **Sonde active** [NV] : le code appelle `fetch()` sur `chrome-extension://{id}/{fichier}` pour une liste d'identifiants. Si la requête aboutit, l'extension est installée. La liste comptait 5 459 entrées en décembre 2025 et 6 167 en février 2026.
- **Recherche dans le DOM** [NV] : le code cherche la chaîne `chrome-extension://` dans les nœuds de texte et les attributs de la page.
- **Limitée à Chrome** [NV] : « The extension scan runs only in Chrome-based browsers », d'après un test du user agent. La page ne dit pas si la recherche dans le DOM a la même limite.

**Fiabilité.** Fairlinked est partie prenante : The Next Web (2026-04-05) la relie à l'éditeur d'une extension restreinte par LinkedIn, débouté en référé à Munich en janvier 2026. Le même article dit que BleepingComputer a constaté la sonde par ses propres tests, et cite LinkedIn : « we do look for extensions that scrape data without members' consent or otherwise violate LinkedIn's Terms of Service » [NV]. LinkedIn y conteste l'usage qu'on lui prête, pas la recherche d'extensions. Source : https://thenextweb.com/news/linkedin-browsergate-extension-scanning-privacy-fingerprint. L'article de BleepingComputer a répondu 403 : je n'ai pas pu le lire. Je n'ai pas non plus examiné le code de LinkedIn.

### 1.2 Ce que garantissent les navigateurs

- **Chrome** [V] : « By default no resources are web accessible ». L'adresse a la forme `chrome-extension://[PACKAGE ID]/[PATH]`, et la documentation cite la prise d'empreinte des extensions installées comme raison de ce défaut. Source : https://developer.chrome.com/docs/extensions/reference/manifest/web-accessible-resources.
- **Firefox** [V] : l'adresse porte un UUID, pas l'identifiant de l'extension. « This ID is randomly generated for every browser instance », ce qui empêche un site de prendre l'empreinte du navigateur par ses extensions. Source : https://developer.mozilla.org/en-US/docs/Mozilla/Add-ons/WebExtensions/manifest.json/web_accessible_resources (modifiée le 2026-08-07).

### 1.3 Ce que cela donne pour l'extension

- Sans `web_accessible_resources`, la sonde active ne trouve rien, même sous Chrome et même si l'identifiant était dans la liste [D].
- Sans interface injectée, le DOM ne contient aucune adresse de l'extension à trouver [D].
- Cela ne couvre que ces deux méthodes. Une détection par le comportement (rythme des pages, volume) reste possible [D].

---

## 2. L'Accord d'utilisation

Source : https://www.linkedin.com/legal/user-agreement, en vigueur depuis le 3 novembre 2025 [V].

| Section | Ce qu'elle dit | Effet pour nous |
|---|---|---|
| § 1.1 | « When you use our Services you agree to all of these terms. » | L'usage vaut acceptation, avec ou sans compte |
| § 1.2 | « This Contract applies to Members and Visitors. » | La lecture sans compte par le worker ([#105](https://github.com/Zameloth/assistant_emploi/issues/105)) est visée aussi, d'après ce texte |
| § 8.2, point 2 | Interdit de développer ou d'utiliser des logiciels ou « any other means or processes (such as crawlers, browser plugins and add-ons or any other technology) » pour extraire ou copier les Services | Vise nommément les extensions |
| § 8.2, point 4 | Interdit de copier ou d'utiliser des informations tirées des Services sans l'accord du propriétaire du contenu | Vise le texte de l'Offre gardé par l'app |
| § 8.2, point 13 | « Use bots or other unauthorized automated methods to access the Services » | Exclut d'automatiser Easy Apply |
| § 8.2, point 15 | Interdit de superposer des éléments aux Services ou d'en modifier l'apparence | Exclut une interface injectée |

L'aide de LinkedIn reprend la règle : sont interdits les « browser plug-ins/extensions, or AI agents that copy data, modify the appearance of, or automate activity on LinkedIn's website » [V] (https://www.linkedin.com/help/linkedin/answer/a1341387).

**Lecture prudente** [D] : l'Accord ne prévoit pas d'exception pour un geste de l'utilisateur ni pour un usage personnel. Lire le texte d'une Offre affichée ressemble à un copier-coller, mais une extension qui le fait entre dans la lettre du point 2.

---

## 3. Les sanctions prévues

- **Accord, § 3.4** [V] : « LinkedIn reserves the right to restrict, suspend, or terminate your account if you breach this Contract » (https://www.linkedin.com/legal/user-agreement).
- **Aide, logiciels interdits** [V] : l'usage d'outils non autorisés « may result in a degraded user experience, restricted functionality, or account restriction » (https://www.linkedin.com/help/linkedin/answer/a1341387).
- **Aide, activité automatisée** [V] : pour un compte restreint, LinkedIn demande de désactiver l'extension en cause ; le compte est rétabli à la date indiquée dans la notification (https://www.linkedin.com/help/linkedin/answer/a1340567).

Je n'ai trouvé aucun chiffre sur la fréquence de ces restrictions. Le coût serait réel : l'utilisateur a besoin de son compte pour sa recherche.

---

## 4. Proxycurl

- **24 janvier 2025** [V] : LinkedIn annonce des poursuites contre Proxycurl « to enforce our User Agreement against data scraping and fake accounts » (https://news.linkedin.com/2025/linkedin-takes-legal-action-to-defend-member-privacy).
- **4 juillet 2025** [V] : Nubela, son éditeur, ferme le service « to comply with the legal settlement with LinkedIn », et parle d'une activité d'environ 10 M$ de revenus (https://nubela.co/blog/goodbye-proxycurl/).
- **28 juillet 2025** [V] : LinkedIn dit avoir « successfully resolved its lawsuit », qui portait sur « unauthorized data scraping, fraud, and trademark misuse » (https://news.linkedin.com/2025/LinkedInWinsLegalBattleToProtectMemberData).

Ce sont les déclarations des parties. L'affaire s'est close par un accord, dont ces pages ne donnent pas les termes : elle ne crée pas de précédent sur le fond [D].

**Ce qu'on en retient** [D] : l'affaire visait un service commercial et de faux comptes, loin d'un usage personnel. Mais si l'extension devenait publique, son éditeur « développerait » un outil au sens du § 8.2, point 2. Une version publique ne devrait donc rien contenir de propre à LinkedIn.
