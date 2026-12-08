"""Appels a l'API du frontend (standards GENIELab, partie 4) : controles sans IA du QA Frontend."""
from src.agent_qa.appels_api import controler_appels_api
from src.agent_qa.qa import lancer_tests_frontend

CLIENT = "const API_URL = 'http://localhost:8000';\nexport function appeler(c) { return fetch(API_URL + c); }\n"


def _ecrire(dossier, fichiers):
    for chemin, texte in fichiers.items():
        f = dossier / chemin
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(texte, encoding="utf-8")


def test_appels_regroupes_dans_js_api(tmp_path):
    _ecrire(tmp_path, {"js/api/client.js": CLIENT,
                       "js/api/salles.js": "export const lister = () => fetch('/salles');\n",
                       "js/pages/salles.js": "// fetch() se fait dans js/api/\n"
                                             "import { lister } from '../api/salles.js';\n"})
    controles, erreurs, avertissements = controler_appels_api(str(tmp_path))
    assert [c.resultat for c in controles] == ["ok", "ok"] and erreurs == [] and avertissements == []
    assert controles[0].detail == "2 appel(s), tous dans js/api/"


def test_fetch_dans_une_page_bloque(tmp_path):
    _ecrire(tmp_path, {"js/api/client.js": CLIENT,
                       "js/pages/salles.js": "const a = 1;\nconst b = 2;\nconst r = await fetch('/salles');\n"})
    controles, erreurs, _ = controler_appels_api(str(tmp_path))
    assert controles[0].nom == "Appels à l'API regroupés" and controles[0].resultat == "echec"
    assert controles[0].si_echec == "Frontend"
    assert "js/pages/salles.js ligne 3 : appel à l'API à déplacer dans js/api/" in controles[0].detail
    assert "1 appel(s) déjà dans js/api/" in controles[0].detail and len(erreurs) == 1


def test_axios_et_xmlhttprequest_comptes(tmp_path):
    _ecrire(tmp_path, {"js/app.js": "axios.get('/a');\nconst x = new XMLHttpRequest();\n"})
    _, erreurs, _ = controler_appels_api(str(tmp_path))
    assert len(erreurs) == 2


def test_adresse_de_l_api_en_double_signalee(tmp_path):
    _ecrire(tmp_path, {"js/api/client.js": CLIENT,
                       "js/pages/salles.js": "const API_URL = 'http://localhost:8000';\n"})
    controles, erreurs, avertissements = controler_appels_api(str(tmp_path))
    assert controles[1].resultat == "avertissement" and controles[1].si_echec == "" and erreurs == []
    assert "http://localhost:8000 écrite dans 2 fichiers : js/api/client.js, js/pages/salles.js" in controles[1].detail
    assert any("API_URL défini dans 2 fichiers" in a for a in avertissements)


def test_qa_frontend_bloque_un_fetch_hors_de_js_api(tmp_path):
    _ecrire(tmp_path, {"index.html": "<html><body><h1>Salles</h1><script src='js/app.js'></script></body></html>\n",
                       "js/app.js": "fetch('/salles');\n"})
    rapport = lancer_tests_frontend(str(tmp_path))
    assert not rapport.succes
    assert any("Appel a l'API hors de js/api/" in e for e in rapport.erreurs)


def test_un_fichier_api_js_unique_convient(tmp_path):
    _ecrire(tmp_path, {"js/api.js": "export const lister = () => fetch('/salles');\n"})
    controles, erreurs, _ = controler_appels_api(str(tmp_path))
    assert controles[0].resultat == "ok" and erreurs == []
