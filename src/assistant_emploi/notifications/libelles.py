"""Les libellés que partagent les notifications."""


def intitule_offre(score: float | None, titre: str, entreprise: str) -> str:
    """« 88 · Ingénieur data · Pixelia » : le score, l'intitulé et l'entreprise d'une Offre."""
    return f"{score or 0.0:.0f} · {titre} · {entreprise}"
