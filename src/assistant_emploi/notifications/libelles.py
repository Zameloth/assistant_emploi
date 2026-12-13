"""Les libellés que partagent les notifications."""


def intitule_offre(score: float | None, titre: str, entreprise: str) -> str:
    """« 88 · Ingénieur data · Pixelia » : le score, l'intitulé et l'entreprise d'une Offre (sans
    l'entreprise quand elle est inconnue : ni séparateur pendant)."""
    return " · ".join(p for p in (f"{score or 0.0:.0f}", titre, entreprise) if p)


def corps_alerte_aveugle(titre: str, entreprise: str) -> str:
    """« Ingénieur data · Pixelia » : le corps de la notification « Une Offre à labelliser »."""
    return " · ".join(p for p in (titre, entreprise) if p)


def corps_dossier_pret(intitule: str, entreprise: str) -> str:
    """« Ingénieur data chez Pixelia » : le corps de la notification « Dossier prêt à relire »."""
    return f"{intitule} chez {entreprise}" if entreprise else intitule
