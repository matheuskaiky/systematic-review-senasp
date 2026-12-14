"""Vitrine pública preliminar da rsl: a regra pura de quais páginas abrem para quem não entrou e quando o interruptor vale."""
import pytest

from dominio import vitrine_rsl as V

TEXTO_AVISO = ("Resultados preliminares. Resultados produzidos por modelos de inteligência artificial não são considerados "
               "resultados validados da pesquisa sem confirmação humana.")


def test_o_texto_do_aviso_e_o_aprovado():
    assert V.AVISO_PRELIMINAR == TEXTO_AVISO


@pytest.mark.parametrize("valor, banco, esperado", [
    ("1", "vies", True),
    ("1", "real", False), ("1", "demo", False), ("1", "simulado", False), ("1", "", False), ("1", None, False),
    ("0", "vies", False), ("", "vies", False), (None, "vies", False), ("true", "vies", False), ("TRUE", "vies", False),
    (" 1", "vies", False), ("1 ", "vies", False), ("11", "vies", False), ("01", "vies", False), ("sim", "vies", False),
    (1, "vies", False), (True, "vies", False), (["1"], "vies", False), ({"1": 1}, "vies", False), (b"1", "vies", False),
    ("1", ["vies"], False), ("1", b"vies", False), ("1", "VIES", False),
])
def test_interruptor_so_vale_com_o_texto_1_e_o_banco_da_rsl(valor, banco, esperado):
    assert V.ativa(valor, banco) is esperado


LIBERADAS = [
    ("GET", "/"), ("HEAD", "/"), ("GET", "/sobre"), ("GET", "/metodologia"),
    ("GET", "/literatura"), ("GET", "/literatura/prisma"),
    ("GET", "/literatura/artigos"), ("GET", "/literatura/artigos/7"), ("HEAD", "/literatura/artigos/7"),
    ("GET", "/literatura/artigos/9223372036854775807"), ("GET", "/literatura/artigos/7/parecidas"),
    ("GET", "/literatura/buscar"), ("POST", "/literatura/buscar/sentido"), ("GET", "/literatura/referencias"), ("GET", "/literatura/referencias/web/12"),
    ("GET", "/observatorio"), ("GET", "/observatorio/obras"), ("GET", "/analises"),
]


@pytest.mark.parametrize("metodo, caminho", LIBERADAS)
def test_paginas_liberadas(metodo, caminho):
    assert V.decisao(metodo, caminho, []) == "liberada"


FECHADAS = [
    # exportações
    ("GET", "/literatura/referencias.xlsx"), ("GET", "/literatura/catalogo.xlsx"), ("GET", "/literatura/matriz.xlsx"),
    ("GET", "/execucoes/resultado.xlsx"), ("GET", "/achados/casos.xlsx"),
    # triagem, validação e qualidade do modelo
    ("GET", "/classificadores"), ("GET", "/validacao"), ("GET", "/validacao/3"), ("GET", "/triagem-escopo"),
    ("GET", "/literatura/triagem"), ("GET", "/literatura/matriz"), ("GET", "/literatura/matriz/celulas/1"),
    ("GET", "/revisao/achados"),
    # termos, execuções, custos, chamadas, contas
    ("GET", "/termos"), ("GET", "/termos/T01"), ("GET", "/termos/T01/apagar-resultados"),
    ("GET", "/execucoes"), ("GET", "/execucoes/R1"), ("GET", "/execucoes/comparar"), ("GET", "/chamadas"), ("GET", "/chamadas/1"),
    ("GET", "/chamadas/1/bruto"), ("GET", "/acompanhar"), ("GET", "/acompanhar/R1"), ("GET", "/execucoes-pagas/custos"),
    ("GET", "/nova-execucao"), ("GET", "/nova-execucao/"), ("GET", "/conta"), ("GET", "/estatisticas-usuarios"),
    ("GET", "/usuarios"), ("GET", "/grupos"), ("GET", "/auditoria"),
    # pesquisa estadual (não é da rsl)
    ("GET", "/estados"), ("GET", "/estados/PI"), ("GET", "/achados"), ("GET", "/achados/1"), ("GET", "/solucoes"),
    ("GET", "/buscar-texto"),
    ("GET", "/literatura/prisma.svg"), ("HEAD", "/literatura/prisma.svg"),   # download do diagrama: exportação, fora da vitrine
    ("GET", "/api/coletas"), ("POST", "/api/coletas"), ("TRACE", "/"), ("FOO", "/"), ("CONNECT", "/"),
    ("GET", "/analises;secao=ferramentas"), ("GET", "/analises;x"), ("GET", "/literatura\\artigos"), ("GET", "/analises%3Fsecao=panorama"),
    # o que escreve ou paga, qualquer verbo
    ("POST", "/termos/novo"), ("POST", "/"), ("POST", "/literatura/artigos/7"),
    ("PUT", "/"), ("DELETE", "/"), ("PATCH", "/literatura/artigos/7"), ("OPTIONS", "/"), ("get", "/"), ("", "/"),
    # forma do caminho
    ("GET", ""), ("GET", "literatura"), ("GET", "/Literatura"), ("GET", "/literatura/"), ("GET", "/literatura/artigos/"),
    ("GET", "/literatura/artigos/7/"), ("GET", "/literatura/artigos/0"), ("GET", "/literatura/artigos/07"),
    ("GET", "/literatura/artigos/-1"), ("GET", "/literatura/artigos/abc"), ("GET", "/literatura/artigos/7a"),
    ("GET", "/literatura/artigos/9223372036854775808"), ("GET", "/literatura/artigos/" + "9" * 5000),
    ("GET", "/literatura/artigos/7/parecidas/"), ("GET", "/literatura/artigos/7/outra"),
    ("GET", "/literatura/artigos/../../execucoes"), ("GET", "/literatura/artigos/7/../../../conta"),
    ("GET", "/literatura//artigos"), ("GET", "//literatura"), ("GET", "/literatura/referencias/web/"),
    ("GET", "/literatura/referencias/web/x"), ("GET", "/literatura/referencias/web/0"), ("GET", "/literatura/referencias/web/12/bruto"),
    ("GET", "/literatura/artigos/7\n"), ("GET", "/\n"), ("GET", "/literatura/artigos/７"),   # dígito de largura total
    ("GET", None), ("GET", 7), ("GET", b"/"), (None, "/"), (7, "/"),
]


@pytest.mark.parametrize("metodo, caminho", FECHADAS)
def test_paginas_fechadas(metodo, caminho):
    assert V.decisao(metodo, caminho, []) == "entrada"


@pytest.mark.parametrize("secoes, esperado", [
    ([], "liberada"),
    (["panorama"], "liberada"), (["tipos"], "liberada"), (["temas"], "liberada"), (["tempo"], "liberada"),
    (["consultas"], "liberada"), (["web"], "liberada"),
    (["ferramentas"], "entrada"), (["Ferramentas"], "entrada"), ([" ferramentas"], "entrada"), (["panorama", "ferramentas"], "entrada"),
    (["ferramentas", "panorama"], "entrada"), (["panorama", "panorama"], "entrada"), (["x"], "entrada"), ([""], "entrada"),
    (["adocao"], "entrada"), (["visao"], "entrada"), (["auditoria"], "entrada"), (["operacao"], "entrada"),
    (None, "entrada"), ("panorama", "entrada"), (("panorama",), "entrada"), ([None], "entrada"), ([1], "entrada"),
    (iter(["panorama"]), "entrada"), ({"panorama"}, "entrada"),
])
def test_secoes_da_pagina_analises(secoes, esperado):
    assert V.decisao("GET", "/analises", secoes) == esperado


@pytest.mark.parametrize("caminho", ["/", "/sobre", "/literatura/artigos", "/observatorio", "/literatura/buscar"])
def test_a_secao_so_vale_para_a_pagina_analises(caminho):
    assert V.decisao("GET", caminho, []) == "liberada"
    assert V.decisao("GET", caminho, ["ferramentas"]) == "liberada"      # o parâmetro é de outra rota: não decide nada aqui
    assert V.decisao("GET", caminho, ["qualquer"]) == "liberada"


def test_sem_o_terceiro_argumento_vale_lista_vazia():
    assert V.decisao("GET", "/analises") == "liberada"
    assert V.decisao("GET", "/execucoes") == "entrada"


def test_toda_pagina_liberada_exige_so_ver_painel():
    """A vitrine só abre rota que peça `ver_painel`, salvo o envio da busca por sentido, que recebe a permissão só no pedido."""
    from dominio import autenticacao as A
    for metodo, caminho in LIBERADAS:
        exemplo = caminho.replace("/7", "/{artigo_id}").replace("/12", "/{referencia_id}")
        regra = A.permissao_exigida(metodo if metodo != "HEAD" else "GET", caminho)
        esperada = "buscar_por_sentido" if (metodo, caminho) == ("POST", "/literatura/buscar/sentido") else "ver_painel"
        assert regra == esperada, (metodo, caminho, exemplo, regra)


def test_a_vitrine_nao_mexe_na_politica_de_divulgacao():
    from dominio import divulgacao as D
    assert D.ROTAS_PUBLICAS == frozenset({"/", "/sobre", "/literatura/prisma", "/metodologia", "/buscar-texto"})
    assert D.validar_nova({"publica": True, "preliminares": True}) == [D.PRELIMINARES]
