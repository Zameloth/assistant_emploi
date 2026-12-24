import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { activerPush, desactiverPush, envoyerNotificationDeTest, etatPush } from "@/lib/push";

const BOUTON =
  "rounded-md bg-primary px-4 py-2 text-sm font-medium text-primary-foreground disabled:opacity-50";

function Notifications() {
  const client = useQueryClient();
  const etat = useQuery({ queryKey: ["etat-push"], queryFn: etatPush });
  const [message, setMessage] = useState<string | null>(null);

  async function executer(action: () => Promise<string | void>) {
    try {
      setMessage((await action()) ?? null);
    } catch (erreur) {
      setMessage(erreur instanceof Error ? erreur.message : "Erreur inattendue");
    }
    await client.invalidateQueries({ queryKey: ["etat-push"] });
  }

  return (
    <section className="mt-6">
      <h2 className="text-lg font-semibold">Notifications</h2>
      {etat.data === "non-supporte" && (
        <p className="mt-2 text-muted-foreground">
          Ce navigateur ne gère pas les notifications. Sur iPhone, ajoutez d'abord l'application à
          l'écran d'accueil.
        </p>
      )}
      {etat.data === "refuse" && (
        <p className="mt-2 text-muted-foreground">
          Les notifications sont bloquées : autorisez-les dans les réglages de l'appareil.
        </p>
      )}
      {etat.data === "inactif" && (
        <button
          className={`${BOUTON} mt-2`}
          onClick={() => executer(async () => void (await activerPush()))}
        >
          Activer les notifications
        </button>
      )}
      {etat.data === "actif" && (
        <div className="mt-2 flex flex-wrap gap-2">
          <button
            className={BOUTON}
            onClick={() =>
              executer(async () => {
                const { envoyees, echecs } = await envoyerNotificationDeTest();
                return echecs
                  ? `${envoyees} appareil(s) notifié(s), ${echecs} en échec.`
                  : `${envoyees} appareil(s) notifié(s).`;
              })
            }
          >
            Envoyer une notification de test
          </button>
          <button className={BOUTON} onClick={() => executer(desactiverPush)}>
            Désactiver les notifications
          </button>
        </div>
      )}
      {message && (
        <p role="status" className="mt-2 text-sm">
          {message}
        </p>
      )}
    </section>
  );
}

export function PageReglages() {
  return (
    <section className="p-6">
      <h1 className="text-2xl font-semibold">Réglages</h1>
      <Notifications />
    </section>
  );
}
