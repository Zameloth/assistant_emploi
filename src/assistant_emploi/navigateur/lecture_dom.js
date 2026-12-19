// « Lire cette page » (#65) : les champs à saisir d'un document, évalué par le `pilote` dans un
// monde isolé de chaque cadre de l'onglet actif (Page.createIsolatedWorld).
//
// Lecture seule : ce script ne fait que lire le DOM et les styles calculés. Il n'appelle jamais
// focus(), click(), scrollIntoView(), ni ne modifie un attribut, une valeur ou l'URL ; il ne
// déclenche aucun événement et n'émet aucune requête.
(() => {
  const MAX_CHAMPS = 200;
  const MAX_TEXTE = 500;
  const IGNORES = new Set([
    "SCRIPT", "STYLE", "TEMPLATE", "NOSCRIPT", "SELECT", "OPTION", "TEXTAREA", "INPUT", "BUTTON",
  ]);
  const BLOCS = /^(P|DIV|LI|UL|OL|BR|H[1-6]|LABEL|LEGEND|FIELDSET|SECTION|TD|TH|TR)$/;
  const CHAMPS = "input, textarea, select, [contenteditable], [role='textbox']";

  const net = (t) => (t || "").replace(/\s+/g, " ").trim();
  const court = (t) => {
    const n = net(t);
    return n ? n.slice(0, MAX_TEXTE) : null;
  };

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

  // Le texte d'aide : `aria-describedby`, sinon le reste du texte du plus grand conteneur qui
  // ne contient que ce champ (3 niveaux au plus), libellé retiré.
  const aide = (el, nom) => {
    const ids = el.getAttribute("aria-describedby");
    if (ids) {
      const t = net(ids.split(/\s+/).map((id) => texte(parId(el, id))).join(" "));
      if (t) return t;
    }
    let conteneur = null;
    let courant = el.parentElement;
    for (let niveau = 0; niveau < 3 && courant; niveau += 1) {
      if (courant.querySelectorAll(CHAMPS).length !== 1) break;
      conteneur = courant;
      courant = courant.parentElement;
    }
    if (!conteneur) return null;
    const tout = net(texte(conteneur));
    return nom && tout.includes(nom) ? net(tout.replace(nom, "")) : tout;
  };

  const visible = (el) => {
    if (el.checkVisibility && !el.checkVisibility({ checkOpacity: true, checkVisibilityCSS: true })) {
      return false;
    }
    const rect = el.getBoundingClientRect();
    return rect.width > 0 && rect.height > 0;
  };

  const balise = (el) => {
    if (el.tagName === "TEXTAREA") return "textarea";
    // `type` absent ou inconnu vaut `text` ; email, téléphone, date, recherche… sont écartés.
    if (el.tagName === "INPUT") return el.type === "text" ? "input" : null;
    if (el.tagName === "SELECT") return null;
    const racineEditable = !(el.parentElement && el.parentElement.isContentEditable);
    return el.isContentEditable && racineEditable ? "editable" : null;
  };

  const champs = [];
  const parcourir = (racine) => {
    for (const el of racine.querySelectorAll("*")) {
      if (champs.length >= MAX_CHAMPS) return;
      if (estUnChamp(el)) {
        const sorte = balise(el);
        if (sorte && !el.disabled && !el.readOnly && visible(el)) {
          const lu = libelle(el);
          const nom = court(lu.texte) || "";
          const max = sorte === "editable" ? -1 : el.maxLength;
          champs.push({
            balise: sorte,
            libelle: nom,
            libelle_explicite: lu.explicite,
            nom: court(el.getAttribute("name")),
            identifiant: court(el.id),
            autocomplete: court(el.getAttribute("autocomplete")),
            indication: court(el.getAttribute("placeholder") || el.getAttribute("aria-placeholder")),
            aide: court(aide(el, nom)),
            limite: max > 0 ? max : null,
            obligatoire: Boolean(el.required) || el.getAttribute("aria-required") === "true",
            document: location.href,
          });
        }
      }
      if (el.shadowRoot) parcourir(el.shadowRoot);
    }
  };
  parcourir(document);

  return {
    url: location.href,
    titre: document.title,
    visible: document.visibilityState === "visible",
    champs,
  };
})()
