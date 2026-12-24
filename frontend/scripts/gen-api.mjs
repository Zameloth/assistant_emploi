// Régénère src/api/schema.d.ts depuis l'OpenAPI de l'app FastAPI, sans la lancer en serveur :
// `python -m assistant_emploi.web.openapi` imprime le schéma. Voir frontend/README.md.
import { execFileSync } from "node:child_process";
import { mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const racine = new URL("../..", import.meta.url).pathname;
const schema = execFileSync(
  "uv",
  ["run", "--project", racine, "python", "-m", "assistant_emploi.web.openapi"],
  {
    encoding: "utf8",
    maxBuffer: 64 * 1024 * 1024,
  },
);

const dossier = mkdtempSync(join(tmpdir(), "openapi-"));
try {
  const entree = join(dossier, "openapi.json");
  writeFileSync(entree, schema);
  execFileSync("npx", ["--no-install", "openapi-typescript", entree, "-o", "src/api/schema.d.ts"], {
    stdio: "inherit",
  });
} finally {
  rmSync(dossier, { recursive: true, force: true });
}
