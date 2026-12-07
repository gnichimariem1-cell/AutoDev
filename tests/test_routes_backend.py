"""Routes et configuration du backend (standards GENIELab, partie 3) : controles sans IA du QA Backend."""
from src.agent_qa.routes_backend import controler_routes, est_fichier_de_routes


def _ecrire(dossier, fichiers):
    for chemin, texte in fichiers.items():
        f = dossier / chemin
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(texte, encoding="utf-8")


ROUTE_PROPRE = ("from fastapi import Depends\nfrom app.core.db import get_db\nfrom app.reservations import service\n\n"
                "def creer(donnees, db=Depends(get_db)):\n    return service.reserver(db, donnees)\n")


def test_backend_propre_tout_ok(tmp_path):
    _ecrire(tmp_path, {"app/reservations/routes.py": ROUTE_PROPRE,
                       "app/reservations/service.py": "def reserver(db, d):\n    db.add(d)\n    db.commit()\n",
                       "app/core/config.py": "import os\nDUREE_MAX = int(os.getenv('DUREE_MAX', '120'))\n"})
    controles, erreurs, avertissements = controler_routes(str(tmp_path))
    assert [c.resultat for c in controles] == ["ok", "ok", "ok"] and erreurs == [] and avertissements == []
    assert controles[0].detail == "1 fichier(s) de routes, aucune requête à la base"


def test_requete_a_la_base_dans_une_route_bloque(tmp_path):
    _ecrire(tmp_path, {"app/reservations/routes.py": ROUTE_PROPRE + "\ndef lister(db=Depends(get_db)):\n"
                                                                    "    return db.query(Reservation).all()\n"})
    controles, erreurs, _ = controler_routes(str(tmp_path))
    assert controles[0].nom == "Routes sans accès direct à la base" and controles[0].resultat == "echec"
    assert controles[0].si_echec == "Developer"
    assert "app/reservations/routes.py ligne 9 : db.query(...) : à déplacer dans app/reservations/service.py" \
        in controles[0].detail
    assert len(erreurs) == 1


def test_connexion_creee_dans_une_route_bloque(tmp_path):
    _ecrire(tmp_path, {"app/routes/salles.py": "from app.database import SessionLocal\n\n"
                                               "def lister():\n    db = SessionLocal()\n    return []\n"})
    controles, erreurs, _ = controler_routes(str(tmp_path))
    assert controles[1].nom == "Connexion injectée" and controles[1].resultat == "echec"
    assert "SessionLocal() : utiliser Depends(get_db)" in erreurs[0]


def test_configuration_hors_de_core_signalee(tmp_path):
    _ecrire(tmp_path, {"app/reservations/service.py": "import os\nLIMITE = os.getenv('DUREE_MAX')\n",
                       "app/config.py": "import os\nCLE = os.environ.get('CLE')\n",
                       "tests/test_x.py": "import os\nos.getenv('X')\n"})
    controles, erreurs, avertissements = controler_routes(str(tmp_path))
    assert controles[2].resultat == "avertissement" and controles[2].si_echec == "" and erreurs == []
    assert avertissements == ["Configuration hors de app/core/ : app/reservations/service.py ligne 2 lit os.getenv : "
                              "passer par app/core/config.py"]


def test_fichiers_de_routes_reconnus(tmp_path):
    assert est_fichier_de_routes(tmp_path / "app/reservations/routes.py")
    assert est_fichier_de_routes(tmp_path / "app/routers/salles.py")
    assert not est_fichier_de_routes(tmp_path / "app/reservations/service.py")
