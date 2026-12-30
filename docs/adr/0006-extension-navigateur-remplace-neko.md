# L'extension navigateur remplace Neko et `pilote`

Le navigateur supervisé était un Chromium dans Neko, streamé en WebRTC depuis aspire et piloté par `pilote` en CDP ([#64](https://github.com/Zameloth/assistant_emploi/issues/64)). Ce choix venait surtout du pilotage depuis le téléphone. Or l'utilisateur trie sur mobile et postule sur PC, où il a déjà un navigateur, avec sa session et son IP. Une **extension navigateur** y rend le même service : lire les Questions de formulaire, pré-remplir, et lire une Offre que le worker n'a pas pu lire (LinkedIn, Akamai, Cloudflare). Elle supprime deux containers, un port WebRTC, un volume de profil et l'accès CDP. L'utilisateur relit et soumet toujours lui-même.

**Navigateurs.** Firefox d'abord (celui de l'utilisateur), Chrome ensuite, avec un seul code sous WXT. Safari est hors périmètre.

**Accès.** L'extension n'agit que sur un geste de l'utilisateur, par `activeTab` : l'icône, ou « Lire cette Offre » au clic droit dans la page, qui ouvre le panneau et lance la lecture. Elle ne déclare aucun `content_scripts` et ne lit rien en arrière-plan. Seule l'adresse de l'onglet affiché sort sans geste : tant que le panneau est ouvert, il la donne à l'app, qui dit si c'est la page d'une Offre à lire ([#128](https://github.com/Zameloth/assistant_emploi/issues/128)) et ne la garde pas, sauf si l'utilisateur rattache cette page à une Offre. Les permissions d'hôte sont toutes optionnelles : l'app elle-même, et, pour les sites tiers, les seuls ATS de la liste blanche : `activeTab` ne couvre pas les iframes d'une autre origine, comme un formulaire Greenhouse intégré à un site carrière ([MDN](https://developer.mozilla.org/en-US/docs/Mozilla/Add-ons/WebExtensions/activeTab_permission)).

**Invisibilité.** Zéro `web_accessible_resources`, et aucune interface injectée dans les pages : l'interface vit dans le panneau latéral (`sidebar_action` sous Firefox, `sidePanel` sous Chrome), qui affiche la SPA. Seule marque laissée dans une page : les contours d'état du pré-remplissage, donc uniquement sur un ATS de la liste blanche.

**Écriture.** L'extension n'écrit que sur les ATS de la liste blanche : elle pré-remplit, sans jamais soumettre, changer d'étape ni cliquer. Partout ailleurs, elle est en lecture seule. LinkedIn, Indeed et HelloWork n'entrent jamais dans la liste blanche.

**L'ATS avant LinkedIn.** Quand une Offre LinkedIn renvoie vers un ATS, on lit l'ATS. LinkedIn ne se lit qu'en dernier recours, sur un geste, et seulement dans le DOM déjà affiché, sans aucune requête de l'extension vers LinkedIn.

**La page de l'entreprise, sans lire la Source.** Relever l'adresse de « Postuler » dans une page LinkedIn est écarté : l'Accord interdit d'extraire des données par une extension ([LinkedIn et l'extension navigateur](../recherches/linkedin-extension.md), § 2). L'utilisateur clique lui-même ; sur la page d'arrivée, si l'app ne la connaît pas, le panneau propose de la rattacher à la dernière Offre ouverte dans l'app, et la lit après confirmation ([#152](https://github.com/Zameloth/assistant_emploi/issues/152)). Aucune permission de plus. Rien n'est rattaché depuis LinkedIn, Indeed, HelloWork ni WTTJ : le panneau n'y propose rien et l'API refuse leurs pages.

**Transport.** L'extension devient la nouvelle implémentation du port du navigateur (`navigateur/port.py`). Les scripts DOM (`dom_commun.js`, `lecture_dom.js`, `remplissage_dom.js`) et les adaptateurs ATS restent, en source unique. Le plan de pré-remplissage est toujours calculé par l'app.

## Considered Options

- **Garder Neko et `pilote`** : rejeté. Son avantage, le pilotage depuis le téléphone, ne sert pas à postuler. Il coûte deux containers, un flux WebRTC, un profil persistant, un montage de `Candidatures/` (ADR 0001) et une surface d'attaque CDP. Il faudrait un Neko par utilisateur si l'assistant s'ouvrait à d'autres.
- **Une extension qui injecte son interface dans les pages** (boutons, encarts) : rejeté. Une interface injectée laisse des traces que la page peut chercher, et l'Accord d'utilisation de LinkedIn interdit d'en modifier l'apparence. Le panneau latéral rend le même service sans toucher à la page.
- **Automatiser la Candidature simplifiée de LinkedIn (Easy Apply)** : rejeté. L'Accord interdit les méthodes automatisées, et la sanction porte sur le compte de l'utilisateur, dont il a besoin pour sa recherche. Ces Offres passent par la vue Envoi, en copier-coller.

## Consequences

- **Un risque accepté sur LinkedIn.** Lire une page LinkedIn par une extension, même sur un geste, peut tomber sous le § 8.2 de l'Accord, qui vise nommément les extensions qui copient des données. Les règles ci-dessus réduisent la détection et le volume, elles ne rendent pas la lecture conforme. Voir la note [LinkedIn et l'extension navigateur](../recherches/linkedin-extension.md).
- **Le même risque accepté sur HelloWork, Indeed et WTTJ** (décision de l'utilisateur, 2026-12-29, [#149](https://github.com/Zameloth/assistant_emploi/issues/149)). « Lire cette Offre » y reste active, sur un geste et une page à la fois ; la file « À lire » du Tri y mène, sans rien ouvrir ni lire d'elle-même. La sanction possible est la suspension du compte. Ce que disent les conditions :
  - HelloWork (27 mars 2025, art. 9.2) interdit les systèmes automatisés ou logiciels qui extraient des données ;
  - Indeed (1er avril 2026, D.21) interdit l'accès et l'extraction automatisés sans accord écrit ;
  - WTTJ : voir la note [WTTJ, alertes et collecte](../recherches/wttj-alertes-et-collecte.md), § 3.1.
  - Les deux premières ne citent pas les extensions côté candidat ; WTTJ les cite.
- **ADR 0003 amendé** : l'app accepte aussi l'origine exacte de l'extension.
- **ADR 0001 amendé** : le montage de `Candidatures/` prend fin au retrait de Neko ([#129](https://github.com/Zameloth/assistant_emploi/issues/129)). D'ici là, Neko et `pilote` restent en service.
- Sur téléphone, il n'y a plus de navigateur supervisé : on y postule par la vue Envoi.
- L'extension se distribue et se met à jour à part de l'app (signature AMO « non listée » pour Firefox).

## Vérifié ([#123](https://github.com/Zameloth/assistant_emploi/issues/123))

Essais du 2026-12-28 avec un prototype jetable (manifest V3) : sous Firefox 162 et Chrome 159, sur l'app servie par Tailscale et sur de vrais formulaires, sans soumettre, et sur des pages synthétiques. Aucun point n'invalide la décision.

- **Le geste.** Un clic dans le panneau n'accorde pas `activeTab` : il faut d'abord l'icône ou le raccourci clavier (essayé sous Firefox seulement), puis les boutons du panneau marchent. Sous Firefox, l'accès se perd à chaque document chargé ; sous Chrome, il tient tant qu'on reste sur la même origine. La permission d'hôte d'un ATS dispense de l'icône sur ses propres pages, pas sur un site carrière qui intègre son formulaire (voir les iframes).
- **L'app dans le panneau.** La SPA s'affiche dans l'iframe, l'identité Tailscale arrive et les gestes passent sans changement côté app. Les appels directs de l'extension demandent la permission d'hôte sur l'app (voir l'ADR 0003).
- **Les iframes d'une autre origine.** Avec `activeTab` seul, elles sont omises sans erreur : l'extension doit comparer les iframes de la page aux cadres lus pour signaler un manque. Avec la permission sur `*.greenhouse.io`, un formulaire intégré à un site carrière est lu et rempli, et reçoit le CV. Sous Chrome, il faut **en plus** l'icône : sans accès à la page principale, `executeScript` avec `allFrames` échoue en bloc, là où Firefox rend les cadres accessibles. Viser l'iframe par `frameIds` marche sans l'icône, mais demande la permission `webNavigation` pour la trouver : on garde l'icône.
- **Le CV par `DataTransfer`.** Greenhouse (direct et intégré) et Workday le retiennent. Tous deux retirent ensuite l'`input[type=file]` : la réussite se lit au nom du fichier affiché, pas à `input.files`.

Reste à voir en construisant l'extension : la tenue du CV après un changement d'étape Workday.
