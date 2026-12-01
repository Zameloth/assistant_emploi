# Le Dépôt emploi n'est accessible que par le service Dépôt

L'assistant tourne sur aspire et travaille dans un clone git du Dépôt emploi (deploy key), pendant que Théo continue d'y pousser depuis son poste. Un seul processus, le **service Dépôt**, détient ce clone : il fait les pulls (périodiques et avant chaque écriture), les commits et les pushs, et la compilation LaTeX, sous un verrou unique. Il expose deux façades sur un même cœur : une **façade MCP étroite** pour les agents (lire le Profil, les Fiches projet et les Attentes, écrire les brouillons, compiler) et une **API HTTP interne** complète pour le worker et le web (événements de suivi, transitions, Labels, commit à l'état « prête », import). Un seul écrivain évite les courses entre plusieurs processus sur un même clone. Les deux façades laissent le code déterministe utiliser une API typée, et l'agent ne voit que les outils qui lui sont permis.

## Considered Options

- **Tout via MCP**, y compris pour le worker et le web : rejeté, parce que les outils de transition et de labellisation deviendraient visibles par l'agent, et que MCP est un protocole d'outils pour LLM, pas une API applicative.
- **Bibliothèque Python partagée**, appelée directement par chaque container : rejeté, parce qu'elle donne plusieurs écrivains sur le même clone, donc des courses entre pull et commit.
- **Dossier synchronisé** (Syncthing) ou montage réseau à la place du clone git : rejeté, parce qu'on perd l'historique et la détection des conflits que git donne gratuitement.

## Consequences

En cas de conflit au rebase, le service Dépôt s'arrête et prévient Théo au lieu de forcer. Le Dépôt l'emporte toujours sur le cache Postgres : à chaque pull qui modifie un `suivi.yaml`, le worker reconstruit le cache des Candidatures concernées.
