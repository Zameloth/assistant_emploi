# L'extension navigateur remplace Neko et `pilote`

Le navigateur supervisé était un Chromium dans Neko, streamé en WebRTC depuis aspire et piloté par `pilote` en CDP ([#64](https://github.com/Zameloth/assistant_emploi/issues/64)). Ce choix venait surtout du pilotage depuis le téléphone. Or l'utilisateur trie sur mobile et postule sur PC, où il a déjà un navigateur, avec sa session et son IP. Une **extension navigateur** y rend le même service : lire les Questions de formulaire, pré-remplir, et lire une Offre que le worker n'a pas pu lire (LinkedIn, Akamai, Cloudflare). Elle supprime deux containers, un port WebRTC, un volume de profil et l'accès CDP. L'utilisateur relit et soumet toujours lui-même.

**Navigateurs.** Firefox d'abord (celui de l'utilisateur), Chrome ensuite, avec un seul code sous WXT. Safari est hors périmètre.

**Accès.** L'extension n'agit que sur un geste de l'utilisateur, par `activeTab`. Elle ne déclare aucun `content_scripts` et ne lit rien en arrière-plan. Les seules permissions d'hôte sur des sites tiers sont optionnelles et réservées aux ATS de la liste blanche : `activeTab` ne couvre pas les iframes d'une autre origine, comme un formulaire Greenhouse intégré à un site carrière ([MDN](https://developer.mozilla.org/en-US/docs/Mozilla/Add-ons/WebExtensions/activeTab_permission)).

**Invisibilité.** Zéro `web_accessible_resources`, et aucune interface injectée dans les pages : l'interface vit dans le panneau latéral (`sidebar_action` sous Firefox, `sidePanel` sous Chrome), qui affiche la SPA. Seule marque laissée dans une page : les contours d'état du pré-remplissage, donc uniquement sur un ATS de la liste blanche.

**Écriture.** L'extension n'écrit que sur les ATS de la liste blanche : elle pré-remplit, sans jamais soumettre, changer d'étape ni cliquer. Partout ailleurs, elle est en lecture seule. LinkedIn, Indeed et HelloWork n'entrent jamais dans la liste blanche.

**L'ATS avant LinkedIn.** Quand une Offre LinkedIn renvoie vers un ATS, on lit l'ATS. LinkedIn ne se lit qu'en dernier recours, sur un geste, et seulement dans le DOM déjà affiché, sans aucune requête de l'extension vers LinkedIn.

**Transport.** L'extension devient la nouvelle implémentation du port du navigateur (`navigateur/port.py`). Les scripts DOM (`dom_commun.js`, `lecture_dom.js`, `remplissage_dom.js`) et les adaptateurs ATS restent, en source unique. Le plan de pré-remplissage est toujours calculé par l'app.

## Considered Options

- **Garder Neko et `pilote`** : rejeté. Son avantage, le pilotage depuis le téléphone, ne sert pas à postuler. Il coûte deux containers, un flux WebRTC, un profil persistant, un montage de `Candidatures/` (ADR 0001) et une surface d'attaque CDP. Il faudrait un Neko par utilisateur si l'assistant s'ouvrait à d'autres.
- **Une extension qui injecte son interface dans les pages** (boutons, encarts) : rejeté. Une interface injectée laisse des traces que la page peut chercher, et l'Accord d'utilisation de LinkedIn interdit d'en modifier l'apparence. Le panneau latéral rend le même service sans toucher à la page.
- **Automatiser la Candidature simplifiée de LinkedIn (Easy Apply)** : rejeté. L'Accord interdit les méthodes automatisées, et la sanction porte sur le compte de l'utilisateur, dont il a besoin pour sa recherche. Ces Offres passent par la vue Envoi, en copier-coller.

## Consequences

- **Un risque accepté sur LinkedIn.** Lire une page LinkedIn par une extension, même sur un geste, peut tomber sous le § 8.2 de l'Accord, qui vise nommément les extensions qui copient des données. Les règles ci-dessus réduisent la détection et le volume, elles ne rendent pas la lecture conforme. Voir la note [LinkedIn et l'extension navigateur](../recherches/linkedin-extension.md).
- **ADR 0003 amendé** : l'app accepte aussi l'origine exacte de l'extension.
- **ADR 0001 amendé** : le montage de `Candidatures/` prend fin au retrait de Neko ([#129](https://github.com/Zameloth/assistant_emploi/issues/129)). D'ici là, Neko et `pilote` restent en service.
- Sur téléphone, il n'y a plus de navigateur supervisé : on y postule par la vue Envoi.
- L'extension se distribue et se met à jour à part de l'app (signature AMO « non listée » pour Firefox).

## À vérifier ([#123](https://github.com/Zameloth/assistant_emploi/issues/123))

Cet ADR sera corrigé si l'un de ces points l'invalide.

- **Le geste dans le panneau.** Les gestes documentés qui accordent `activeTab` sont l'icône, le menu contextuel, le raccourci clavier et l'omnibox ; un clic dans le panneau n'y figure pas. S'il ne suffit pas, le panneau demandera l'icône ou le raccourci. Sous Firefox, l'accès se perd en plus à chaque nouveau document chargé : le geste serait à refaire à chaque étape qui recharge la page.
- **L'accès à l'app** : la SPA dans le panneau, l'arrivée de `Tailscale-User-Login`, et ce que l'extension doit déclarer pour appeler l'app.
- **Le CV par `DataTransfer`** : `DOM.setFileInputFiles` n'existe pas pour une extension.
