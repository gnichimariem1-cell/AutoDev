"""Interface et accessibilite des pages (standards GENIELab, partie 5) : controles sans IA du QA Frontend."""
from src.agent_qa.interface_pages import controler_interface
from src.agent_qa.qa import lancer_tests_frontend

PAGE = '<meta name="viewport" content="width=device-width, initial-scale=1"><h1>Mes réservations</h1>'
CSS_OK = (":root { --couleur-principale: #1f49c7; --fond: #ffffff; }\n"
          "button { color: var(--couleur-principale); transition: opacity .2s; }\n"
          "button:focus-visible { outline: 2px solid var(--couleur-principale); }\n"
          "@media (prefers-reduced-motion: reduce) { * { transition: none; } }\n")


def _ecrire(dossier, fichiers):
    for chemin, texte in fichiers.items():
        f = dossier / chemin
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(texte, encoding="utf-8")


def _par_nom(controles):
    return {c.nom: c for c in controles}


def test_pages_et_css_conformes(tmp_path):
    _ecrire(tmp_path, {"index.html": PAGE, "salles.html": PAGE, "css/style.css": CSS_OK})
    controles, erreurs, avertissements = controler_interface(str(tmp_path))
    assert all(c.resultat == "ok" for c in controles) and erreurs == [] and avertissements == []
    assert _par_nom(controles)["Balise viewport"].detail == '2 page(s), toutes avec <meta name="viewport">'


def test_viewport_absent_et_deux_h1_bloquent(tmp_path):
    _ecrire(tmp_path, {"index.html": "<h1>Accueil</h1>", "reservations.html": PAGE + "<h1>Encore</h1>"})
    controles, erreurs, _ = controler_interface(str(tmp_path))
    c = _par_nom(controles)
    assert c["Balise viewport"].resultat == "echec" and c["Balise viewport"].si_echec == "Frontend"
    assert c["Un titre h1 par page"].resultat == "echec"
    assert "reservations.html : 2 titre(s) <h1> (un seul attendu)" in erreurs
    assert any("index.html n'a pas de balise" in e for e in erreurs)


def test_css_signale_couleurs_focus_et_mouvement(tmp_path):
    _ecrire(tmp_path, {"index.html": PAGE,
                       "css/style.css": "/* #000 en commentaire */\nbody { color: #333; }\n"
                                        "a { background: rgb(0, 0, 0); }\nbutton:focus { outline: none; }\n"
                                        ".carte { animation: apparaitre 1s; }\n"})
    controles, erreurs, avertissements = controler_interface(str(tmp_path))
    c = _par_nom(controles)
    assert erreurs == []  # rien de bloquant
    assert c["Couleurs dans des variables"].detail == "css/style.css : 2 couleur(s) écrite(s) hors de :root"
    assert c["Focus visible"].resultat == "avertissement" and "ligne 4" in c["Focus visible"].detail
    assert c["Mouvement réduit"].resultat == "avertissement" and len(avertissements) == 3


def test_style_dans_la_page_lu_aussi(tmp_path):
    _ecrire(tmp_path, {"index.html": PAGE + "<style>p { color: #c00; }</style>"})
    controles, _, _ = controler_interface(str(tmp_path))
    couleurs = _par_nom(controles)["Couleurs dans des variables"]
    assert couleurs.detail == "index.html : 1 couleur(s) écrite(s) hors de :root"


def test_qa_frontend_bloque_une_page_sans_h1(tmp_path):
    _ecrire(tmp_path, {"index.html": '<meta name="viewport" content="width=device-width">'})
    rapport = lancer_tests_frontend(str(tmp_path))
    assert not rapport.succes and "index.html : 0 titre(s) <h1> (un seul attendu)" in rapport.erreurs
