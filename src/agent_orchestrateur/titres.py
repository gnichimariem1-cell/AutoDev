"""Titre affiche d'un run, dans la file d'attente, l'historique et « Run en cours »."""
from src.common.schemas import BesoinUtilisateur

# Runs de l'ancienne experience sur l'ordre des tests (supprimee) : leur titre reste lisible
ANCIENS_MODES = {
    "avant": "A · tests avant le code",
    "apres": "B · tests après le code",
    "sans": "C · sans Test Agent",
}


def titre_affiche(besoin: BesoinUtilisateur) -> str:
    """« Labo IA · modification 2 » pour une demande de modification, sinon le titre."""
    if getattr(besoin, "experience_de", ""):
        return f"{besoin.titre_projet} · {ANCIENS_MODES.get(besoin.ordre_tests, besoin.ordre_tests)}"
    if getattr(besoin, "modification_de", ""):
        return f"{besoin.titre_projet} · modification {besoin.numero_modification or 1}"
    return besoin.titre_projet
