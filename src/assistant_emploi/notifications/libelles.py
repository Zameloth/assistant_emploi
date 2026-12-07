"""Les libellés que partagent les notifications."""


def intitule_offre(score: float | None, titre: str, entreprise: str) -> str:
    """« 88 · Ingénieur data · Pixelia » : le score, l'intitulé et l'entreprise d'une Offre ;
    sans score (Offre d'alerte à l'aveugle), « Ingénieur data · Pixelia »."""
    if score is None:
        return f"{titre} · {entreprise}"
    return f"{score:.0f} · {titre} · {entreprise}"
