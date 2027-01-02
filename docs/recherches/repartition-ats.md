# Répartition des ATS derrière les Offres

- **Date** : 2026-12-07
- **Question** ([#19](https://github.com/Zameloth/assistant_emploi/issues/19)) : quels formulaires de candidature trouve-t-on réellement derrière les Offres ciblées ? La réponse fixe les ATS que le navigateur supervisé doit savoir pré-remplir, et dans quel ordre.
- **Corpus** : 66 emails d'alerte reçus du 1er au 7 décembre 2026 (LinkedIn, Indeed, HelloWork, France Travail, WTTJ, grands groupes), et `entreprises_cibles.yaml` (37 entreprises).

Légende : **[V]** vérifié sur la page ou la redirection, **[D]** déduit (empreinte HTML d'un site carrière, comportement connu d'une plateforme).

---

## Résumé

1. **Les formulaires des job boards dominent le flux des alertes.** Sur les 90 Offres pertinentes dont on connaît le formulaire (sans France Travail), 43 se postulent sans quitter le job board : 24 sur HelloWork, 12 sur Indeed (« Postuler sur Indeed »), 7 sur LinkedIn (« Candidature simplifiée ») [V].
2. **France Travail ne mène jamais à un formulaire.** Ses 24 Offres pertinentes sont toutes relayées depuis un partenaire : HelloWork 8, APEC 7, Free-Work 4, Jobijoba 2, Directemploi 2, Cadremploi 1, PMEJob 1, Beetween 1 [V]. Pour le pré-remplissage, France Travail n'est pas une cible : c'est un renvoi vers une autre Source.
3. **Côté ATS d'entreprise, Workday arrive en tête** : 4 Offres directes, et 3 de plus derrière un portail Phenom (Thales, GE HealthCare, Blue Yonder), soit 7 sur les 31 Offres envoyées vers un site d'entreprise. Viennent ensuite **Ashby** (4), **SuccessFactors** (3), **Talentsoft** (3) et **Taleo** (2). La longue traîne (Teamtailor, SmartRecruiters, Recruitee, Beetween, TalentZ, multidiffuseurs) compte 1 ou 2 Offres par ATS, et 7 sites sont maison [V/D].
4. **Les entreprises cibles suivent une autre logique** : Ashby 15, Greenhouse 7, Lever 6, Workday 3 (site carrière), Teamtailor 2, Workable 1, SmartRecruiters 1, plus Jibe (AXA) et Talentsoft (CA CIB) [V, `entreprises_cibles.yaml`]. Greenhouse et Lever n'apparaissent dans **aucune** Offre d'alerte : ils n'arrivent que par le polling.
5. **HelloWork masque l'ATS du recruteur** pour un tiers de ses Offres (13 sur 37 dont on connaît le formulaire) : il faut créer un compte HelloWork avant que la redirection apparaisse [V]. On ne connaît donc pas l'ATS final de ces Offres.

**Ordre de priorité proposé pour le pré-remplissage** (§ 4) :
1. **Ashby, Greenhouse, Lever** : ils couvrent 28 des 37 entreprises cibles, les Offres les mieux notées. Leurs formulaires tiennent sur une page et sont stables. Greenhouse et Lever ont déjà leurs Questions pré-chargées ([#62](https://github.com/Zameloth/assistant_emploi/issues/62)).
2. **Workday**, y compris derrière Phenom : c'est l'ATS d'entreprise le plus fréquent dans les alertes, et celui de 3 grands groupes cibles. Son parcours est long (compte par tenant, plusieurs étapes), donc c'est là que le pré-remplissage fait gagner le plus de temps.
3. **Formulaire HelloWork** : 24 Offres, un formulaire court et homogène.
4. **SuccessFactors, Talentsoft, Taleo** : les grands groupes français.
5. **Le reste** : un remplissage générique (correspondance des libellés de champs par le LLM, sans adaptateur dédié), relu par l'utilisateur.

**À trancher hors de cette note** : la Candidature simplifiée de LinkedIn et « Postuler sur Indeed » représentent 19 Offres, mais leurs CGU interdisent l'automatisation. Pour celles-ci, la vue Envoi (champs à copier) semble plus prudente qu'un pré-remplissage piloté par CDP.

---

## 1. Méthode

1. **Extraction** des Offres de chaque email : identifiant stable quand il existe (LinkedIn `jobs/view/<id>`, Indeed `jk`, France Travail `detail/<id>`), sinon le titre (HelloWork). On obtient 389 Offres distinctes par Source.
2. **Filtre de pertinence** (approximation de `attentes.yaml`) : un titre IA, ML, LLM ou Data Scientist ; ni stage, ni alternance, ni Lead, Staff, Senior, Manager ou Expert ; dédoublonnage par titre. Il reste **117 Offres** : 37 HelloWork, 30 LinkedIn, 26 Indeed, 24 France Travail.
3. **Résolution du bouton « Postuler »** :
   - France Travail et HelloWork par requêtes HTTP : bloc « Postuler » de France Travail (`detail.detailstandalone.postuler.contact:chargercontact`), indicateur `directApply` de la page HelloWork ;
   - LinkedIn et Indeed dans le navigateur du candidat, une page à la fois, au rythme humain. On lit la cible du bouton (`safety/go?url=` chez LinkedIn) ou l'on suit `applystart` chez Indeed jusqu'à la page de l'entreprise. **Aucun formulaire n'a été rempli ni soumis.**
4. **Empreinte des sites carrière en domaine propre** : recherche des signatures d'ATS dans le HTML de la page d'accueil (`teamtailor`, `successfactors`/`jobs2web`, `phenom`, `recruitee`, `talentsoft`, `taleo`, etc.).

Limites : une semaine d'alertes seulement, un filtre par titre plus grossier que le Pré-tri, et des Offres en partie redondantes d'une Source à l'autre (plusieurs entreprises reviennent d'une Source à l'autre).

## 2. Résultats par Source

### LinkedIn (30 Offres, 28 ouvertes)

| Formulaire | Offres |
|---|---|
| Candidature simplifiée (LinkedIn) | 7 |
| Workday | 4 |
| Ashby | 2 |
| Phenom (portail devant Workday) | 2 |
| Site maison (McKinsey ×2, Qube RT, Caudalie) | 4 |
| Multidiffuseur (Talentplug, Xtramile) : ATS final inconnu | 2 |
| Teamtailor, SuccessFactors, SmartRecruiters, Recruitee, Talentsoft, Beetween, TalentZ | 1 chacun |
| Fermée (« candidatures non acceptées ») | 2 |

### Indeed (26 Offres)

| Formulaire | Offres |
|---|---|
| Postuler sur Indeed | 12 |
| Ashby | 2 |
| Taleo | 2 |
| Talentsoft | 2 |
| SuccessFactors (dont Eightfold en façade) | 2 |
| Phenom | 1 |
| Site maison (Capgemini, Dassault Systèmes, BPCE) | 3 |
| PMEJob (jobposting.pro) | 1 |
| Pas de bouton (Offre probablement expirée) | 1 |

### HelloWork (40 Offres, dont 8 venues de France Travail ; doublons retirés)

| Formulaire | Offres |
|---|---|
| Formulaire HelloWork (`directApply: true`) | 24 |
| Site du recruteur, derrière la création d’un compte HelloWork (`directApply: false`) | 13 |
| Indéterminé | 3 |

### France Travail (24 Offres)

Toutes passent par un partenaire. Le formulaire France Travail (« postuler en ligne ») est proposé en plus, mais l'Offre d'origine vit chez le partenaire : HelloWork 8, APEC 7, Free-Work 4, Jobijoba 2, Directemploi 2, Cadremploi 1, PMEJob 1, Beetween 1.

### Grands groupes (emails dédiés)

- Orange (`orange.jobs`, référence `IOS-…`), Crédit Agricole (`groupecreditagricole.jobs`, Talentsoft), L'Oréal (`careers.loreal.com`). Ces Offres ne passent pas par le filtre de pertinence ; on les cite pour mémoire.

## 3. Domaines carrière en domaine propre et ATS reconnu

Cette table sert directement au module `navigateur` : elle associe à une URL de destination l'adaptateur à utiliser.

| Domaine | ATS | |
|---|---|---|
| `*.myworkdayjobs.com` | Workday | V |
| `careers.thalesgroup.com`, `careers.gehealthcare.com`, `careers.blueyonder.com` | Phenom (formulaire Workday derrière pour Thales) | D |
| `jobs.ashbyhq.com` | Ashby | V |
| `jobs.<entreprise>.fr` (domaine propre) | Teamtailor | D |
| `jobsearch.alstom.com`, `jobs.eramet.com` | SuccessFactors (RMK / jobs2web) | D |
| `jobs.faurecia.com` | Eightfold devant SuccessFactors | D |
| `*.talent-soft.com`, et deux sites `emploi.<organisme>.fr` en `/offre-de-emploi/emploi-…` | Talentsoft | V/D |
| `careers.societegenerale.com` | Taleo | D |
| `careers.nsigroup.eu` | Recruitee | D |
| `jobs.smartrecruiters.com` | SmartRecruiters | V |
| `app.beetween.com` | Beetween | V |
| `*.tzportal.io` | TalentZ | D |
| site carrière d'un cabinet de conseil (domaine principal) | Workday (liens `myworkdayjobs` dans la page) | D |
| `api.mytalentplug.com`, `api-v2-multidiff.xtramile.io` | multidiffuseurs : redirection vers un ATS inconnu | V |

## 4. Recommandation : ordre du pré-remplissage

Le poids d'un ATS ne se lit pas seulement en nombre d'Offres. Il faut aussi tenir compte des Offres qui atteignent réellement l'Envoi. Les entreprises cibles sont choisies à la main et obtiennent les meilleures Adéquations, alors que la majorité des Offres d'alerte seront écartées au Pré-tri.

| Rang | Cible | Pourquoi |
|---|---|---|
| 1 | Ashby, Greenhouse, Lever | 28/37 entreprises cibles + 4 Offres d'alerte ; formulaires d'une page, stables, sans compte ; Questions déjà pré-chargées pour Greenhouse et Lever |
| 2 | Workday (et Phenom) | ATS d'entreprise le plus fréquent dans les alertes (7/31) et chez 3 grands groupes cibles ; parcours long avec compte par tenant, gros gain de temps |
| 3 | Formulaire HelloWork | 24 Offres ; formulaire court et homogène |
| 4 | SuccessFactors, Talentsoft, Taleo | 8 Offres, surtout des grands groupes français |
| 5 | Remplissage générique | longue traîne (≤ 2 Offres par ATS) et sites maison |
| — | Candidature simplifiée LinkedIn, Postuler sur Indeed | 19 Offres, mais automatisation interdite par les CGU : vue Envoi (copier-coller) plutôt que CDP |

### Ce que déclenche le dépôt du CV ([#96](https://github.com/Zameloth/assistant_emploi/issues/96))

Lu le 2027-01-02 dans le code des pages, et essayé sur quatre vrais formulaires, réseau coupé, sans rien envoyer.

- **Lever** : `/js/parseResume.js` envoie le CV à `/parseResume`, puis réécrit ou vide le nom, l'email, le téléphone, l'employeur, le lieu et les liens, sauf dans un champ non vide dont il a vu un `change`. Le CV passe donc en premier. Le lieu se choisit dans une liste : un texte libre est effacé quand le champ perd le focus.
- **Ashby** : le champ du CV (`_systemfield_resume`) ne fait que l'envoyer. Seul « Autofill from resume », un autre champ de fichier sans `id`, analyse le CV et réécrit le formulaire. Ashby enregistre chaque réponse sur son serveur dès la saisie (500 ms après), avant toute soumission, comme pour une frappe.

## 5. Pistes ouvertes

- **Refaire la mesure** après un mois d'alertes, sur les Offres qui passent réellement le Pré-tri (table des Offres), plutôt qu'avec un filtre sur les titres.
- **HelloWork, redirection masquée** : avec un compte HelloWork dans le navigateur supervisé, l’ATS final des 13 Offres « site du recruteur » deviendrait visible.
- **Phenom** : vérifier, au premier Envoi, quel formulaire il sert pour Blue Yonder et GE HealthCare.
