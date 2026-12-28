import { defineConfig } from "wxt";
import { MOTIFS_LISTE_BLANCHE } from "./src/liste-blanche";

export default defineConfig({
  manifestVersion: 3,
  // Les imports sont explicites, comme dans frontend/.
  imports: false,
  manifest: ({ browser }) => ({
    name: "Assistant emploi",
    description: "Le panneau de l'Assistant emploi, à côté du formulaire de candidature.",
    permissions: ["activeTab", "scripting", "tabs", "storage"],
    optional_host_permissions: MOTIFS_LISTE_BLANCHE,
    ...(browser === "firefox" && {
      browser_specific_settings: {
        gecko: {
          // Identifiant définitif : le changer ferait une autre extension pour AMO.
          id: "{a34026ac-5a37-4dad-a7ec-85200d01275c}",
          strict_min_version: "142.0",
          // Publié à chaque version par le job `publication` (.github/workflows/extension.yml).
          update_url:
            "https://github.com/Zameloth/assistant_emploi/releases/latest/download/updates.json",
          data_collection_permissions: { required: ["none"] },
        },
      },
    }),
  }),
});
