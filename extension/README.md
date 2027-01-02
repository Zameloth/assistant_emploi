# Extension navigateur

Le panneau de l'Assistant emploi dans Firefox et Chrome ([ADR 0006](../docs/adr/0006-extension-navigateur-remplace-neko.md)). WXT et TypeScript, manifest V3, Node 24 ou plus.

- `npm ci`, une fois.
- `npm run dev:firefox` : build, puis `web-ext run` ouvre Firefox avec l'extension, dans un profil jetable.
- `npm run build` : les deux builds, dans `.output/firefox-mv3` et `.output/chrome-mv3`. Sous Chrome : `chrome://extensions`, mode développeur, « Charger l'extension non empaquetée », puis choisir `.output/chrome-mv3`.
- `npm test`, `npm run typecheck`, `npm run format:check`, et `npm run lint:firefox` (après un build).

## Réglages

1. Dans la page d'options, l'adresse de l'app sur le tailnet.
2. Côté app, `ORIGINES_EXTENSION` (`.env`) : l'origine que la page d'options affiche, une par navigateur, séparées par des virgules. Firefox la tire au hasard à chaque installation : elle change après une désinstallation, ou avec le profil jetable de `dev:firefox`. Sans elle, le panneau affiche l'app mais ne suit pas les onglets, et le dit.

L'icône de l'extension ouvre le panneau, « Lire cette Offre » au clic droit dans une page aussi.

## Lire et enregistrer une page

« Lire cette page » et « Enregistrer cette page », dans le panneau, agissent sur l'onglet de la Candidature, à défaut sur l'onglet actif. Il faut d'abord cliquer sur l'icône de l'extension devant la page : ce clic donne l'accès (`activeTab`), pas un clic dans le panneau. Sous Firefox, il est à refaire à chaque page chargée.

Un formulaire Greenhouse, Ashby ou Lever intégré au site d'une entreprise demande en plus « Autoriser les formulaires intégrés », dans la page d'options. Une iframe visible non lue est signalée.

## Pré-remplir

« Pré-remplir » remplit le formulaire de l'onglet de la Candidature (à défaut, de l'onglet actif) avec le Dossier : textes, CV et lettre. Chaque champ est entouré selon son état ; l'utilisateur relit et soumet lui-même. Mêmes accès que pour lire : l'icône devant la page, et « Autoriser les formulaires intégrés » pour un formulaire Greenhouse, Ashby ou Lever intégré au site d'une entreprise.

Le script qui écrit (`remplissage.js`) n'est injecté que dans un cadre de la liste blanche (`src/remplissage.ts`). L'app calcule le plan ; la SPA lui passe l'inventaire des champs et rend au panneau les PDF et les textes. `tests/test_extension_pre_remplissage.py`, à la racine, compare le résultat à celui de `pilote` dans Chromium.

## Lire une Offre

Quand l'onglet affiché est la page d'une Offre sans texte complet, le panneau propose « Lire cette Offre » (là aussi, après un clic sur l'icône devant la page). Plus court : « Lire cette Offre » au clic droit dans la page ouvre le panneau, donne l'accès et lance la lecture ; si l'ATS de l'Offre est connu, le panneau propose d'abord de l'ouvrir. L'extension prélève dans la page affichée les blocs JSON-LD `JobPosting` et le bloc de description, sans aucune requête vers le site ; l'app en tire le texte et relance l'Adéquation. Sur LinkedIn, si l'ATS de l'Offre est connu, le panneau propose d'abord de l'ouvrir.

« Rattacher cette page » : quand « Postuler », cliqué par l'utilisateur sur LinkedIn ou Indeed par exemple, mène à une page que l'app ne connaît pas, le panneau propose de la rattacher à la dernière Offre ouverte dans l'app (depuis moins de 12 heures). Mêmes accès : l'icône, ou le clic droit, devant la page. Rien n'est proposé sur LinkedIn, Indeed, HelloWork ni Welcome to the Jungle. Si la page est déjà celle d'une autre Offre, le panneau propose de fusionner les deux, après confirmation : aucune lecture de la page.

Pour savoir si l'onglet est celui d'une Offre, le panneau ouvert donne à l'app l'adresse de chaque onglet affiché dans sa fenêtre. L'app ne la garde pas (sauf celle d'une page rattachée) et ne la journalise pas.

## Scripts DOM

Les scripts exécutés dans les pages sont ceux de `src/assistant_emploi/navigateur/` : `scripts/scripts-dom.ts` les assemble au build. L'archive des sources remise à AMO part donc de la racine du dépôt (`zip.sourcesRoot`). `tests/test_extension_lecture.py`, à la racine, charge l'extension dans Chromium et compare sa lecture à celle de `pilote`.

## Règles vérifiées par les tests

`tests/manifest.test.ts` construit les deux manifests et applique `tests/regles-manifest.ts` : ni `web_accessible_resources`, ni `content_scripts`, ni `externally_connectable` ; permissions limitées à `activeTab`, `scripting`, `tabs`, `storage` et `contextMenus` (et `sidePanel` sous Chrome, qui l'exige pour le panneau) ; hôtes tous optionnels et tirés de la liste blanche.

La liste blanche d'écriture est dans `src/liste-blanche.ts`, seule source pour le manifest et pour le code d'injection. `tests/test_extension_liste_blanche.py`, à la racine, vérifie son accord avec `reconnaitre_ats`.

L'ADR 0006 prévoit aussi une permission d'hôte optionnelle sur l'app, pour les appels directs de l'extension. Elle n'est pas déclarée, et les tests la refuseraient : le panneau n'appelle pas l'API, il passe par la SPA ([#125](https://github.com/Zameloth/assistant_emploi/issues/125)). Les PDF de « Pré-remplir » passent aussi par la SPA. La règle est à élargir au premier appel direct.

## Release

Une fois : créer un compte sur [addons.mozilla.org](https://addons.mozilla.org/developers/), y générer des clés d'API, et les mettre dans les secrets du dépôt `AMO_JWT_ISSUER` et `AMO_JWT_SECRET`. Sans eux, le job `signature` est sauté.

Ensuite, depuis `main` propre et poussée, à la racine du dépôt :

```sh
make release-extension VERSION=0.4.0
```

La commande lance les vérifications (`npm run verifier`), monte la version, committe, tague `extension-v0.4.0` et pousse le tout. Le workflow « Extension » fait signer le `.xpi` par AMO, puis publie la release GitHub : le `.xpi`, `updates.json`, le zip Chrome, et en notes les commits de l'extension depuis le tag précédent.

Si le workflow échoue, relancer les jobs en échec (`gh run rerun <id> --failed`) : une version déjà envoyée à AMO est reprise, pas renvoyée. Seule une version refusée par AMO demande un nouveau numéro.

### Firefox

La première fois, ouvrir le `.xpi` de la release avec Firefox. Ensuite, Firefox lit `updates.json` à l'`update_url` du manifest et installe seul les nouvelles versions (la 0.1.0, sans `update_url`, est à remplacer à la main). Cette adresse vise la **dernière** release du dépôt : une release d'autre chose que l'extension doit être créée avec `--latest=false`.

### Chrome

La mise à jour est manuelle : décompresser le zip de la release, toujours dans le même dossier (l'origine de l'extension en dépend), puis la recharger dans `chrome://extensions`. La première fois, « Charger l'extension non empaquetée » sur ce dossier.
