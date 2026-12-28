// @vitest-environment node
import { execFileSync } from "node:child_process";
import { mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { afterEach, beforeEach, expect, it } from "vitest";

let dossier: string;

beforeEach(() => {
  dossier = mkdtempSync(join(tmpdir(), "maj-"));
});
afterEach(() => rmSync(dossier, { recursive: true, force: true }));

it("annonce à Firefox la version signée, son adresse et son empreinte", () => {
  const manifest = join(dossier, "manifest.json");
  const xpi = join(dossier, "assistant-emploi-1.2.3.xpi");
  writeFileSync(
    manifest,
    JSON.stringify({
      version: "1.2.3",
      browser_specific_settings: { gecko: { id: "{abc}", strict_min_version: "142.0" } },
    }),
  );
  writeFileSync(xpi, "abc");
  const adresse = "https://exemple.test/v1/assistant-emploi-1.2.3.xpi";

  const sortie = execFileSync("node", ["scripts/mises-a-jour.ts", manifest, xpi, adresse], {
    encoding: "utf-8",
  });

  expect(JSON.parse(sortie)).toEqual({
    addons: {
      "{abc}": {
        updates: [
          {
            version: "1.2.3",
            update_link: adresse,
            // SHA-256 de « abc », vecteur de test du NIST.
            update_hash: "sha256:ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad",
            applications: { gecko: { strict_min_version: "142.0" } },
          },
        ],
      },
    },
  });
});
