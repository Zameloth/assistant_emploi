// « Lire cette page » (#65) : les champs à saisir d'un document, évalué dans un monde
// isolé de chaque cadre de l'onglet, par le `pilote` (Page.createIsolatedWorld) ou par l'extension
// (scripting.executeScript, #126).
//
// Le corps d'une fonction, précédé de dom_commun.js (navigateur/cdp.py, extension/scripts/scripts-dom.ts).
//
// Lecture seule : ce script ne fait que lire le DOM et les styles calculés. Il n'appelle jamais
// focus(), click(), scrollIntoView(), ni ne modifie un attribut, une valeur ou l'URL ; il ne
// déclenche aucun événement et n'émet aucune requête.
  const MAX_CHAMPS = 200;
  const MAX_TEXTE = 500;
  const court = (t) => {
    const n = net(t);
    return n ? n.slice(0, MAX_TEXTE) : null;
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
    iframes: iframes(document),
  };
