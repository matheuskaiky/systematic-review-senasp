"""Dicas de linha de comando nas páginas: no banco `vies`, cada comando sugerido termina com --banco vies, para rodar no mesmo
banco (D111); nos outros bancos, nada muda. Uma regra só, no domínio, usada pela linha de comando e pelo painel."""
import re
from pathlib import Path

import pytest

import main
from dominio import comandos as CMD
from test_painel import demo  # noqa: F401
from test_pagina_execucao_paga_nova import _entrar, _montar, _nunca_abre_o_data_real  # noqa: F401

RAIZ = Path(__file__).resolve().parent.parent
T = RAIZ / "painel" / "templates"
SUF = "{{ ctx.banco|sufixo_banco }}"

# (arquivo, texto exato do comando dentro do <code>, quantas vezes)
DICAS = [
    ("_literatura_secoes.html", "python main.py manual-modelo", 1),
    ("_literatura_secoes.html", "python main.py leitura-importar", 1),
    ("achados.html", "python main.py classificar --de &lt;run_id&gt; --ufs PI --limite 5", 1),
    ("artigos.html", "python main.py academico --termos T01 --paginas 1", 1),
    ("classificadores.html", "python main.py classificar --de &lt;run_id&gt; --ufs PI --limite 5", 1),
    ("classificadores.html", "python main.py classificar --de &lt;run_id_do_download&gt;", 1),
    ("execucoes.html", "python main.py exportar", 1),
    ("execucoes.html", "python main.py pipeline-uf --ufs PI --limite 5", 1),
    ("fila_vazia.html", "python main.py classificar --de &lt;run_id&gt; --ufs PI --limite 5", 1),
    ("literatura.html", "python main.py academico --termos T01 --paginas 1", 1),
    ("literatura.html", "python main.py manual-modelo", 1),
    ("triagem_escopo.html",
     'python main.py triar-escopo --fonte {{ "artigos" if fonte == "artigo" else "web" }} --amostra 40 --estimar', 1),
    ("triagem_vazia.html", "python main.py academico --termos T01 --paginas 1", 1),
    ("entrar.html", "python main.py usuario-admin --login &lt;login&gt; --nome &lt;nome&gt;{% if simulado %} --simulado{% endif %}", 1),
]


# ---------------------------------------------------------------- a regra
@pytest.mark.parametrize("banco, esperado", [
    ("vies", " --banco vies"), ("real", ""), ("demo", ""), ("simulado", ""), ("", ""), (None, ""), (5, ""), ("VIES", ""),
])
def test_sufixo_banco(banco, esperado):
    assert CMD.sufixo_banco(banco) == esperado


def test_a_linha_de_comando_usa_a_mesma_regra(monkeypatch):
    from types import SimpleNamespace
    monkeypatch.setattr(CMD, "sufixo_banco", lambda b: f"<{b}>")
    assert main._sufixo_banco(SimpleNamespace(banco="vies")) == "<vies>"
    assert main._sufixo_banco(SimpleNamespace()) == "<real>"


# ---------------------------------------------------------------- os modelos
@pytest.mark.parametrize("arquivo, comando, n", DICAS, ids=lambda v: str(v)[:45])
def test_cada_dica_termina_com_o_sufixo(arquivo, comando, n):
    s = (T / arquivo).read_text(encoding="utf-8")
    assert s.count("<code>" + comando + SUF + "</code>") == n
    assert s.count("<code>" + comando + "</code>") == 0


def test_o_atalho_antigo_do_entrar_saiu():
    assert '{% if ctx.banco == "vies" %} --banco vies{% endif %}' not in (T / "entrar.html").read_text(encoding="utf-8")


def test_nenhuma_dica_de_modelo_fica_sem_o_sufixo():
    faltam = []
    for arq in sorted(T.glob("*.html")):
        for m in re.finditer(r"<code>(python main\.py .*?)</code>", arq.read_text(encoding="utf-8"), re.S):
            if not m.group(1).endswith(SUF):
                faltam.append(f"{arq.name}: {m.group(1)[:50]}")
    assert faltam == []


# ---------------------------------------------------------------- nas páginas
def test_no_vies_a_pagina_mostra_o_banco(demo, tmp_path):  # noqa: F811
    cli, contas, ids, copia = _montar(demo, tmp_path, banco="vies")
    _entrar(cli, "chefe")
    t = cli.get("/execucoes").text
    assert "<code>python main.py exportar --banco vies</code>" in t


def test_fora_do_vies_nada_muda(demo, tmp_path):  # noqa: F811
    cli, contas, ids, copia = _montar(demo, tmp_path, banco="demo")
    _entrar(cli, "chefe")
    t = cli.get("/execucoes").text
    assert "<code>python main.py exportar</code>" in t and "--banco" not in t


# ---------------------------------------------------------------- a dica da triagem de escopo vazia (montada na rota)
def test_comando_estimar_da_triagem_termina_com_o_sufixo():
    s = (T / "triagem_escopo.html").read_text(encoding="utf-8")
    assert s.count('<pre class="comando">{{ comando_estimar }}' + SUF + "</pre>") == 1


@pytest.mark.parametrize("banco, sufixo", [("vies", " --banco vies"), ("demo", "")])
def test_triagem_de_escopo_vazia_mostra_o_comando_do_banco(demo, tmp_path, banco, sufixo):  # noqa: F811
    import sqlite3
    cli, contas, ids, copia = _montar(demo, tmp_path, banco=banco)
    c = sqlite3.connect(copia)
    try:
        c.execute("DELETE FROM triagem_escopo")
    except sqlite3.OperationalError:
        pass
    c.commit()
    c.close()
    _entrar(cli, "chefe")
    t = cli.get("/triagem-escopo").text
    esperado = ('<pre class="comando">python main.py triar-escopo --fonte artigos --amostra 60 --estratificar --estimar'
                + sufixo + "</pre>")
    assert esperado in t
