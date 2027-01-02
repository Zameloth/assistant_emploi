// Ce que la lecture (« Lire cette page », #65) et le remplissage (#95) partagent : le texte et le
// libellé d'un champ, sa visibilité. Lecture seule. Le `pilote` (navigateur/cdp.py) et l'extension
// (extension/scripts/scripts-dom.ts) placent ce fichier en tête de chaque script, dans la même
// fonction.
  const IGNORES = new Set([
    "SCRIPT", "STYLE", "TEMPLATE", "NOSCRIPT", "SELECT", "OPTION", "TEXTAREA", "INPUT", "BUTTON",
  ]);
  const BLOCS = /^(P|DIV|LI|UL|OL|BR|H[1-6]|LABEL|LEGEND|FIELDSET|SECTION|TD|TH|TR)$/;
  const CHAMPS = "input, textarea, select, [contenteditable], [role='textbox']";

  const net = (t) => (t || "").replace(/\s+/g, " ").trim();
  // Le texte d'un nœud, sans ce qui est caché aux technologies d'assistance (`aria-hidden`), ni
  // le contenu des champs eux-mêmes.
  const texte = (noeud) => {
    if (!noeud) return "";
    if (noeud.nodeType === Node.TEXT_NODE) return noeud.data;
    if (noeud.nodeType !== Node.ELEMENT_NODE) return "";
    if (noeud.getAttribute("aria-hidden") === "true" || IGNORES.has(noeud.tagName)) return " ";
    let resultat = "";
    for (const enfant of noeud.childNodes) resultat += texte(enfant);
    return BLOCS.test(noeud.tagName) ? ` ${resultat} ` : resultat;
  };

  const parId = (el, id) => {
    const racine = el.getRootNode();
    return racine.getElementById ? racine.getElementById(id) : null;
  };

  const estUnChamp = (el) => el.matches && el.matches(CHAMPS);

  // Le libellé du champ, et s'il est explicite (`aria-labelledby`, `<label>`, `aria-label`)
  // ou seulement deviné d'après le texte voisin : un libellé deviné peut être un titre de
  // section ou la description de l'Offre, le worker le fait trier.
  const libelle = (el) => {
    const ids = el.getAttribute("aria-labelledby");
    if (ids) {
      const t = net(ids.split(/\s+/).map((id) => texte(parId(el, id))).join(" "));
      if (t) return { texte: t, explicite: true };
    }
    if (el.labels && el.labels.length) {
      const t = net([...el.labels].map(texte).join(" "));
      if (t) return { texte: t, explicite: true };
    }
    const aria = net(el.getAttribute("aria-label"));
    if (aria) return { texte: aria, explicite: true };
    return libelleDevine(el);
  };

  const libelleDevine = (el) => {
    // Beaucoup de formulaires (Lever…) posent le libellé avant le champ, dans un conteneur
    // commun, sans <label> : le nœud non vide qui le précède au plus près (texte compris), en
    // remontant de 4 niveaux au plus ; un autre champ rencontré d'abord arrête la recherche.
    let enfant = el;
    for (let niveau = 0; niveau < 4 && enfant.parentElement; niveau += 1) {
      for (let frere = enfant.previousSibling; frere; frere = frere.previousSibling) {
        if (frere.nodeType === Node.ELEMENT_NODE && (estUnChamp(frere) || frere.querySelector(CHAMPS))) {
          return { texte: net(el.getAttribute("title")), explicite: false };
        }
        const t = net(texte(frere));
        if (t) return { texte: t, explicite: false };
      }
      enfant = enfant.parentElement;
    }
    return { texte: net(el.getAttribute("title")), explicite: false };
  };

  const visible = (el) => {
    if (el.checkVisibility && !el.checkVisibility({ checkOpacity: true, checkVisibilityCSS: true })) {
      return false;
    }
    const rect = el.getBoundingClientRect();
    return rect.width > 0 && rect.height > 0;
  };

  // Les iframes d'un document et de ses shadow roots : l'extension les compare aux cadres qu'elle a
  // pu lire, le navigateur omettant sans erreur ceux d'une autre origine (ADR 0006).
  const iframes = (racine) =>
    [...racine.querySelectorAll("*")].flatMap((el) => [
      ...(el.tagName === "IFRAME" && !el.hasAttribute("srcdoc")
        ? [{ url: el.src, visible: visible(el) }]
        : []),
      ...(el.shadowRoot ? iframes(el.shadowRoot) : []),
    ]);
