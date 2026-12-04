"""Faire evoluer un projet deja genere : « Demander une modification ».

Depuis « Runs existants », sur un run termine, on ecrit ce qui doit changer. Un nouveau
run (« <projet> · modification N ») repart du CODE, des user stories, de l'architecture,
du plan de test et des scenarios E2E de ce run. Le run d'origine reste intact.
- Le Product Owner ne fait que mettre a jour les user stories (ajoutees, modifiees,
  supprimees) ; le run s'arrete pour faire approuver ces changements.
- Ensuite chaque agent recoit les changements et MODIFIE l'existant au lieu de tout
  refaire ; le Test Agent et l'Agent E2E ajoutent des tests sans retirer les anciens,
  qui verifient que rien n'est casse.
"""
import re

from src.common.schemas import BesoinUtilisateur, SortiePO, UserStory

STATUTS = ("ajoutee", "modifiee", "supprimee", "inchangee")
LIBELLES = {"ajoutee": "ajoutée", "modifiee": "modifiée", "supprimee": "supprimée", "inchangee": "inchangée"}
# Ce qui est refait apres l'approbation, pour l'annoncer dans l'interface (etape, explication, appel a l'IA)
ETAPES_REFAITES = [
    ("Product Owner", "ajoute ou modifie seulement les user stories touchées", True),
    ("Architect", "met à jour l'architecture actuelle", True),
    ("Test Agent", "écrit les tests des user stories touchées ; les tests existants sont gardés", True),
    ("Developer", "modifie le code existant, sans le réécrire", True),
    ("QA Backend", "relance TOUS les tests : les anciens vérifient que rien n'est cassé", False),
    ("Frontend", "modifie seulement les pages touchées", True),
    ("QA Frontend · Docker", "comme d'habitude", False),
    ("Agent E2E", "ajoute les scénarios des user stories touchées, garde les autres", True),
    ("Tests E2E", "joue tous les scénarios, anciens et nouveaux", False),
]


def _texte(us: UserStory) -> str:
    criteres = "".join(f"\n  - {c}" for c in us.criteres_acceptation)
    return f"{us.titre} ({us.priorite}) : {us.description}{criteres}"


def comparer_user_stories(avant: SortiePO, apres: SortiePO) -> list[dict]:
    """Chaque user story avec son statut (ajoutee, modifiee, supprimee, inchangee),
    dans l'ordre des nouvelles user stories puis des supprimees."""
    anciennes = {us.id: us for us in avant.user_stories}
    nouvelles = {us.id: us for us in apres.user_stories}
    changements = []
    for us in apres.user_stories:
        ancienne = anciennes.get(us.id)
        if ancienne is None:
            statut = "ajoutee"
        elif ancienne.model_dump() == us.model_dump():
            statut = "inchangee"
        else:
            statut = "modifiee"
        changements.append({"id": us.id, "titre": us.titre, "statut": statut,
                            "avant": _texte(ancienne) if statut == "modifiee" else "", "apres": _texte(us)})
    for us in avant.user_stories:
        if us.id not in nouvelles:
            changements.append({"id": us.id, "titre": us.titre, "statut": "supprimee",
                                "avant": _texte(us), "apres": ""})
    return changements


def compter(changements: list[dict]) -> dict:
    return {s: sum(1 for c in changements if c["statut"] == s) for s in STATUTS}


def resume(changements: list[dict]) -> str:
    """« 1 ajoutée · 1 modifiée · 14 inchangées »."""
    nombres = compter(changements)
    return " · ".join(f"{n} {LIBELLES[s]}{'s' if n > 1 else ''}" for s, n in nombres.items() if n)


def ecarts(changement: dict) -> tuple[list[str], list[str]]:
    """Lignes retirees et lignes ajoutees d'une user story modifiee (titre et description sur
    la premiere ligne, puis un critere par ligne) : seulement ce qui change."""
    avant = [l.strip() for l in changement.get("avant", "").splitlines() if l.strip()]
    apres = [l.strip() for l in changement.get("apres", "").splitlines() if l.strip()]
    return [l for l in avant if l not in apres], [l for l in apres if l not in avant]


def en_bref(changement: dict) -> str:
    """« 1 critère ajouté », « description changée · 2 critères retirés », « basse · 7 critères »."""
    lignes = [l.strip() for l in (changement.get("apres") or changement.get("avant", "")).splitlines() if l.strip()]
    if changement["statut"] in ("ajoutee", "supprimee"):
        priorite = re.search(r"\((haute|moyenne|basse)\)", lignes[0]) if lignes else None
        criteres = sum(1 for l in lignes[1:] if l.startswith("- "))
        return " · ".join(filter(None, [priorite.group(1) if priorite else "", f"{criteres} critère(s)"]))
    retirees, ajoutees = ecarts(changement)
    morceaux = []
    if any(not l.startswith("- ") for l in retirees + ajoutees):
        morceaux.append("titre ou description changés")
    for nombre, quoi in ((sum(1 for l in ajoutees if l.startswith("- ")), "ajouté"),
                         (sum(1 for l in retirees if l.startswith("- ")), "retiré")):
        if nombre:
            morceaux.append(f"{nombre} critère{'s' if nombre > 1 else ''} {quoi}{'s' if nombre > 1 else ''}")
    return " · ".join(morceaux) or "reformulée"


def ids_touches(changements: list[dict]) -> list[str]:
    return [c["id"] for c in changements if c["statut"] != "inchangee"]


def bloc_modification(etat: dict, dossier: str = "") -> str:
    """Consigne ajoutee aux agents d'un run de modification (vide pour un run normal)."""
    besoin = etat.get("besoin")
    changements = etat.get("changements_us") or []
    if not getattr(besoin, "modification_de", "") or not changements:
        return ""
    lignes = []
    for c in changements:
        if c["statut"] == "ajoutee":
            lignes.append(f"- {c['id']} AJOUTEE : {c['apres']}")
        elif c["statut"] == "modifiee":
            lignes.append(f"- {c['id']} MODIFIEE.\n  Avant : {c['avant']}\n  Maintenant : {c['apres']}")
        elif c["statut"] == "supprimee":
            lignes.append(f"- {c['id']} SUPPRIMEE (a retirer de l'application) : {c['avant']}")
    ou = f" dans {dossier}/" if dossier else ""
    return f"""MODIFICATION D'UN PROJET EXISTANT. L'application existe deja et fonctionne : son travail{ou}
est deja fait (fichiers presents). Demande de modification : « {besoin.demande_modification} »
Changements des user stories :
{chr(10).join(lignes)}
Regles : modifie SEULEMENT ce qu'il faut pour ces changements. Ne reecris pas, ne renomme pas et
ne supprime pas ce qui marche deja ; garde les routes, les champs et les pages existants a l'identique
sauf si un changement ci-dessus l'exige. Les autres user stories ne changent pas.

"""


def besoin_de_modification(besoin_source: BesoinUtilisateur, id_source: str, demande: str,
                           numero: int) -> BesoinUtilisateur:
    """La demande du run de modification : celle du run d'origine, plus la modification.
    La relecture est toujours demandee : on approuve les changements avant le code."""
    return besoin_source.model_copy(update={
        "modification_de": id_source, "demande_modification": demande.strip(), "numero_modification": numero,
        "relire_user_stories": True, "ordre_tests": "avant", "experience_de": "", "demande_verifiee": True,
    })


def numero_suivant(id_source: str, runs: list[dict]) -> int:
    """1 pour la premiere modification d'un run, puis 2, 3..."""
    return 1 + sum(1 for r in runs if r.get("modification_de") == id_source)


def fusionner_cas(anciens: list, nouveaux: list, touches: list[str]) -> list:
    """Plan de test ou scenarios E2E du run de modification : les anciens cas des user stories
    non touchees, puis ceux ecrits pour les user stories touchees."""
    gardes = [c for c in anciens if getattr(c, "user_story", "") not in touches]
    ids = {c.id for c in gardes}
    resultat = list(gardes)
    for c in nouveaux:
        if c.id in ids:  # numero deja pris par un ancien cas garde : on le distingue
            c = c.model_copy(update={"id": f"{c.id}-m"})
        ids.add(c.id)
        resultat.append(c)
    return resultat
