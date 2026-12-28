import { execFileSync, spawnSync } from "node:child_process";
import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

/** Un dépôt Git jetable, isolé de la configuration Git du poste. */
export function depotJetable() {
  const racine = mkdtempSync(join(tmpdir(), "depot-"));
  const dossier = join(racine, "travail");
  const env = {
    ...process.env,
    GIT_CONFIG_GLOBAL: "/dev/null",
    GIT_CONFIG_SYSTEM: "/dev/null",
    GIT_AUTHOR_NAME: "test",
    GIT_AUTHOR_EMAIL: "test@exemple.test",
    GIT_COMMITTER_NAME: "test",
    GIT_COMMITTER_EMAIL: "test@exemple.test",
  };
  execFileSync("git", ["init", "--quiet", "--initial-branch=main", dossier], { env });
  return {
    racine,
    dossier,
    git: (...args: string[]) =>
      execFileSync("git", args, { cwd: dossier, env, encoding: "utf-8", stdio: "pipe" }).trim(),
    lancer: (script: string, ...args: string[]) =>
      spawnSync(script, args, { cwd: dossier, env, encoding: "utf-8" }),
    supprimer: () => rmSync(racine, { recursive: true, force: true }),
  };
}
