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
  // ses parties non affichées (Lever range ses messages d'erreur dans le <label>), ni le contenu des
  // champs eux-mêmes. Le nœud lui-même peut être caché : `aria-labelledby` le permet.
  const nonAffiche = (noeud) =>
    noeud.nodeType === Node.ELEMENT_NODE && getComputedStyle(noeud).display === "none";
  const texte = (noeud) => {
    if (!noeud) return "";
    if (noeud.nodeType === Node.TEXT_NODE) return noeud.data;
    if (noeud.nodeType !== Node.ELEMENT_NODE) return "";
    if (noeud.getAttribute("aria-hidden") === "true" || IGNORES.has(noeud.tagName)) return " ";
    let resultat = "";
    for (const enfant of noeud.childNodes) resultat += nonAffiche(enfant) ? " " : texte(enfant);
    return BLOCS.test(noeud.tagName) ? ` ${resultat} ` : resultat;
  };

  const parId = (el, id) => {
    const racine = el.getRootNode();
    return racine.getElementById ? racine.getElementById(id) : null;
  };

  const estUnChamp = (el) => el.matches && el.matches(CHAMPS);

  // Ashby : le <label> de la question qui contient l'élément. Il vise l'`id` du champ, que les
  // listes, les dates et les « Yes / No » n'ont pas.
  const titreAshby = (el) => {
    const entree = el.closest("[data-field-path]");
    return entree && entree.querySelector(`label[for="${CSS.escape(entree.dataset.fieldPath)}"]`);
  };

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
    const titre = net(texte(titreAshby(el)));
    if (titre) return { texte: titre, explicite: true };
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

  // Les boutons et les cases à cocher d'une même question.
  const COCHES = "input[type='radio'], input[type='checkbox'], [role='radio']";
  const GROUPES = "fieldset, [role='radiogroup'], [role='group']";

  // Un groupe qui n'a pas d'autre champ que ces boutons ; un fieldset de plusieurs questions est une
  // section.
  const groupeDe = (coches) => {
    const groupe = coches[0].closest(GROUPES);
    const seuls = groupe && [...groupe.querySelectorAll(CHAMPS)].every((c) => coches.includes(c));
    return seuls ? groupe : null;
  };

  // Les boutons ou les cases d'une même question : le même `name`, sinon le même groupe. Ashby nomme
  // une case d'après son option, qui peut se répéter d'une question à l'autre.
  const membres = (el) => {
    const genre = el.type || "radio";
    const memeGenre = (racine) => [...racine.querySelectorAll(COCHES)].filter((c) => (c.type || "radio") === genre);
    const entree = el.closest("[data-field-path]");
    const parNom = el.name
      ? memeGenre(el.getRootNode()).filter((c) => c.name === el.name && c.form === el.form && c.closest("[data-field-path]") === entree)
      : [];
    if (parNom.length > 1) return parNom;
    const groupe = el.closest(GROUPES);
    const duGroupe = groupe ? memeGenre(groupe) : [];
    return groupeDe([el, ...duGroupe]) ? duGroupe : [el];
  };

  const question = (coches) => {
    const groupe = groupeDe(coches);
    if (groupe) {
      const legende = groupe.querySelector("legend");
      const nomme = libelle(groupe);
      if (nomme.explicite) return { lu: nomme, groupe };
      if (net(texte(legende))) return { lu: { texte: net(texte(legende)), explicite: true }, groupe };
    }
    // Sinon, le texte qui précède la branche du premier bouton, sous leur ancêtre commun.
    let branche = coches[0];
    while (branche.parentElement && !coches.every((c) => branche.parentElement.contains(c))) {
      branche = branche.parentElement;
    }
    return { lu: libelleDevine(branche), groupe: null };
  };

  const visible = (el) => {
    if (el.checkVisibility && !el.checkVisibility({ checkOpacity: true, checkVisibilityCSS: true })) {
      return false;
    }
    const rect = el.getBoundingClientRect();
    return rect.width > 0 && rect.height > 0;
  };

  // Une case ou un bouton masqué derrière son libellé stylé se voit par ce libellé.
  const cocheVisible = (el) => visible(el) || [...(el.labels || [])].some(visible);

  // Les iframes d'un document et de ses shadow roots : l'extension les compare aux cadres qu'elle a
  // pu lire, le navigateur omettant sans erreur ceux d'une autre origine (ADR 0006).
  const iframes = (racine) =>
    [...racine.querySelectorAll("*")].flatMap((el) => [
      ...(el.tagName === "IFRAME" && !el.hasAttribute("srcdoc")
        ? [{ url: el.src, visible: visible(el) }]
        : []),
      ...(el.shadowRoot ? iframes(el.shadowRoot) : []),
    ]);
