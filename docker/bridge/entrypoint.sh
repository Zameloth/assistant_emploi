#!/bin/bash
# Sans argument : Bridge en service. `init` : ouvre la CLI de Bridge pour `login` et `info`
# (premier login, à la main).
set -eu

# Bridge exige un gestionnaire de mots de passe : sans coffre `pass` il s'arrête. On le crée
# (clé GPG sans phrase de passe) au premier démarrage, pour que Bridge tourne à vide tant qu'aucun
# compte n'est connecté. Le coffre vit dans /root, sur le volume du compose.
if [[ ! -d /root/.password-store ]]; then
    gpg --generate-key --batch /protonmail/gpgparams
    pass init pass-key
fi

if [[ "${1:-}" == init ]]; then
    # Un seul Bridge à la fois sur le compte : le service `bridge` doit être arrêté (verrou dans
    # le volume).
    exec /protonmail/proton-bridge --cli
fi

# Bridge n'écoute que sur 127.0.0.1:1025 et :1143 et exige une connexion locale ; socat expose
# les vrais ports 25 et 143 en la lui présentant comme locale.
socat TCP-LISTEN:25,fork TCP:127.0.0.1:1025 &
socat TCP-LISTEN:143,fork TCP:127.0.0.1:1143 &

# Sans terminal, la CLI quitte sur EOF : on lui donne un tube qui ne se ferme jamais.
rm -f /tmp/faketty
mkfifo /tmp/faketty
exec 3<>/tmp/faketty
exec /protonmail/proton-bridge --cli <&3
