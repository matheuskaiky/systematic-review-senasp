"""Consultas livres de ponta a ponta no painel do `vies`: o campo da página Nova execução paga passa pelo contrato real da
linha de comando (`parametros_coleta.comando_equivalente`), e a prévia mostra o comando equivalente com aspas, que volta aos
mesmos argumentos quando colado no terminal."""
import html
import re
import shlex
from types import SimpleNamespace

from test_painel import demo  # noqa: F401
from test_pagina_execucao_paga_nova import _conceder, _entrar, _montar, _nunca_abre_o_data_real  # noqa: F401


def test_campo_contrato_e_comando(demo, tmp_path):  # noqa: F811
    cli, contas, ids, _ = _montar(demo, tmp_path, estimar=lambda a: SimpleNamespace(chamadas_maximas=2, ja_feitas=0,
                                                                                    custo_maximo_usd=0.02))
    _conceder(contas, ids["maria"])
    gid = next(g["grupo_id"] for g in contas.grupos() if g["nome"] == "Executa")
    contas.definir_permissoes(gid, {"ver_painel", "ver_custos", "usar_consultas_livres"})
    _entrar(cli, "maria")
    csrf = re.search(r'name="csrf" value="([^"]+)"', cli.get("/conta").text).group(1)
    r = cli.post("/execucoes-pagas/nova", data={"csrf": csrf, "comando": "academico",
                                                "consultas_livres": '  policia preditiva \n\n"reconhecimento facial" site:gov.br'},
                 follow_redirects=False)
    assert r.status_code == 200, r.text[:400]
    comando = html.unescape(re.search(r'<code id="comando-equivalente">(.*?)</code>', r.text, re.S).group(1))
    args = shlex.split(comando)
    i = args.index("--consultas-livres")
    assert args[i + 1:i + 3] == ["policia preditiva", '"reconhecimento facial" site:gov.br']   # o contrato limpa as pontas


def test_consulta_repetida_e_recusada_pelo_contrato(demo, tmp_path):  # noqa: F811
    cli, contas, ids, _ = _montar(demo, tmp_path, estimar=lambda a: SimpleNamespace(chamadas_maximas=2, ja_feitas=0,
                                                                                    custo_maximo_usd=0.02))
    _conceder(contas, ids["maria"])
    gid = next(g["grupo_id"] for g in contas.grupos() if g["nome"] == "Executa")
    contas.definir_permissoes(gid, {"ver_painel", "ver_custos", "usar_consultas_livres"})
    _entrar(cli, "maria")
    csrf = re.search(r'name="csrf" value="([^"]+)"', cli.get("/conta").text).group(1)
    r = cli.post("/execucoes-pagas/nova", data={"csrf": csrf, "comando": "academico",
                                                "consultas_livres": "Polícia Preditiva\npolicia   preditiva"},
                 follow_redirects=False)
    assert r.status_code == 400
    assert "--consultas-livres: consulta repetida: policia   preditiva" in html.unescape(r.text)
