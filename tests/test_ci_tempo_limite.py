"""O trabalho principal do CI tem tempo-limite folgado para a bateria inteira; os outros trabalhos mantêm os seus."""
import re
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
WF = (RAIZ / ".github" / "workflows" / "testes.yml").read_text(encoding="utf-8")


def _limites():
    """Nome de cada trabalho e o seu timeout-minutes, na ordem do arquivo."""
    return re.findall(r"^  ([a-z][a-z-]*):\n(?:    [^\n]*\n)*?    timeout-minutes: (\d+)\n", WF, re.M)


def test_tempo_limite_de_cada_trabalho():
    assert _limites() == [("testes", "90"), ("testes-postgres", "20"), ("imagem", "30"), ("imagem-cloudrun", "30")]


def test_so_a_linha_do_tempo_limite_mudou_no_trabalho_principal():
    bloco = WF.split("\n  testes-postgres:\n")[0]
    assert "    runs-on: ubuntu-24.04\n    timeout-minutes: 90\n    steps:\n" in bloco
    assert bloco.count("timeout-minutes") == 1
