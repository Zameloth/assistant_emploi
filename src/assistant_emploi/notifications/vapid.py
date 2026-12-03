"""Clés VAPID : une paire ECDSA P-256, en base64url sans remplissage.

    uv run python -m assistant_emploi.notifications.vapid

affiche les trois lignes à mettre dans le `.env` du serveur (voir `.env.example`).
"""

import base64

from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat


def _b64url(octets: bytes) -> str:
    return base64.urlsafe_b64encode(octets).rstrip(b"=").decode()


def generer_cles() -> tuple[str, str]:
    """(clé publique, clé privée) : la publique est celle que le navigateur reçoit
    (`applicationServerKey`), la privée est un secret qui ne quitte jamais le serveur."""
    cle = ec.generate_private_key(ec.SECP256R1())
    privee = cle.private_numbers().private_value.to_bytes(32, "big")
    publique = cle.public_key().public_bytes(Encoding.X962, PublicFormat.UncompressedPoint)
    return _b64url(publique), _b64url(privee)


if __name__ == "__main__":
    publique, privee = generer_cles()
    print(f"VAPID_PUBLIC_KEY={publique}")
    print(f"VAPID_PRIVATE_KEY={privee}")
    print("VAPID_SUJET=mailto:vous@example.org")
