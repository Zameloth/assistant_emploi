"""L'adaptateur IMAP du port `Messagerie`, contre une connexion IMAP simulée (sans Bridge)."""

import imaplib
from pathlib import Path

import pytest

from assistant_emploi.messagerie.imap import MessagerieImap
from assistant_emploi.messagerie.port import MessagerieInjoignable

FIXTURES = Path(__file__).parent / "fixtures" / "messagerie"


class ConnexionImapSimulee:
    """Le sous-ensemble d'IMAP4 que l'adaptateur emploie : un serveur à un dossier."""

    def __init__(self, messages: dict[int, bytes], uidvalidity: int = 42):
        self.messages = messages
        self.uidvalidity = uidvalidity
        self.dossier_choisi: str | None = None
        self.deconnectee = False

    def starttls(self, ssl_context=None):
        return "OK", [b"Begin TLS negotiation now"]

    def login(self, utilisateur: str, mot_de_passe: str):
        if mot_de_passe != "mot-de-passe-bridge":
            raise imaplib.IMAP4.error("[AUTHENTICATIONFAILED] Login failed")
        return "OK", [b"Authenticated"]

    def select(self, dossier: str, readonly: bool = False):
        assert readonly, "la relève ne modifie jamais la boîte"
        self.dossier_choisi = dossier
        return "OK", [str(len(self.messages)).encode()]

    def response(self, code: str):
        assert code == "UIDVALIDITY"
        return code, [str(self.uidvalidity).encode()]

    def uid(self, commande: str, *arguments: str):
        if commande == "SEARCH":
            debut = int(arguments[1].split()[1].split(":")[0])
            uids = sorted(u for u in self.messages if u >= debut)
            # Comme un vrai serveur : `n:*` rend au moins le dernier message, même plus ancien.
            uids = uids or sorted(self.messages)[-1:]
            return "OK", [" ".join(map(str, uids)).encode()]
        assert commande == "FETCH" and arguments[1] == "(BODY.PEEK[])"
        brut = self.messages[int(arguments[0])]
        return "OK", [(f"1 (UID {arguments[0]} BODY[] {{{len(brut)}}}".encode(), brut), b")"]

    def logout(self):
        self.deconnectee = True
        return "BYE", [b"Logging out"]


def _boite(**options) -> tuple[MessagerieImap, ConnexionImapSimulee]:
    messages = {
        1: (FIXTURES / "INBOX" / "accuse_reception.eml").read_bytes(),
        2: (FIXTURES / "INBOX" / "proposition_entretien.eml").read_bytes(),
        3: (FIXTURES / "Sent" / "candidature_brumeval.eml").read_bytes(),
    }
    connexion = ConnexionImapSimulee(messages)
    imap = MessagerieImap(
        hote="bridge",
        port=143,
        utilisateur="bridge-utilisateur",
        mot_de_passe="mot-de-passe-bridge",
        connecter=lambda hote, port: connexion,
        **options,
    )
    return imap, connexion


def test_lire_rend_les_messages_apres_l_uid_et_l_uidvalidity_du_dossier():
    imap, connexion = _boite()

    lot = imap.lire("INBOX", apres_uid=1)

    assert lot.uidvalidity == 42
    assert [(m.uid, m.objet) for m in lot.messages] == [
        (2, "Proposition d'entretien"),
        (3, "Candidature Data Analyst"),
    ]
    assert connexion.dossier_choisi == "INBOX"
    assert connexion.deconnectee


def test_lire_ne_rend_rien_quand_il_n_y_a_rien_de_nouveau():
    imap, _ = _boite()

    assert imap.lire("INBOX", apres_uid=3).messages == ()


def test_lire_rend_au_plus_un_lot_les_plus_anciens_d_abord():
    imap, _ = _boite(taille_lot=2)

    assert [m.uid for m in imap.lire("INBOX", apres_uid=0).messages] == [1, 2]


def test_un_serveur_qui_refuse_la_connexion_rend_bridge_injoignable():
    def refuser(hote, port):
        raise ConnectionRefusedError

    imap = MessagerieImap("bridge", 143, "u", "p", connecter=refuser)

    with pytest.raises(MessagerieInjoignable):
        imap.lire("INBOX", apres_uid=0)


def test_des_identifiants_refuses_rendent_bridge_injoignable():
    connexion = ConnexionImapSimulee({})
    imap = MessagerieImap("bridge", 143, "u", "mauvais", connecter=lambda hote, port: connexion)

    with pytest.raises(MessagerieInjoignable):
        imap.lire("INBOX", apres_uid=0)


def test_sans_identifiants_bridge_la_releve_echoue_sans_ouvrir_de_connexion():
    def ne_pas_appeler(hote, port):
        raise AssertionError("aucune connexion sans identifiants")

    imap = MessagerieImap("bridge", 143, None, None, connecter=ne_pas_appeler)

    with pytest.raises(MessagerieInjoignable, match="identifiants"):
        imap.lire("INBOX", apres_uid=0)
