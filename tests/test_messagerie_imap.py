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
        self.fetchs: list[str] = []
        self.disparus: set[int] = set()
        self.connexions = 0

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
        assert commande == "FETCH" and arguments[1] == "(UID INTERNALDATE BODY.PEEK[])"
        self.fetchs.append(arguments[0])
        donnees: list = []
        for uid in map(int, arguments[0].split(",")):
            if uid in self.disparus or uid not in self.messages:
                continue  # un vrai serveur n'en dit rien
            brut = self.messages[uid]
            entete = (
                f'{uid} (UID {uid} INTERNALDATE "03-Dec-2026 09:30:00 +0100" BODY[] {{{len(brut)}}}'
            )
            donnees += [(entete.encode(), brut), b")"]
        return "OK", donnees

    def logout(self):
        self.deconnectee = True
        return "BYE", [b"Logging out"]


def _se_connecter(connexion):
    def connecter(hote, port):
        connexion.connexions += 1
        return connexion

    return connecter


def boite_de(**options) -> tuple[MessagerieImap, ConnexionImapSimulee]:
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
        connecter=_se_connecter(connexion),
        **options,
    )
    return imap, connexion


def test_lire_rend_les_messages_apres_l_uid_et_l_uidvalidity_du_dossier():
    imap, connexion = boite_de()

    with imap.ouvrir() as boite:
        lot = boite.lire("INBOX", apres_uid=1)

    assert lot.uidvalidity == 42
    assert [(m.uid, m.objet) for m in lot.messages] == [
        (2, "Proposition d'entretien"),
        (3, "Candidature Data Analyst"),
    ]
    assert connexion.dossier_choisi == "INBOX"
    assert connexion.deconnectee


def test_lire_ne_rend_rien_quand_il_n_y_a_rien_de_nouveau():
    imap, _ = boite_de()

    with imap.ouvrir() as boite:
        assert boite.lire("INBOX", apres_uid=3).messages == ()


def test_lire_rend_au_plus_un_lot_les_plus_anciens_d_abord():
    imap, _ = boite_de(taille_lot=2)

    with imap.ouvrir() as boite:
        assert [m.uid for m in boite.lire("INBOX", apres_uid=0).messages] == [1, 2]


def test_un_serveur_qui_refuse_la_connexion_rend_bridge_injoignable():
    def refuser(hote, port):
        raise ConnectionRefusedError

    imap = MessagerieImap("bridge", 143, "u", "p", connecter=refuser)

    with pytest.raises(MessagerieInjoignable), imap.ouvrir():
        pass


def test_des_identifiants_refuses_rendent_bridge_injoignable():
    connexion = ConnexionImapSimulee({})
    imap = MessagerieImap("bridge", 143, "u", "mauvais", connecter=_se_connecter(connexion))

    with pytest.raises(MessagerieInjoignable), imap.ouvrir():
        pass


def test_sans_identifiants_bridge_la_releve_echoue_sans_ouvrir_de_connexion():
    def ne_pas_appeler(hote, port):
        raise AssertionError("aucune connexion sans identifiants")

    imap = MessagerieImap("bridge", 143, None, None, connecter=ne_pas_appeler)

    with pytest.raises(MessagerieInjoignable, match="identifiants"), imap.ouvrir():
        pass


def test_un_message_disparu_entre_la_recherche_et_la_lecture_est_ignore():
    imap, connexion = boite_de()
    connexion.disparus = {2}

    with imap.ouvrir() as boite:
        lot = boite.lire("INBOX", apres_uid=0)

    assert [m.uid for m in lot.messages] == [1, 3]


def test_les_messages_d_un_lot_sont_lus_d_un_seul_fetch_avec_leur_date_de_reception():
    imap, connexion = boite_de()

    with imap.ouvrir() as boite:
        lot = boite.lire("INBOX", apres_uid=0)

    assert connexion.fetchs == ["1,2,3"]
    assert {m.recu_le.isoformat() for m in lot.messages} >= {"2026-11-30T08:15:00+00:00"}


def test_une_releve_n_ouvre_qu_une_connexion_pour_tous_les_dossiers_et_tous_les_lots():
    imap, connexion = boite_de(taille_lot=2)

    with imap.ouvrir() as boite:
        boite.lire("INBOX", apres_uid=0)
        boite.lire("INBOX", apres_uid=2)
        boite.lire("Sent", apres_uid=0)

    assert connexion.connexions == 1
    assert connexion.deconnectee


def test_la_date_de_reception_du_serveur_remplace_une_date_illisible():
    imap, connexion = boite_de()
    connexion.messages = {
        1: (FIXTURES.parent / "messagerie_formats" / "date_illisible.eml").read_bytes()
    }

    with imap.ouvrir() as boite:
        (message,) = boite.lire("INBOX", apres_uid=0).messages

    assert message.recu_le.isoformat() == "2026-12-03T08:30:00+00:00"
