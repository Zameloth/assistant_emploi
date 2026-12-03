import { creerClient } from "@/api/client";

describe("client de l'API", () => {
  it("appelle l'API sur la même origine, avec les chemins typés par l'OpenAPI", async () => {
    const appels: Request[] = [];
    const client = creerClient(async (requete) => {
      appels.push(requete);
      return Response.json({ status: "ok" });
    });

    const { data } = await client.GET("/healthz");

    expect(data).toEqual({ status: "ok" });
    expect(new URL(appels[0].url).pathname).toBe("/healthz");
    expect(new URL(appels[0].url).origin).toBe(window.location.origin);
  });
});
