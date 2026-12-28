// « Enregistrer cette page » (#95) : le DOM d'un cadre tel qu'il est (valeurs saisies non
// comprises), sans rien y toucher.
//
// Le corps d'une fonction, précédé de dom_commun.js, comme lecture_dom.js.
  return {
    url: location.href,
    html:
      (document.doctype ? new XMLSerializer().serializeToString(document.doctype) + "\n" : "") +
      document.documentElement.outerHTML,
    iframes: iframes(document),
  };
