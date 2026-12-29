import { api } from "@/api/client";
import type { components } from "@/api/schema";
import { messageDErreur } from "@/components/candidatures/actions";
import type { Pont } from "@/lib/pont";

type Fichier = components["schemas"]["FichierAJoindre"];

/** « Pré-remplir » par l'extension (#127) : elle inventorie les champs et applique, l'app décide. Les
 * PDF d'abord, dont l'analyse par l'ATS écrase des champs, puis les textes, enfin le bilan, que
 * l'app garde et que l'extension montre dans la page. Rejette avec la raison d'un échec. */
export async function preRemplir(pont: Pont, dossier: string): Promise<void> {
  const params = { path: { dossier } };
  const { page, cadre, champs: avant, repli } = await pont.inventorier(dossier);
  const formulaire = { page, cadre, avant };

  const { fichiers, attente } = donnees(
    await api.POST("/api/candidatures/{dossier}/pre-remplissage/fichiers", {
      params,
      body: formulaire,
    }),
  );
  const pdfs = await Promise.all(
    fichiers.map(async (fichier) => ({
      index: fichier.index,
      nom: fichier.nom,
      contenu: await telecharger(dossier, fichier),
    })),
  );
  const champs = await pont.remplir(dossier, { fichiers: pdfs, attente, consignes: [] });

  const consignes = donnees(
    await api.POST("/api/candidatures/{dossier}/pre-remplissage/consignes", {
      params,
      body: { ...formulaire, champs },
    }),
  );
  const apres = await pont.remplir(dossier, {
    fichiers: [],
    attente: 0,
    consignes: consignes.map(({ index, valeur }) => ({ index, valeur })),
  });

  const bilan = donnees(
    await api.POST("/api/candidatures/{dossier}/pre-remplissage/bilan", {
      params,
      body: { ...formulaire, apres, fichiers, consignes, repli },
    }),
  );
  pont.marquer(
    dossier,
    bilan.champs.map(({ index, etat }) => ({ index, etat })),
  );
}

/** Le PDF du Dossier, en base64. */
async function telecharger(dossier: string, { document }: Fichier): Promise<string> {
  const pdf = donnees(
    await api.GET("/api/candidatures/{dossier}/envoi/pdf/{document}", {
      params: { path: { dossier, document } },
      parseAs: "arrayBuffer",
    }),
  );
  const octets = Array.from(new Uint8Array(pdf), (octet) => String.fromCharCode(octet));
  return btoa(octets.join(""));
}

function donnees<T>({
  data,
  response,
  error,
}: {
  data?: T;
  response: Response;
  error?: unknown;
}): T {
  if (data === undefined) throw new Error(messageDErreur(response, error));
  return data;
}
