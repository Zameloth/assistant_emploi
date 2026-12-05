import { motion, type PanInfo } from "motion/react";
import type { ReactNode } from "react";
import { cn } from "@/lib/utils";

/** Au-delà de ce déplacement horizontal (px), un swipe vaut geste. */
export const SEUIL_SWIPE = 120;

/** La carte d'une Offre de la pile : glisser à droite ou à gauche déclenche `onDroite` ou
 * `onGauche` (sans eux, la carte ne se déplace pas). */
export function CarteGlissante({
  nom,
  onDroite,
  onGauche,
  children,
}: {
  nom: string;
  onDroite?: () => void;
  onGauche?: () => void;
  children: ReactNode;
}) {
  const glissable = Boolean(onDroite || onGauche);
  const finDuGlisser = (_: unknown, info: PanInfo) => {
    if (info.offset.x > SEUIL_SWIPE) onDroite?.();
    else if (info.offset.x < -SEUIL_SWIPE) onGauche?.();
  };
  return (
    <motion.article
      aria-label={nom}
      drag={glissable ? "x" : false}
      dragSnapToOrigin
      dragElastic={0.6}
      onDragEnd={finDuGlisser}
      initial={{ opacity: 0, scale: 0.97 }}
      animate={{ opacity: 1, scale: 1 }}
      exit={{ opacity: 0 }}
      transition={{ duration: 0.15 }}
      className={cn(
        "rounded-xl border border-border bg-background p-4 shadow-sm",
        glissable && "touch-pan-y cursor-grab active:cursor-grabbing",
      )}
    >
      {children}
    </motion.article>
  );
}
