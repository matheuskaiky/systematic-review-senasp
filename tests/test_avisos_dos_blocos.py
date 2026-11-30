"""Avisos dos blocos de analise em tres niveis: atencao (ambar) para o que protege a leitura dos numeros (dados sem verificacao humana,
verificacao parcial, rotulos do modelo, triagem automatica sem conferencia), nota permanente (texto, sem caixa) para as ressalvas de
metodo que valem sempre (sugestao que nada aplica, cobertura relativa, limite do teste de simulacao) e informacao (cinza) para o resto,
os estados vazios. O nivel e um argumento explicito de `_bloco`."""
import ast
import re
import sys
from pathlib import Path

import jinja2
import pytest

sys.path.insert(0, str(Path(__file__).parent))

RAIZ = Path(__file__).resolve().parent.parent
MODULOS = ["analises_blocos.py", "analises_blocos_ruido.py", "analises_blocos_cobertura.py", "analises_blocos_vies.py"]

# trecho do codigo do argumento `aviso=` -> nivel esperado; o que nao casa com nenhum trecho e informacao
ATENCAO = ("AVISO_NAO_VERIFICADO", "AVISO_VERIFICACAO_PARCIAL", "AVISO_MODELO", "Nenhum achado está confirmado", "O modelo excluiu")
NOTA = ("AVISO_SUGESTAO", "AVISO_RELATIVO", "Este teste ordena e descarta candidatas")


def _chamadas():
    """Toda chamada de _bloco/_BLOCO/b._bloco com `aviso=` fora dos atalhos `_vazio` (que repassam o aviso de estado vazio)."""
    saida = []
    for nome in MODULOS:
        fonte = (RAIZ / "painel" / nome).read_text(encoding="utf-8")
        arvore = ast.parse(fonte)
        for func in ast.walk(arvore):
            if not isinstance(func, ast.FunctionDef) or func.name == "_vazio":
                continue
            for no in ast.walk(func):
                if not isinstance(no, ast.Call):
                    continue
                alvo = no.func.attr if isinstance(no.func, ast.Attribute) else getattr(no.func, "id", "")
                if alvo not in ("_bloco", "_BLOCO"):
                    continue
                kws = {k.arg: k.value for k in no.keywords}
                if "aviso" not in kws:
                    continue
                trecho = ast.get_source_segment(fonte, kws["aviso"])
                nivel = ast.get_source_segment(fonte, kws["aviso_nivel"]) if "aviso_nivel" in kws else None
                saida.append((nome, no.lineno, trecho, nivel))
    return saida


def _esperado(nome, trecho):
    if any(t in trecho for t in ATENCAO) or (nome == "analises_blocos.py" and trecho == "aviso"):
        return '"atencao"'
    if any(t in trecho for t in NOTA):
        return '"nota"'
    return None


def test_ha_chamadas_dos_tres_niveis():
    niveis = [_esperado(n, t) for n, _, t, _ in _chamadas()]
    assert niveis.count('"atencao"') >= 11 and niveis.count('"nota"') >= 15 and niveis.count(None) >= 15


@pytest.mark.parametrize("nome, linha, trecho, nivel", _chamadas(), ids=lambda v: str(v)[:40])
def test_cada_aviso_com_o_seu_nivel(nome, linha, trecho, nivel):
    assert nivel == _esperado(nome, trecho), (nome, linha, trecho)


def test_bloco_guarda_o_nivel():
    from painel import analises_blocos as b
    assert b._bloco("x", "t", aviso="a").get("aviso_nivel") == "info"
    assert b._bloco("x", "t", aviso="a", aviso_nivel="atencao").get("aviso_nivel") == "atencao"
    assert b._bloco("x", "t", aviso="a", aviso_nivel="nota").get("aviso_nivel") == "nota"
    with pytest.raises(ValueError):
        b._bloco("x", "t", aviso="a", aviso_nivel="outro")




@pytest.mark.parametrize("nivel, esperado", [
    ("atencao", '<p class="aviso aviso-forte" role="status">Texto &lt;b&gt;</p>'),
    ("info", '<p class="aviso" role="status">Texto &lt;b&gt;</p>'),
    ("nota", '<p class="an-nota">Texto &lt;b&gt;</p>'),
])
def test_template_desenha_cada_nivel(nivel, esperado):
    modelo = (RAIZ / "painel" / "templates" / "_blocos_analise.html").read_text(encoding="utf-8")
    linha = next(l for l in modelo.splitlines() if "bl.aviso" in l)
    html = jinja2.Environment(autoescape=True).from_string(linha).render(bl={"aviso": "Texto <b>", "aviso_nivel": nivel})
    assert html.strip() == esperado


def test_sem_aviso_nada():
    modelo = (RAIZ / "painel" / "templates" / "_blocos_analise.html").read_text(encoding="utf-8")
    linha = next(l for l in modelo.splitlines() if "bl.aviso" in l)
    assert jinja2.Environment(autoescape=True).from_string(linha).render(bl={"aviso": None, "aviso_nivel": "atencao"}).strip() == ""


def test_regra_da_nota():
    css = " ".join((RAIZ / "painel" / "static" / "analises.css").read_text(encoding="utf-8").split())
    m = re.search(r"\.an-nota \{([^}]*)\}", css)
    assert m and "font-size: var(--fs-sm)" in m.group(1) and "color: var(--texto-mutado)" in m.group(1)
    assert "background" not in m.group(1) and "border" not in m.group(1)
