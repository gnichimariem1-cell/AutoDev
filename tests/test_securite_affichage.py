"""Carte Securite claire : verte quand toutes les remarques sont decidees, bilan de la revue."""
from src.agent_form import app
from src.common.schemas import ControleQA, RapportSecurite, RemarqueSecurite


def _r(rid, decision="", note=""):
    return RemarqueSecurite(id=rid, categorie="A01", confiance="moyenne", fichier="app/x.py", ligne=1,
                            probleme="p", decision=decision, note_decision=note)


def _resultat(*remarques, avertissements=()):
    rapport = RapportSecurite(succes=True, remarques=list(remarques),
                              avertissements=[f"Revue IA {r.id}" for r in remarques] + list(avertissements),
                              controles=[ControleQA(nom="Secrets dans tout le projet", resultat="ok"),
                                         ControleQA(nom="Revue OWASP Top 10 (IA)", resultat="avertissement",
                                                    detail="33 fichier(s) relu(s) · 1 appel à l'IA · 4 remarque(s) à décider")])
    return {"id_run": "", "rapport_securite": rapport, "rapport_validation_docker": None, "tentative_securite": 2}


def _etat_securite(resultat):
    return next((e, d) for libelle, e, d in app.etats_des_etapes(resultat) if libelle == "Sécurité")


def test_toutes_decidees_carte_verte_et_bilan():
    resultat = _resultat(_r("R1", "ignoree", "x"), _r("R2", "envoyee", "choisie par toi, corrigée avant l'Agent E2E"),
                         _r("R3", "ignoree", "y"), _r("R4", "ignoree", "z"))
    assert _etat_securite(resultat)[0] == "ok"
    assert app._resume_etape("Sécurité", resultat) == (
        "1 contrôle(s) réussi(s) · revue de Claude : 4 remarque(s) (1 corrigée(s), 3 ignorée(s)) · corrigé en 2 essais")
    html = app.vue_run(dict(resultat, succes=True))
    assert "toutes décidées" in html and "relance les Tests E2E" not in html  # verifie dans ce run
    assert "4 remarque(s) (1 corrigée(s), 3 ignorée(s))" in html and "4 remarque(s) à décider" not in html
    assert "⚠ avertissement" not in html  # la revue est traitee : plus d'avertissement


def test_reste_a_decider_ou_avertissement_sans_ia_attention():
    assert _etat_securite(_resultat(_r("R1"), _r("R2", "ignoree", "x")))[0] == "attention"
    assert _etat_securite(_resultat(avertissements=["Docker : image python:latest sans version fixe"]))[0] == "attention"
    assert _etat_securite(_resultat())[0] == "ok"


def test_envoi_par_bouton_apres_le_run_rappelle_les_tests_e2e():
    html = app.vue_run(dict(_resultat(_r("R1", "envoyee", "tests 249/249 ✓")), succes=True))
    assert "relance les Tests E2E" in html
