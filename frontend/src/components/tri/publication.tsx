import type { components } from "@/api/schema";

type Publication = Pick<
  components["schemas"]["OffreDuTri"],
  "publiee_le" | "publiee_le_approximative"
>;

// La locale en-CA écrit le jour en AAAA-MM-JJ, comme `publiee_le` : les deux se lisent alors à
// minuit UTC, et leur écart est un nombre entier de jours, changement d'heure ou non.
const JOUR_DE_PARIS = new Intl.DateTimeFormat("en-CA", { timeZone: "Europe/Paris" });

// `new Date("2026-12-12")` est minuit UTC : formaté à Paris la veille au soir, il reculerait d'un
// jour aux fuseaux à l'ouest de Greenwich ; en UTC, c'est toujours le bon jour.
const DATE_LONGUE = new Intl.DateTimeFormat("fr-FR", {
  day: "numeric",
  month: "long",
  year: "numeric",
  timeZone: "UTC",
});

/** Les jours écoulés depuis `jour` (« 2026-12-12 »), comptés à l'heure de Paris ; jamais négatif. */
function joursDepuis(jour: string, maintenant: Date): number {
  const aujourdhui = Date.parse(JOUR_DE_PARIS.format(maintenant));
  return Math.max(0, Math.round((aujourdhui - Date.parse(jour)) / 86_400_000));
}

/** « publiée il y a 12 jours », « ~ » devant le nombre quand la date est approximative. */
function libelle(jours: number, approximative: boolean): string {
  const environ = approximative ? "~" : "";
  if (jours === 0) return `publiée ${environ}aujourd'hui`;
  if (jours === 1) return `publiée ${environ}hier`;
  return `publiée il y a ${environ}${jours} jours`;
}

/** La date de publication de l'Offre, en date relative ; rien quand aucune Source ne la donne.
 * Celle qui est déduite d'une ancienneté (Indeed) est signalée approximative. Un `span` bloc, pour
 * se poser aussi dans un lien. */
export function DatePublication({ offre }: { offre: Publication }) {
  const { publiee_le: jour, publiee_le_approximative: approximative } = offre;
  if (!jour) return null;
  const exacte = DATE_LONGUE.format(new Date(jour));
  return (
    <span className="block text-sm text-muted-foreground">
      <time
        dateTime={jour}
        title={approximative ? `Vers le ${exacte}, déduite d'une ancienneté` : exacte}
      >
        {libelle(joursDepuis(jour, new Date()), approximative)}
      </time>
    </span>
  );
}
