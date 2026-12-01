# PROTOTYPE jetable : navigateur supervisé (Neko + Playwright)

Question et verdict : https://github.com/Zameloth/assistant_emploi/issues/18

    TS_IP=$(tailscale ip -4) docker compose up -d neko
    TS_IP=$(tailscale ip -4) docker compose run --rm remplir <url Greenhouse ou Lever>
    TS_IP=$(tailscale ip -4) docker compose run --rm remplir --detection

Puis http://<TS_IP>:8090, mot de passe `neko`. Le formulaire n'est jamais soumis.
