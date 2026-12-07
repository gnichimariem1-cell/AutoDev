"""Taille des fichiers (standards GENIELab, partie 1) : controle sans IA du QA Backend et du QA Frontend."""
from src.agent_qa.qa import lancer_tests_frontend
from src.agent_qa.taille_fichiers import (MAX_LIGNES, compter_lignes, controler_taille_backend,
                                          controler_taille_frontend)


def _ecrire(chemin, n_lignes, fin="\n"):
    chemin.parent.mkdir(parents=True, exist_ok=True)
    chemin.write_text("x = 1\n" * (n_lignes - 1) + "x = 1" + fin, encoding="utf-8")


def test_compter_lignes_comme_le_standard(tmp_path):
    vide, avec_fin, sans_fin = tmp_path / "a.py", tmp_path / "b.py", tmp_path / "c.py"
    vide.write_text("", encoding="utf-8")
    _ecrire(avec_fin, 3)
    _ecrire(sans_fin, 3, fin="")
    assert (compter_lignes(vide), compter_lignes(avec_fin), compter_lignes(sans_fin)) == (0, 3, 3)


def test_backend_fichier_trop_long_bloque_et_part_au_developer(tmp_path):
    _ecrire(tmp_path / "app/routes/reservations.py", MAX_LIGNES + 112)
    _ecrire(tmp_path / "app/main.py", MAX_LIGNES)
    controles, bloquants, avertissements = controler_taille_backend(str(tmp_path))
    taille = controles[0]
    assert taille.nom == "Taille des fichiers" and taille.resultat == "echec" and taille.si_echec == "Developer"
    assert "app/routes/reservations.py : 612 lignes (500 au plus)" in taille.detail
    assert len(bloquants) == 1 and "Decoupe-le par responsabilite" in bloquants[0]
    assert avertissements == []


def test_backend_tests_trop_longs_seulement_signales(tmp_path):
    _ecrire(tmp_path / "app/main.py", 10)
    _ecrire(tmp_path / "tests/test_reservations.py", MAX_LIGNES + 40)
    controles, bloquants, avertissements = controler_taille_backend(str(tmp_path))
    assert controles[0].resultat == "ok" and bloquants == []
    assert controles[1].nom == "Taille des fichiers de tests" and controles[1].resultat == "avertissement"
    assert controles[1].si_echec == "" and "Test Agent" in avertissements[0]


def test_fichiers_generes_non_comptes(tmp_path):
    _ecrire(tmp_path / "js/vendor.min.js", MAX_LIGNES + 1)
    _ecrire(tmp_path / "node_modules/lib/index.js", MAX_LIGNES + 1)
    _ecrire(tmp_path / "js/app.js", 312)
    controle, erreurs = controler_taille_frontend(str(tmp_path))
    assert controle.resultat == "ok" and erreurs == []
    assert "le plus long : js/app.js, 312 lignes" in controle.detail


def test_qa_frontend_bloque_une_page_trop_longue(tmp_path):
    (tmp_path / "index.html").write_text("<html><body><h1>Salles</h1></body></html>\n", encoding="utf-8")
    _ecrire(tmp_path / "css/style.css", MAX_LIGNES + 1)
    rapport = lancer_tests_frontend(str(tmp_path))
    assert not rapport.succes
    assert any(c.nom == "Taille des fichiers" and c.resultat == "echec" for c in rapport.controles)
    assert any("css/style.css fait 501 lignes" in e for e in rapport.erreurs)
