/** Signe l'extension chez AMO, canal « unlisted », et dépose le .xpi dans `web-ext-artifacts/`.
 * Relançable : AMO refuse deux fois la même version, une version déjà envoyée est donc reprise
 * (attente de l'approbation, puis téléchargement) au lieu d'être renvoyée.
 * Usage : `node scripts/signer.ts <dossier du build> <zip des sources>`, avec WEB_EXT_API_KEY et
 * WEB_EXT_API_SECRET, les variables que lit web-ext. */
import { execFileSync } from "node:child_process";
import { mkdirSync, readFileSync } from "node:fs";
import { join } from "node:path";
import Client, { JwtApiAuth } from "web-ext/util/submit-addon";

const DESTINATION = "web-ext-artifacts";

const [build, sources] = process.argv.slice(2);
const {
  WEB_EXT_API_KEY: apiKey,
  WEB_EXT_API_SECRET: apiSecret,
  WEB_EXT_AMO_BASE_URL: api = "https://addons.mozilla.org/api/v5/",
} = process.env;
if (!build || !sources) throw new Error("Usage : signer.ts <dossier du build> <zip des sources>");
if (!apiKey || !apiSecret) throw new Error("WEB_EXT_API_KEY et WEB_EXT_API_SECRET sont requis");

const manifest = JSON.parse(readFileSync(join(build, "manifest.json"), "utf-8"));
const id: string = manifest.browser_specific_settings.gecko.id;

const amo = new Client({
  apiAuth: new JwtApiAuth({ apiKey, apiSecret }),
  baseUrl: new URL(api),
  downloadDir: DESTINATION,
});
const reponse = await amo.fetch(new URL(`addon/${id}/versions/v${manifest.version}/`, amo.apiUrl));

if (reponse.status === 404) {
  execFileSync(
    "npx",
    ["web-ext", "sign", "--channel", "unlisted"].concat(
      ["--source-dir", build, "--artifacts-dir", DESTINATION],
      ["--upload-source-code", sources],
    ),
    { stdio: "inherit" },
  );
} else if (reponse.ok) {
  const version = await reponse.json();
  if (version.file.status === "disabled") {
    throw new Error(`AMO a refusé ou désactivé la ${manifest.version} : ${version.edit_url}`);
  }
  console.log(`La ${manifest.version} est déjà chez AMO : reprise.`);
  mkdirSync(DESTINATION, { recursive: true });
  // L'échec a pu tomber entre l'envoi de la version et celui de ses sources.
  const manquantes = version.source
    ? undefined
    : { version: { source: amo.fileFromSync(sources) } };
  await amo.doAfterSubmit(id, version.id, version.edit_url, manquantes);
} else {
  throw new Error(`AMO a répondu ${reponse.status} : ${await reponse.text()}`);
}
