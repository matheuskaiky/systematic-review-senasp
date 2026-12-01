"""PRISMA, os numeros primeiro: entre o titulo e o fluxo so uma linha de apoio (ate 40 palavras); o cartao "Sobre este fluxo" vira um
details fechado "Como ler este fluxo" depois do fluxo; o nome da view sai de cada caixa e a legenda diz uma vez de onde vem os numeros
(com o nome da view so para quem ve detalhes tecnicos); as origens que sao metodo ficam; os estados sem numero ficam em texto mutado."""
import re
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).parent))
from test_painel import _app, demo  # noqa: E402,F401
from test_prisma_vies import INTRO, INTRO_REAL, _main  # noqa: E402
from test_analises_vies import _cli  # noqa: E402
from test_triagem_vies import construir_vies  # noqa: E402
from test_textos_sem_detalhes_tecnicos import _cliente  # noqa: E402

RAIZ = Path(__file__).resolve().parent.parent
SUB_REAL = ('<p class="sub">Cada número vem direto do banco de pesquisa. As contagens das buscas manuais são as que você informou no '
            'CSV; o que ainda não foi informado aparece como “não informado”, nunca como zero inventado.</p>')
SUB_VIES = ('<p class="sub">Os números vêm do banco de pesquisa; cada caixa diz o que conta e de qual origem. O que não se aplica a '
            'esta pesquisa aparece escrito assim, nunca como zero.</p>')
COMO_LER = '<details class="cartao como-ler-prisma"><summary>Como ler este fluxo</summary>\n'
LEGENDA = '<p class="legenda-prisma">Origem dos números: banco de pesquisa.</p>'
LEGENDA_TEC = '<p class="legenda-prisma">Origem dos números: banco de pesquisa (view v_prisma).</p>'
CABECA = '<section class="cartao" aria-label="Sobre este fluxo">\n'
PARAS_REAL = INTRO_REAL[len(CABECA):-len("\n</section>")]
MODELO = "<br><small>triagem de escopo do modelo, só com confiança alta; decisão humana sempre vence"


@pytest.fixture
def real(demo, tmp_path):  # noqa: F811
    db, raw = demo
    return _main(TestClient(_app(db, raw, tmp_path, nome="real")[0]).get("/literatura/prisma").text)


@pytest.fixture
def vies(tmp_path):
    construir_vies(tmp_path / "busca.db", tmp_path / "raw")
    r = _cli(tmp_path / "busca.db", tmp_path).get("/literatura/prisma")
    assert r.status_code == 200
    return _main(r.text)


def _palavras_antes_do_fluxo(main):
    """Palavras visiveis entre o titulo e o fluxo, fora os avisos condicionais (divulgacao, buscas manuais), que ficam acima do fluxo."""
    trecho = main[main.index("</h1>") + len("</h1>"):main.index('<div class="prisma">')]
    trecho = re.sub(r'<div class="aviso[^"]*" role="status">.*?</div>', " ", trecho, flags=re.S)
    return len(re.sub(r"<[^>]+>", " ", trecho).split())


@pytest.mark.parametrize("qual, sub", [("real", SUB_REAL), ("vies", SUB_VIES)])
def test_so_a_linha_de_apoio_entre_o_titulo_e_o_fluxo(request, qual, sub):
    main = request.getfixturevalue(qual)
    assert "<h1>Fluxo PRISMA</h1>\n" + sub + "\n" in main
    assert _palavras_antes_do_fluxo(main) <= 40
    assert 'aria-label="Sobre este fluxo"' not in main


@pytest.mark.parametrize("qual, paras", [("real", PARAS_REAL), ("vies", "\n".join(INTRO))])
def test_como_ler_este_fluxo_fechado_depois_do_fluxo(request, qual, paras):
    main = request.getfixturevalue(qual)
    bloco = COMO_LER + paras + "\n</details>"
    assert main.count(bloco) == 1
    assert main.index('<div class="prisma">') < main.index('<p class="legenda-prisma">') < main.index(bloco) < main.index("<p><small>Removidos")


def test_legenda_com_a_view_so_para_quem_ve_detalhes_tecnicos(tmp_path, demo, real):  # noqa: F811
    assert real.count(LEGENDA_TEC) == 1                                     # painel sem login: ve detalhes tecnicos
    com = _main(_cliente(tmp_path / "c", demo, "com_detalhes", base="demo").get("/literatura/prisma").text)
    sem = _main(_cliente(tmp_path / "s", demo, "sem_detalhes", base="demo").get("/literatura/prisma").text)
    assert com.count(LEGENDA_TEC) == 1 and LEGENDA not in com
    assert sem.count(LEGENDA) == 1 and "v_prisma" not in sem


def test_caixas_do_estudo_real_sem_a_view_e_com_as_origens_de_metodo(real):
    assert "origem:" not in real and "<code>v_prisma</code>" not in real
    assert real.count("<br><small>contagem informada por você</small>") == 3
    assert real.count(MODELO) == 1


def test_caixas_do_vies_sem_a_view_e_com_as_origens_de_metodo(vies):
    smalls = re.findall(r"<small>(.*?)</small>", vies, re.S)
    assert smalls and [s for s in smalls if "v_prisma" in s] == []
    for origem in ("origem: chamadas da busca na web", "origem: referências da web e artigos do Scholar",
                   "origem: referências da web, as mesmas da Visão Geral"):
        assert origem in vies, origem
    assert vies.count(MODELO) == 1
    assert vies.count(LEGENDA_TEC) + vies.count(LEGENDA) == 1


def test_estado_sem_numero_em_texto_mutado():
    css = " ".join((RAIZ / "painel" / "static" / "painel.css").read_text(encoding="utf-8").split())
    m = re.search(r"\.num-prisma \.nd \{([^}]*)\}", css)
    assert m and "color: var(--texto-mutado)" in m.group(1) and "font-weight: 500" in m.group(1) and "--alerta" not in m.group(1)
