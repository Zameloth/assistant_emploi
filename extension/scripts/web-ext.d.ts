// web-ext ne livre pas de types : ceux du seul client AMO dont `signer.ts` se sert.
declare module "web-ext/util/submit-addon" {
  export class JwtApiAuth {
    constructor(options: { apiKey: string; apiSecret: string });
  }
  export default class Client {
    constructor(options: { apiAuth: JwtApiAuth; baseUrl: URL; downloadDir: string });
    apiUrl: URL;
    fetch(url: URL): Promise<Response>;
    fileFromSync(chemin: string): File;
    doAfterSubmit(
      addonId: string,
      versionId: number,
      editUrl: string,
      patchData?: { version: { source: File } },
    ): Promise<unknown>;
  }
}
