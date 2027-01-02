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
    const racineEditable = !(el.parentElement && el.parentElement.isContentEditable);
    return el.isContentEditable && racineEditable ? "editable" : null;
  };

  // Les choix (#119) : listes natives, groupes de boutons ou de cases, menus maison. Un menu maison
  // fermé n'a pas ses options dans le DOM : les faire apparaître demanderait un clic.
  const COCHES = "input[type='radio'], input[type='checkbox'], [role='radio']";
  const GROUPES = "fieldset, [role='radiogroup'], [role='group']";
  const MENUS = "[role='combobox']:not(select), [aria-haspopup='listbox']";
  const MAX_OPTIONS = 300;
  const PAS_UNE_OPTION = /^(?:[-–—.…\s]*|(?:please )?(?:select|choose)\b.*|(?:veuillez )?(?:s[ée]lectionn|choisi).*)$/i;

  const exige = (el) => Boolean(el.required) || el.getAttribute("aria-required") === "true";
  const unChoix = (el, lu, options, multiple, obligatoire) => ({
    balise: "choix",
    libelle: court(lu.texte) || "",
    libelle_explicite: lu.explicite,
    nom: court(el.getAttribute("name")),
    identifiant: court(el.id),
    autocomplete: court(el.getAttribute("autocomplete")),
    options,
    multiple,
    obligatoire,
    document: location.href,
  });

  const liste = (el) => {
    if (el.disabled || !visible(el)) return null;
    const options = [...el.options]
      .filter((o, rang) => !o.disabled && o.value !== "" && !(rang === 0 && PAS_UNE_OPTION.test(net(o.text))))
      .slice(0, MAX_OPTIONS)
      .map((o) => court(o.text))
      .filter(Boolean);
    return unChoix(el, libelle(el), options, el.multiple, exige(el));
  };

  const menu = (el) => {
    if (el.disabled || !(visible(el) || visible(el.parentElement))) return null;
    return unChoix(el, libelle(el), null, el.getAttribute("aria-multiselectable") === "true", exige(el));
  };

  // Une case ou un bouton masqué derrière son libellé stylé se voit par ce libellé.
  const cocheVisible = (el) => visible(el) || [...(el.labels || [])].some(visible);
  const libelleDeCoche = (el) => {
    if (el.tagName !== "INPUT") return net(el.getAttribute("aria-label")) || net(el.textContent);
    const lu = libelle(el);
    return lu.explicite ? lu.texte : net(el.nextSibling && el.nextSibling.textContent);
  };

  // Un groupe qui n'a pas d'autre champ que ces boutons ; un fieldset de plusieurs questions est une
  // section.
  const groupeDe = (coches) => {
    const groupe = coches[0].closest(GROUPES);
    const seuls = groupe && [...groupe.querySelectorAll(CHAMPS)].every((c) => coches.includes(c));
    return seuls ? groupe : null;
  };

  // Les boutons ou les cases d'une même question : le même `name`, sinon le même groupe.
  const membres = (el) => {
    const genre = el.type || "radio";
    const memeGenre = (racine) => [...racine.querySelectorAll(COCHES)].filter((c) => (c.type || "radio") === genre);
    const parNom = el.name
      ? memeGenre(el.getRootNode()).filter((c) => c.name === el.name && c.form === el.form)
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

  const cochesLues = new Set();
  const coches = (el) => {
    if (cochesLues.has(el)) return null;
    const tous = membres(el);
    tous.forEach((c) => cochesLues.add(c));
    const actives = tous.filter((c) => !c.disabled && cocheVisible(c));
    // Une case isolée (« Se souvenir de moi », un consentement) n'est pas une question à options.
    if (!actives.length || (tous.length === 1 && !groupeDe(tous))) return null;
    const { lu, groupe } = question(tous);
    const options = actives.slice(0, MAX_OPTIONS).map((c) => court(libelleDeCoche(c)) || court(c.value));
    return unChoix(el, lu, options.filter(Boolean), el.type === "checkbox", tous.some(exige) || Boolean(groupe && exige(groupe)));
  };

  const choix = (el) => {
    if (el.tagName === "SELECT") return liste(el);
    if (el.matches(COCHES)) return coches(el);
    // Un menu maison posé sur une liste native (select2), ou dans un autre menu, la répète.
    const repete = el.closest("select + *") || (el.parentElement && el.parentElement.closest(MENUS));
    return repete ? null : menu(el);
  };
  const estUnChoix = (el) => el.matches(`select, ${COCHES}, ${MENUS}`);

  const champs = [];
  const parcourir = (racine) => {
    for (const el of racine.querySelectorAll("*")) {
      if (champs.length >= MAX_CHAMPS) return;
      if (estUnChoix(el)) {
        const lu = choix(el);
        if (lu) champs.push(lu);
      } else if (estUnChamp(el)) {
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
