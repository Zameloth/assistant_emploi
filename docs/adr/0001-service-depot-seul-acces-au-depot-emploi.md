# Le Dépôt emploi n'est accessible que par le service Dépôt

L'assistant tourne sur aspire et travaille dans un clone git du Dépôt emploi (deploy key), pendant que l'utilisateur continue d'y pousser depuis son poste. Un seul processus, le **service Dépôt**, détient ce clone : il fait les pulls (périodiques et avant chaque écriture), les commits et les pushs, et la compilation LaTeX, sous un verrou unique. Il expose deux façades sur un même cœur : une **façade MCP étroite** pour les agents (lire le Profil, les Fiches projet et les Attentes, écrire les brouillons, compiler) et une **API HTTP interne** complète pour le worker et le web (événements de suivi, transitions, Labels, commit à l'état « prête », import). Un seul écrivain évite les courses entre plusieurs processus sur un même clone. Les deux façades laissent le code déterministe utiliser une API typée, et l'agent ne voit que les outils qui lui sont permis.

## Considered Options

- **Tout via MCP**, y compris pour le worker et le web : rejeté, parce que les outils de transition et de labellisation deviendraient visibles par l'agent, et que MCP est un protocole d'outils pour LLM, pas une API applicative.
- **Bibliothèque Python partagée**, appelée directement par chaque container : rejeté, parce qu'elle donne plusieurs écrivains sur le même clone, donc des courses entre pull et commit.
- **Dossier synchronisé** (Syncthing) ou montage réseau à la place du clone git : rejeté, parce qu'on perd l'historique et la détection des conflits que git donne gratuitement.

## Consequences

En cas de conflit au rebase, le service Dépôt s'arrête et prévient l'utilisateur au lieu de forcer. Le Dépôt l'emporte toujours sur le cache Postgres : à chaque pull qui modifie un `suivi.yaml`, le worker reconstruit le cache des Candidatures concernées.

## Exception : les PDF du Dossier, en lecture seule, pour le navigateur supervisé

Les containers `neko` et `pilote` (#64) lisent les PDF des Dossiers de candidature, sans passer par le service Dépôt. `pilote` joint un PDF à un formulaire par `DOM.setFileInputFiles` (#95) : le CDP donne un chemin que Chromium, dans neko, ouvre lui-même, donc le fichier doit exister au **même chemin** dans les deux containers, ce qu'aucune des deux façades ne permet.

Limites : seul le sous-dossier `Candidatures/` du volume du clone est monté (`volume.subpath`), sur `/home/neko/Candidatures` (le home de l'utilisateur de neko, où s'ouvre le sélecteur de fichiers de Chromium ; `navigateur/chemins.py` traduit un chemin du Dépôt), **en lecture seule**. Le Profil, les Fiches projet, les Attentes et `.git` ne sont pas montés ; aucun container ne peut écrire ni commiter par ce chemin. Ce sous-dossier contient pourtant plus que les PDF (`suivi.yaml`, annonces, Réponses) : le sélecteur de fichiers de Chromium, que l'utilisateur pilote, peut les voir. C'est accepté pour un navigateur que l'utilisateur supervise, et la policy bloque `file://*` pour les pages. Le service Dépôt garantit que `Candidatures/` existe (git ne garde pas un dossier vide, et neko ne démarre pas sans lui), mais le montage est figé au démarrage de neko : si le dossier est supprimé puis recréé, neko voit un dossier vide jusqu'à son redémarrage. Le service Dépôt reste le seul écrivain du clone, et le seul lecteur de tout le reste.


## Amendement du 2026-12-28 : l'exception prend fin au retrait de Neko

L'extension navigateur remplace Neko et `pilote` ([ADR 0006](0006-extension-navigateur-remplace-neko.md)). L'exception ci-dessus ne vaut plus que jusqu'à leur retrait ([#129](https://github.com/Zameloth/assistant_emploi/issues/129)) : le montage de `Candidatures/` disparaît alors avec eux. L'app sert le PDF du Dossier à l'extension par son API, en le lisant par le service Dépôt, et l'extension le pose dans le formulaire. Aucun autre container ne lit plus le clone, et la règle de cet ADR redevient sans exception.
