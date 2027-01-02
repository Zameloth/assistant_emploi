// « Pré-remplir » (#95) : le corps d'une fonction, précédé de dom_commun.js, évalué dans un monde
// isolé du cadre du formulaire par le `pilote`, ou par l'extension (#127), sur sa liste blanche
// seulement. Il y installe `globalThis.__ae`, qu'ils appellent ensuite dans le même monde :
// inventaire des champs, saisie, contours.
//
// Jamais de soumission : aucun click(), submit(), requestSubmit(), focus() ni touche simulée ;
// aucun bouton ni lien n'est inventorié. Une saisie pose la valeur puis émet `input` et
// `change`, comme une frappe, pour que l'application de la page la retienne. Les fichiers sont
// joints par le pilote (`DOM.setFileInputFiles`), ou ici pour l'extension (`joindre`).
  const TEXTES = new Set(["text", "email", "tel", "url", "number", "search"]);
  const EXCLUS = new Set(["hidden", "submit", "button", "image", "reset"]);
  const COULEURS = {
    rempli: "rgb(22, 163, 74)",
    a_verifier: "rgb(245, 158, 11)",
    obligatoire_non_rempli: "rgb(220, 38, 38)",
    deja_saisi: "rgb(37, 99, 235)",
  };

  let champs = [];
  // Les fichiers posés par `joindre` : leur champ, sa description et leur nom. Gardés d'un
  // pré-remplissage à l'autre de la même page.
  const joints = globalThis.__ae?.joints ?? [];
  const memoire = new Map();

  const sorte = (el) => {
    if (el.tagName === "TEXTAREA") return "long";
    if (el.tagName === "SELECT") return "choix";
    if (el.tagName === "INPUT") {
      if (EXCLUS.has(el.type)) return null;
      if (el.type === "file") return "fichier";
      if (el.getAttribute("role") === "combobox" || el.getAttribute("aria-autocomplete") === "list") {
        return "choix";
      }
      return TEXTES.has(el.type) ? "texte" : "choix";
    }
    const racineEditable = !(el.parentElement && el.parentElement.isContentEditable);
    return el.isContentEditable && racineEditable ? "long" : null;
  };

  const estUneCoche = (el) => el.tagName === "INPUT" && el.matches(COCHES);
  // Ashby : « Yes » et « No » sont deux boutons, posés devant une case masquée.
  const boutonsOuiNon = (el) => {
    const g = el.closest(".ashby-application-form-input-yesno");
    return g ? [...g.querySelectorAll("button[aria-pressed]")] : [];
  };

  // Un fichier ou une case vit dans un groupe (`role="group"`) qui porte son vrai libellé et son
  // caractère obligatoire (Greenhouse : « Resume/CV* » autour d'un champ dont le <label> dit
  // « Attach »).
  const groupe = (el) => el.closest(GROUPES);

  const libelleDe = (el, genre) => {
    const g = genre === "fichier" ? groupe(el) : null;
    const ids = g && g.getAttribute("aria-labelledby");
    if (ids) {
      const t = net(ids.split(/\s+/).map((id) => texte(parId(g, id))).join(" "));
      if (t) return t;
    }
    // Le libellé d'un bouton ou d'une case est celui d'une option : la question est celle du groupe.
    const tous = estUneCoche(el) ? membres(el) : [];
    if (tous.length > 1 || (tous.length && groupeDe(tous))) {
      const t = question(tous).lu.texte;
      if (t) return t;
    }
    const t = libelle(el).texte;
    // Lever met le bouton et l'avancement de l'analyse du CV dans le <label>, après le « ✱ ».
    return genre === "fichier" ? t.replace(/✱.*$/, "✱") : t;
  };

  const obligatoire = (el, genre) => {
    if (el.required || el.getAttribute("aria-required") === "true") return true;
    // Ashby ne le dit que par une classe du <label>, Lever par un « ✱ » autour du fichier.
    const titre = titreAshby(el);
    if (titre && /(^|[\s_])required([\s_]|$)/.test(titre.className)) return true;
    if (genre === "fichier" && libelleDe(el, genre).includes("✱")) return true;
    const g = genre === "fichier" || genre === "choix" ? groupe(el) : null;
    return Boolean(g && g.getAttribute("aria-required") === "true");
  };

  const valeur = (el) => (el.isContentEditable && el.tagName !== "INPUT" && el.tagName !== "TEXTAREA"
    ? net(el.textContent)
    : el.value);

  const rempli = (el, genre) => {
    if (genre === "fichier") {
      // Ashby affiche le fichier retenu, aussi celui que l'`input` n'a pas reçu (« Autofill from
      // resume ») ou n'a plus (supprimé par l'utilisateur).
      const ashby = el.closest(".ashby-application-form-input-file");
      if (ashby) return Boolean(ashby.querySelector(".ashby-application-form-input-file-item"));
      return el.files.length > 0;
    }
    if (estUneCoche(el)) {
      return membres(el).some((c) => c.checked) || boutonsOuiNon(el).some(
        (bouton) => bouton.getAttribute("aria-pressed") === "true",
      );
    }
    if (genre === "choix" && el.tagName === "INPUT") {
      // Une liste déroulante à saisie (react-select) garde le choix hors du champ.
      const porteur = el.closest("[data-value]");
      if (porteur && porteur.dataset.value) return true;
    }
    return net(valeur(el)) !== "";
  };

  // Les champs de texte que l'utilisateur tape pendant le pré-remplissage (dans Neko, pendant l'attente
  // de l'analyse du CV) : une vraie frappe émet des `input` de confiance, nos saisies non. Un
  // fichier joint par `DOM.setFileInputFiles` en émet un aussi : seuls les textes comptent.
  const touches = new WeakSet();
  document.addEventListener("input", (e) => {
    const el = e.composedPath()[0] || e.target;
    const genre = el instanceof Element && estUnChamp(el) ? sorte(el) : null;
    if (e.isTrusted && (genre === "texte" || genre === "long")) touches.add(el);
  }, true);

  const cle = (el, index) => el.id || el.getAttribute("name") || `#${index}`;
  const cleDe = ({ identifiant, nom, index }) => identifiant || nom || `#${index}`;
  const nomme = (el) => Boolean(el.id || el.getAttribute("name"));

  const decrire = (el, index, genre) => ({
    index,
    sorte: genre,
    identifiant: el.id || null,
    nom: el.getAttribute("name"),
    libelle: libelleDe(el, genre),
    obligatoire: obligatoire(el, genre),
    rempli: rempli(el, genre),
    touche: touches.has(el),
  });

  const inventorier = () => {
    champs = [];
    const descriptions = [];
    // Une question à boutons ou à cases compte une fois, à sa première option montrée.
    const coches = new Set();
    const parcourir = (racine) => {
      for (const el of racine.querySelectorAll("*")) {
        if (estUnChamp(el) && el.getAttribute("aria-hidden") !== "true" && !el.disabled) {
          const genre = sorte(el);
          // Les fichiers sont presque toujours masqués derrière un bouton « Joindre ».
          const montre = genre === "fichier" || visible(el)
            || (estUneCoche(el) && (cocheVisible(el) || boutonsOuiNon(el).some(visible)));
          if (genre && montre && !el.readOnly && !coches.has(el)) {
            if (estUneCoche(el)) membres(el).forEach((c) => coches.add(c));
            const index = champs.length;
            champs.push(el);
            descriptions.push(decrire(el, index, genre));
          }
        }
        if (el.shadowRoot) parcourir(el.shadowRoot);
      }
    };
    parcourir(document);
    // Greenhouse et Workday retirent le champ d'un fichier une fois posé (ADR 0006) : il est retenu
    // si la page affiche son nom, et le groupe où elle l'affiche tient lieu de champ.
    for (const { el, description, nom } of joints) {
      if (el.isConnected || descriptions.some((d) => cleDe(d) === cleDe(description))) continue;
      const affichage = [...document.body.querySelectorAll("*")].findLast(
        (candidat) => candidat.textContent.includes(nom) && visible(candidat),
      );
      const index = champs.length;
      champs.push(affichage ? groupe(affichage) || affichage : el);
      descriptions.push({ ...description, index, rempli: Boolean(affichage) });
    }
    return descriptions;
  };

  const poser = (el, texteAPoser) => {
    if (el.tagName === "INPUT" || el.tagName === "TEXTAREA") {
      const prototype = el.tagName === "INPUT" ? HTMLInputElement.prototype : HTMLTextAreaElement.prototype;
      // Le mutateur natif : celui d'une application (React) qui surveille `value` est contourné,
      // qui voit alors l'événement `input` comme une frappe.
      Object.getOwnPropertyDescriptor(prototype, "value").set.call(el, texteAPoser);
    } else {
      el.textContent = texteAPoser;
    }
    el.dispatchEvent(new Event("input", { bubbles: true }));
    el.dispatchEvent(new Event("change", { bubbles: true }));
  };

  // Retient les textes déjà saisis (par l'utilisateur) : `restaurer` les remet si la page les écrase,
  // comme l'analyse du CV de Greenhouse. Un champ sans id ni name n'a pas de clé sûre d'un
  // inventaire à l'autre : il n'est ni retenu ni rétabli.
  // Lever garde le lieu choisi dans un champ caché, que son analyse du CV réécrit toujours.
  const lieuChoisi = () => document.querySelector("input[type=hidden][name=selectedLocation]");
  let lieuMemorise = "";
  const memoriser = () => {
    memoire.clear();
    lieuMemorise = lieuChoisi()?.value ?? "";
    champs.forEach((el, index) => {
      const genre = sorte(el);
      if ((genre === "texte" || genre === "long") && nomme(el) && rempli(el, genre)) {
        memoire.set(cle(el, index), valeur(el));
      }
    });
  };

  const restaurer = () => {
    inventorier();
    champs.forEach((el, index) => {
      const k = cle(el, index);
      if (memoire.has(k) && !touches.has(el) && valeur(el) !== memoire.get(k)) {
        poser(el, memoire.get(k));
      }
    });
    // Sauf si l'utilisateur vient de taper un autre lieu.
    if (lieuMemorise && !champs.some((el) => el.name === "location" && touches.has(el))) {
      lieuChoisi().value = lieuMemorise;
    }
  };

  const remplir = (index, texteAPoser) => {
    const el = champs[index];
    if (!el || !el.isConnected || touches.has(el)) return false;
    poser(el, texteAPoser);
    return true;
  };

  // Pose un PDF, donné en base64, comme après le sélecteur de fichiers.
  const joindre = (index, nom, contenu) => {
    const el = champs[index];
    if (!el || !el.isConnected || sorte(el) !== "fichier") return false;
    if (rempli(el, "fichier")) {
      touches.add(el); // joint par l'utilisateur depuis l'inventaire
      return false;
    }
    const octets = Uint8Array.from(atob(contenu), (c) => c.charCodeAt(0));
    const transfert = new DataTransfer();
    joints.push({ el, nom, description: decrire(el, index, "fichier") });
    transfert.items.add(new File([octets], nom, { type: "application/pdf" }));
    el.files = transfert.files;
    el.dispatchEvent(new Event("input", { bubbles: true }));
    el.dispatchEvent(new Event("change", { bubbles: true }));
    return true;
  };

  const marquer = (etats) => {
    for (const { index, etat } of etats) {
      const el = champs[index];
      if (!el) continue;
      const genre = sorte(el);
      const cible = (genre === "fichier" && (groupe(el) || el.parentElement))
        || (estUneCoche(el) && !visible(el) && (groupe(el) || el.labels[0])) || el;
      cible.style.setProperty("outline", `3px solid ${COULEURS[etat]}`, "important");
      cible.style.setProperty("outline-offset", "2px", "important");
    }
    return true;
  };

  globalThis.__ae = {
    inventorier,
    memoriser,
    restaurer,
    remplir,
    joindre,
    joints,
    marquer,
    element: (index) => champs[index],
  };
  return true;
