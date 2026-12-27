# Politesse envers les sites carrière

L'assistant lit lui-même les Offres de quelques grands groupes sans ATS à API publique, par l'endpoint JSON que leur site carrière appelle ([#25](https://github.com/Zameloth/assistant_emploi/issues/25), [#26](https://github.com/Zameloth/assistant_emploi/issues/26), [#53](https://github.com/Zameloth/assistant_emploi/issues/53)). Ces endpoints ne sont pas documentés et n'ont pas été ouverts pour nous. Les règles ci-dessous s'appliquent donc à chaque requête, et le code les impose (`assistant_emploi.collecte.sites_carriere.politesse.ClientPoli`). Un recruteur qui lit ce dépôt doit y trouver un client poli, pas un scraper.

## Les règles

1. **Ajout manuel seulement.** Une Entreprise cible à endpoint de site carrière n'entre dans `entreprises_cibles.yaml` que de la main de l'utilisateur, avec son type d'accès (`type: site_carriere`, `format`, `url`), après vérification du robots.txt et de l'absence d'anti-robot. L'assistant n'ajoute de lui-même que des ATS à API publique.
2. **Le robots.txt est respecté.** Il est lu avant le premier appel à un hôte, puis gardé un jour en cache. Un chemin qu'il interdit n'est **jamais** demandé, même s'il répondrait. Il est lu comme le RFC 9309 : le groupe qui nomme `assistant-emploi`, sinon celui de `*` ; le motif le plus long l'emporte, `Allow` à égalité ; `*` et `$`. Un robots.txt absent (4xx) permet tout. Un robots.txt injoignable (5xx, réseau) interdit tout jusqu'à la tentative suivante. Ses redirections sont suivies (5 au plus) ; celles des autres requêtes jamais.
3. **Le `Crawl-delay` est respecté.** Les requêtes vers un même hôte sont espacées de son `Crawl-delay`, et de 2 s au moins sans lui. Le client est partagé par tout le worker (polling et enrichissement par lien) : l'espacement vaut pour l'hôte, quel que soit le travail. L'app web a le sien, pour la seule URL que l'utilisateur colle à la main : deux requêtes de deux processus peuvent donc se suivre de moins de 2 s, au plus une fois par geste de l'utilisateur. Les blocages, eux, sont communs (en base).
4. **Un User-Agent honnête.** `assistant-emploi/1.0 (outil personnel de recherche d'emploi, faible frequence; +<lien vers cette page>)`. Jamais l'empreinte d'un navigateur.
5. **Arrêt au premier refus, sans nouvelle tentative.** Un 403, un 429 (y compris sur le robots.txt) ou une page de challenge (marques de Cloudflare, Incapsula ou PerimeterX, ou page de captcha servie en 200 à la place des données) **bloque l'hôte** : plus aucun appel, ni du polling ni de l'enrichissement par lien. Pas de reprise, pas de changement d'IP, pas d'imitation d'empreinte. Le blocage est gardé en base (`hote_bloque`), journalisé en erreur et compté par `/metrics`, d'où part l'alerte `HoteBloque` ([#141](https://github.com/Zameloth/assistant_emploi/issues/141)). Le polling note l'erreur sur l'Entreprise cible, qui n'est pas « cassée » pour autant.
6. **Le détail des nouvelles Offres seulement.** La liste est lue des plus récentes aux plus anciennes et s'arrête à la première page dont toutes les Offres sont déjà connues, ou au plafond de 5 pages. Le détail d'une Offre (Workday) n'est demandé que si l'Offre est nouvelle. Une liste lue en partie ne prouve l'absence d'aucune Offre : seule une liste lue jusqu'au bout compte les disparitions.
7. **Faible fréquence.** Le polling passe toutes les 2 h, de 8 h à 20 h. L'URL de `entreprises_cibles.yaml` porte un filtre (pays, recherche) qui garde la liste courte.
8. **Pas de données personnelles gardées ni publiées.** Le nom d'un recruteur n'est jamais repris d'un champ de l'endpoint. Les réponses enregistrées pour les tests sont nettoyées : entreprise, textes et identifiants inventés.

## Débloquer un hôte

D'abord comprendre pourquoi il a refusé (changement de l'endpoint, anti-robot ajouté, rythme trop rapide), puis, dans le conteneur du worker :

```sh
python -m assistant_emploi.collecte.sites_carriere                       # les hôtes bloqués et le motif, les Entreprises cibles cassées ou jamais lues
python -m assistant_emploi.collecte.sites_carriere debloquer <hôte>
python -m assistant_emploi.collecte.sites_carriere pause <hôte> '<motif>'
```

La **pause** accepte un blocage pour une durée indéterminée : l'hôte reste bloqué, sans aucun appel, mais ni lui ni l'Entreprise cible qu'il empêche de lire n'alertent plus. La liste des hôtes bloqués montre la pause et son motif. Le déblocage y met fin : un nouveau refus est de nouveau une panne.

Un hôte qui a mis en place un anti-robot ne se débloque pas : l'Entreprise cible repasse par son alerte email, ou par LinkedIn et l'APEC.

## Les endpoints lus

| Format | Endpoint | Liste | Détail | Clé ATS |
| --- | --- | --- | --- | --- |
| `workday_cxs` | `POST https://<tenant>.wdN.myworkdayjobs.com/wday/cxs/<tenant>/<site>/jobs` | Corps `{"appliedFacets", "limit": 20, "offset", "searchText"}`. Dans l'URL du fichier, `searchText` est la recherche et tout autre paramètre une facette (`?searchText=data&locationCountry=<id>` ; les identifiants se lisent dans les `facets` de la réponse). | `GET …/wday/cxs/<tenant>/<site><externalPath>`, Offre nouvelle seulement | `workday:<tenant>:<id>`, celle de l'URL publique |
| `capgemini` | `GET https://cg-jobstream-api.azurewebsites.net/api/job-search?country_code=fr-fr[&search=…]&page=N` | 15 Offres par page, texte complet compris. **Pas encore branché au polling** ([#117](https://github.com/Zameloth/assistant_emploi/issues/117)) : l'API trie par `updated_at`, que toutes les Offres changent chaque nuit, donc l'arrêt à la première page connue manquerait des Offres nouvelles. | Aucun | `capgemini:<pays>:<ref>` |
| `jibe`, `rss` | AXA (Jibe), CA CIB (flux RSS Talentsoft) | Pas encore lus : leurs réponses réelles restent à enregistrer ([#117](https://github.com/Zameloth/assistant_emploi/issues/117)). | | |

Le polling ignore un format sans lecteur branché (journal en INFO).

**Enrichissement par lien.** Une Offre dont un lien mène à `*.myworkdayjobs.com`, Entreprise cible ou non, reçoit son texte complet par l'endpoint CXS de détail, avec les mêmes règles. La page HTML de l'Offre n'est jamais demandée : les robots.txt des tenants l'interdisent souvent (`Disallow: /Careers/`).
