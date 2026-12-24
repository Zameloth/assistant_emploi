import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afficher } from "@/test-utils";

const ONGLETS = [
  ["Tri", "/tri"],
  ["Candidatures", "/candidatures"],
  ["À confirmer", "/a-confirmer"],
  ["Labels", "/labels"],
] as const;

describe("navigation", () => {
  it.each(ONGLETS)("l'onglet %s mène à %s", async (nom, chemin) => {
    await afficher("/tri");

    const lien = await screen.findByRole("link", { name: nom });

    expect(lien).toHaveAttribute("href", chemin);
  });

  it("la racine redirige vers l'onglet Tri", async () => {
    const { router } = await afficher("/");

    expect(router.state.location.pathname).toBe("/tri");
  });

  it("cliquer sur un onglet affiche sa page vide et le marque comme actif", async () => {
    await afficher("/tri");

    await userEvent.click(await screen.findByRole("link", { name: "Labels" }));

    expect(await screen.findByRole("heading", { name: "Labels" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Labels" })).toHaveAttribute("aria-current", "page");
  });

  it("une route profonde affiche sa page, avec l'identifiant", async () => {
    await afficher("/offres/123");

    expect(await screen.findByRole("heading", { name: "Offre 123" })).toBeInTheDocument();
  });

  it("le détail d'une action à confirmer garde l'onglet À confirmer actif", async () => {
    await afficher("/a-confirmer/7");

    expect(await screen.findByRole("heading", { name: "À confirmer n° 7" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "À confirmer" })).toHaveAttribute(
      "aria-current",
      "page",
    );
  });
});

describe("mise en page selon la largeur", () => {
  it("sur téléphone, les onglets sont dans une barre en bas", async () => {
    await afficher("/tri", 390);

    const barre = await screen.findByRole("navigation", { name: "Onglets" });

    expect(barre).toHaveAttribute("data-disposition", "bas");
  });

  it("sur PC, les onglets sont dans une barre latérale", async () => {
    await afficher("/tri", 1280);

    const barre = await screen.findByRole("navigation", { name: "Onglets" });

    expect(barre).toHaveAttribute("data-disposition", "cote");
  });

  it("à la limite de 768 px, la disposition est celle du PC", async () => {
    await afficher("/tri", 768);

    expect(await screen.findByRole("navigation", { name: "Onglets" })).toHaveAttribute(
      "data-disposition",
      "cote",
    );
  });
});

describe("coquille", () => {
  it.each([
    [390, "bas"],
    [1280, "cote"],
  ])(
    "à %i px, la coquille et la barre suivent la même disposition (%s)",
    async (largeur, attendue) => {
      const { container } = await afficher("/tri", largeur);

      const barre = await screen.findByRole("navigation", { name: "Onglets" });

      expect(container.querySelector("[data-coquille]")).toHaveAttribute(
        "data-disposition",
        attendue,
      );
      expect(barre).toHaveAttribute("data-disposition", attendue);
    },
  );
});
