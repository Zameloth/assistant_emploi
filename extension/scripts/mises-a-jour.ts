/** Écrit sur la sortie standard l'`updates.json` que Firefox lit à l'`update_url` du manifest.
 * Usage : `node scripts/mises-a-jour.ts <manifest.json> <xpi signé> <adresse du xpi>`. */
import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";

const [cheminManifest, cheminXpi, adresse] = process.argv.slice(2);
if (!cheminManifest || !cheminXpi || !adresse) {
  throw new Error("Usage : mises-a-jour.ts <manifest.json> <xpi> <adresse>");
}

const manifest = JSON.parse(readFileSync(cheminManifest, "utf-8"));
const { id, strict_min_version } = manifest.browser_specific_settings.gecko;
const empreinte = createHash("sha256").update(readFileSync(cheminXpi)).digest("hex");

const version = {
  version: manifest.version,
  update_link: adresse,
  update_hash: `sha256:${empreinte}`,
  applications: { gecko: { strict_min_version } },
};
console.log(JSON.stringify({ addons: { [id]: { updates: [version] } } }, null, 2));
