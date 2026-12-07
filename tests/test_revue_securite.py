"""Revue OWASP par Claude (src/agent_securite/revue_ia.py) : signalee, jamais bloquante."""
import json

from src.agent_securite import revue_ia, securite
from tests.sorties import USER_STORIES


def _backend(tmp_path):
    routes = tmp_path / "app" / "routers"
    routes.mkdir(parents=True)
    (routes / "experiences.py").write_text("def modifier(id, user):\n    exp = get(id)\n    exp.save()\n")
    (tmp_path / "app" / "main.py").write_text("app = FastAPI()\n")
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_x.py").write_text("def test(): pass\n")
    return str(tmp_path)


REPONSE = {"remarques": [
    {"categorie": "A01 · Contrôle d'accès", "confiance": "Forte", "user_story": "US1",
     "fichier": "app/routers/experiences.py", "ligne": 3, "probleme": "Pas de controle de l'auteur",
     "explication": "N'importe quel chercheur modifie.", "proposition": "Comparer auteur_id"},
    {"categorie": "A03 · Injection", "confiance": "faible", "fichier": "app/db/inventee.py", "ligne": 9,
     "probleme": "Fichier invente"}]}


def test_remarques_et_fichier_invente_ecarte(tmp_path, monkeypatch):
    monkeypatch.setenv("REVUE_SECURITE_IA", "1")
    vu = {}
    monkeypatch.setattr(revue_ia, "_demander_claude", lambda p: vu.setdefault("prompt", p) and json.dumps(REPONSE))
    controle, remarques = revue_ia.revue_owasp(_backend(tmp_path), USER_STORIES)
    assert [r.id for r in remarques] == ["R1"] and remarques[0].confiance == "forte"
    assert controle.resultat == "avertissement" and "1 remarque(s) écartée(s)" in controle.detail
    # les routes d'abord, numerotees ; jamais les tests
    assert vu["prompt"].index("app/routers/experiences.py") < vu["prompt"].index("app/main.py")
    assert "   3 | " in vu["prompt"] and "test_x" not in vu["prompt"] and "US1" in vu["prompt"]


def test_aucune_remarque_ok(tmp_path, monkeypatch):
    monkeypatch.setenv("REVUE_SECURITE_IA", "1")
    monkeypatch.setattr(revue_ia, "_demander_claude", lambda p: '```json\n{"remarques": []}\n```')
    controle, remarques = revue_ia.revue_owasp(_backend(tmp_path), USER_STORIES)
    assert controle.resultat == "ok" and remarques == [] and "aucune remarque" in controle.detail


def test_claude_illisible_ou_absent_non_verifie(tmp_path, monkeypatch):
    monkeypatch.setenv("REVUE_SECURITE_IA", "1")
    backend = _backend(tmp_path)
    monkeypatch.setattr(revue_ia, "_demander_claude", lambda p: "je ne sais pas")
    assert revue_ia.revue_owasp(backend)[0].resultat == "non verifie"

    def plante(p):
        raise RuntimeError("limite atteinte")
    monkeypatch.setattr(revue_ia, "_demander_claude", plante)
    assert revue_ia.revue_owasp(backend)[0].resultat == "non verifie"


def test_desactivee_aucun_appel(tmp_path, monkeypatch):
    monkeypatch.setenv("REVUE_SECURITE_IA", "0")
    monkeypatch.setattr(revue_ia, "_demander_claude", lambda p: (_ for _ in ()).throw(AssertionError("appel")))
    controle, _ = revue_ia.revue_owasp(_backend(tmp_path))
    assert controle.resultat == "non verifie" and "REVUE_SECURITE_IA=0" in controle.detail


def test_code_trop_long_relu_en_partie(tmp_path, monkeypatch):
    monkeypatch.setattr(revue_ia, "MAX_CARACTERES", 150)
    code, relus, tronque = revue_ia.code_a_relire(_backend(tmp_path))
    assert tronque and relus == ["app/routers/experiences.py"]


def test_revue_seulement_si_les_controles_sans_ia_passent(tmp_path, monkeypatch):
    appels = []
    monkeypatch.setattr(revue_ia, "revue_owasp", lambda d, us: appels.append(d) or (
        revue_ia.ControleQA(nom=revue_ia.NOM, resultat="ok"), []))
    monkeypatch.setattr(securite, "controler_securite_statique", lambda b, d: ([], {"Developer": ["x"]}, []))
    rapport = securite.controler_securite(str(tmp_path), str(tmp_path))
    assert appels == [] and rapport.controles[-1].detail == "faite quand les contrôles sans IA passent"
    monkeypatch.setattr(securite, "controler_securite_statique", lambda b, d: ([], {}, []))
    assert securite.controler_securite(str(tmp_path), str(tmp_path)).succes and appels


def test_remarques_signalees_jamais_bloquantes_et_affichees(tmp_path, monkeypatch):
    from src.agent_form import app
    remarque = revue_ia.RemarqueSecurite(id="R1", categorie="A01 · Contrôle d'accès", confiance="forte",
                                         fichier="app/routers/experiences.py", ligne=3, probleme="Pas de controle")
    monkeypatch.setattr(securite, "controler_securite_statique", lambda b, d: ([], {}, []))
    monkeypatch.setattr(revue_ia, "revue_owasp", lambda d, us: (
        revue_ia.ControleQA(nom=revue_ia.NOM, resultat="avertissement"), [remarque]))
    rapport = securite.controler_securite(str(tmp_path), str(tmp_path))
    assert rapport.succes and rapport.remarques == [remarque] and "Revue IA R1" in rapport.avertissements[0]
    html = app._cartes_remarques(rapport.remarques)
    assert "A01" in html and "ligne 3" in html and "Décision" not in html
    decidee = remarque.model_copy(update={"decision": "ignoree", "note_decision": "route publique voulue"})
    assert "Décision : ignorée — route publique voulue" in app._cartes_remarques([decidee])
