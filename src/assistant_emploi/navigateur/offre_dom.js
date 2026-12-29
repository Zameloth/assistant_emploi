// « Lire cette Offre » (#128) : ce qui, dans la page affichée, porte le texte de l'Offre. L'app le
// lit avec les règles du worker (`collecte/page.py`) ; rien d'autre de la page ne lui parvient.
//
// Le corps d'une fonction, précédé de dom_commun.js, comme lecture_dom.js. Lecture seule : aucune
// requête, aucun clic, rien de déplié.

  // Le bloc de description, pour une page sans JSON-LD. LinkedIn : la page publique
  // (`CLASSE_DESCRIPTION` de `collecte/linkedin_texte.py`), puis la page d'un compte connecté.
  // Indeed : la page `viewjob` relevée le 2026-12-29, puis l'ancienne mise en page.
  const DESCRIPTIONS = [
    ".show-more-less-html__markup",
    "#job-details",
    ".simple-job-description-html",
    "#jobDescriptionText",
  ];

  const description = DESCRIPTIONS.flatMap((s) => [...document.querySelectorAll(s)]).find((el) =>
    net(el.textContent),
  );
  return {
    url: location.href,
    json_ld: [...document.querySelectorAll('script[type*="ld+json" i]')]
      .map((bloc) => bloc.textContent)
      .filter((bloc) => bloc.includes("JobPosting")),
    description: description ? description.outerHTML : null,
  };
