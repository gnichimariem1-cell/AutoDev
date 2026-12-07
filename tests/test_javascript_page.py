"""Le JavaScript de la page (HEAD_AUTODEV) doit etre valide : une seule erreur de syntaxe
casse tous les boutons de son bloc (remarques de securite, user stories, file, points d'arret)."""
import re
import shutil
import subprocess

import pytest

from src.agent_form import app


@pytest.mark.skipif(not shutil.which("node"), reason="Node absent")
def test_scripts_de_la_page_valides(tmp_path):
    blocs = re.findall(r"<script>(.*?)</script>", app.HEAD_AUTODEV, re.S)
    assert blocs
    for i, bloc in enumerate(blocs):
        fichier = tmp_path / f"bloc{i}.js"
        fichier.write_text(bloc, encoding="utf-8")
        resultat = subprocess.run(["node", "--check", str(fichier)], capture_output=True, text=True)
        assert resultat.returncode == 0, resultat.stderr


def test_aucun_retour_a_la_ligne_dans_une_chaine_js():
    """Sans Node : une chaine entre apostrophes ne doit jamais etre coupee par un retour a la ligne."""
    for bloc in re.findall(r"<script>(.*?)</script>", app.HEAD_AUTODEV, re.S):
        for ligne in bloc.splitlines():
            code = ligne.split("//")[0]
            assert code.count("'") % 2 == 0, f"chaine coupee : {ligne.strip()[:80]}"
