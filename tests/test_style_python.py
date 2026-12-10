"""Style, commentaires et erreurs du code Python (standards GENIELab, parties 8 a 10), avec ruff."""
import shutil
from unittest.mock import patch

import pytest

from src.agent_qa.style_python import controler_style

pytestmark = pytest.mark.skipif(shutil.which("ruff") is None, reason="ruff absent de cet environnement")

PROPRE = '''"""Service des reservations."""
import logging

import requests

JOURNAL = logging.getLogger(__name__)


def calculer_total(prix: float) -> float:
    """Renvoie le prix avec la taxe."""
    return prix * 1.15


def prevenir(adresse: str) -> None:
    """Envoie une notification."""
    try:
        requests.post(adresse, timeout=10)
    except requests.RequestException:
        JOURNAL.exception("notification impossible")
'''

FAUTIF = '''import requests


def calculTotal(prix):
    try:
        return prix * 1.15
    except:
        pass
    # total = calculTotal(2)
    # TODO corriger le calcul
    print(prix)
    requests.post("http://exemple.org")
'''


def _par_nom(controles):
    return {c.nom: c for c in controles}


def _ecrire(dossier, fichiers):
    for chemin, texte in fichiers.items():
        f = dossier / chemin
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(texte, encoding="utf-8")


def test_code_propre_tout_ok(tmp_path):
    _ecrire(tmp_path, {"app/service.py": PROPRE})
    controles, bloquants, avertissements = controler_style(str(tmp_path))
    assert [c.resultat for c in controles] == ["ok", "ok", "ok", "ok"]
    assert bloquants == [] and avertissements == []


def test_code_fautif_bloque_les_erreurs_cachees_et_signale_le_reste(tmp_path):
    _ecrire(tmp_path, {"app/service.py": FAUTIF})
    controles, bloquants, avertissements = controler_style(str(tmp_path))
    c = _par_nom(controles)
    assert c["Erreurs cachées"].resultat == "echec" and c["Erreurs cachées"].si_echec == "Developer"
    assert any("(E722)" in b for b in bloquants) and any("(S113)" in b for b in bloquants)
    assert c["Style Python (PEP 8)"].resultat == "avertissement" and "nommage : 1" in c["Style Python (PEP 8)"].detail
    assert c["Commentaires"].resultat == "avertissement" and "code commenté : 1" in c["Commentaires"].detail
    assert c["print en production"].resultat == "avertissement"
    assert all(not a.startswith("Erreur cachee") for a in avertissements)


def test_les_tests_ne_sont_pas_analyses(tmp_path):
    _ecrire(tmp_path, {"app/service.py": PROPRE, "tests/test_x.py": FAUTIF})
    controles, bloquants, _ = controler_style(str(tmp_path))
    assert bloquants == [] and all(c.resultat == "ok" for c in controles)


def test_ruff_absent_non_verifie(tmp_path):
    with patch("src.agent_qa.style_python.shutil.which", return_value=None):
        controles, bloquants, _ = controler_style(str(tmp_path))
    assert [c.resultat for c in controles] == ["non verifie"] * 4 and bloquants == []
