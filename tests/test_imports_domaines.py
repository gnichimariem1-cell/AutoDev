"""Imports du backend (standards GENIELab, partie 2) : cycles et frontieres entre domaines, sans IA."""
from src.agent_qa.imports_domaines import controler_imports


def _ecrire(dossier, fichiers):
    for chemin, texte in fichiers.items():
        f = dossier / chemin
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(texte, encoding="utf-8")


def _domaines(dossier, extra=None):
    fichiers = {"app/__init__.py": "", "app/main.py": "from app.reservations import routes\n",
                "app/core/db.py": "", "app/utilisateurs/__init__.py": "", "app/reservations/__init__.py": "",
                "app/utilisateurs/service.py": "def trouver_utilisateur(i):\n    return i\n",
                "app/utilisateurs/models.py": "", "app/utilisateurs/schemas.py": "",
                "app/reservations/service.py": "from app.utilisateurs.service import trouver_utilisateur\n",
                "app/reservations/routes.py": "from app.reservations import service\nfrom app.core import db\n",
                "app/reservations/models.py": ""}
    fichiers.update(extra or {})
    _ecrire(dossier, fichiers)


def test_architecture_propre_tout_ok(tmp_path):
    _domaines(tmp_path)
    controles, erreurs = controler_imports(str(tmp_path))
    assert [c.resultat for c in controles] == ["ok", "ok"] and erreurs == []
    assert controles[1].detail == "2 domaines, chacun passe par le contrat des autres"


def test_import_circulaire_bloque_et_montre_le_cercle(tmp_path):
    _domaines(tmp_path, {"app/utilisateurs/service.py": "from app.reservations.service import reserver\n"})
    controles, erreurs = controler_imports(str(tmp_path))
    assert controles[0].nom == "Imports circulaires" and controles[0].resultat == "echec"
    assert controles[0].si_echec == "Developer"
    assert "app/reservations/service.py → app/utilisateurs/service.py → app/reservations/service.py" \
        in controles[0].detail or "app/utilisateurs/service.py → app/reservations/service.py → " \
        "app/utilisateurs/service.py" in controles[0].detail
    assert len([e for e in erreurs if e.startswith("Import circulaire")]) == 1


def test_frontiere_franchie_bloque(tmp_path):
    _domaines(tmp_path, {"app/reservations/routes.py": "from app.utilisateurs.models import Utilisateur\n"})
    controles, erreurs = controler_imports(str(tmp_path))
    assert controles[1].nom == "Frontières entre domaines" and controles[1].resultat == "echec"
    assert "app/reservations/routes.py importe app.utilisateurs.models (prive)" in erreurs[0]
    assert "passe par app/utilisateurs/service.py" in erreurs[0]


def test_imports_relatifs_et_schemas_autorises(tmp_path):
    _domaines(tmp_path, {"app/reservations/routes.py": "from . import service\nfrom ..utilisateurs import schemas\n",
                         "app/reservations/service.py": "from .models import *\n"})
    controles, erreurs = controler_imports(str(tmp_path))
    assert erreurs == [] and controles[1].resultat == "ok"


def test_import_relatif_vers_un_fichier_prive_detecte(tmp_path):
    _domaines(tmp_path, {"app/reservations/routes.py": "from ..utilisateurs import models\n"})
    _, erreurs = controler_imports(str(tmp_path))
    assert any("importe app.utilisateurs.models (prive)" in e for e in erreurs)


def test_projet_sans_domaines_rien_a_verifier(tmp_path):
    _ecrire(tmp_path, {"app/main.py": "from app import models\n", "app/models.py": "",
                       "tests/test_main.py": "from app.main import *\n"})
    controles, erreurs = controler_imports(str(tmp_path))
    assert controles[1].resultat == "ok" and controles[1].detail == "pas de dossiers par domaine : rien à vérifier"
    assert erreurs == []
