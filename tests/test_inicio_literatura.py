"""Inicio com o bloco Literatura (D204): os cinco indicadores da antiga Visao da literatura, a contagem de relevancia e os
botoes de triagem, obras e PRISMA, so no banco real, na secao "A pesquisa", logo depois da cobertura; os numeros sao os
mesmos da pagina /literatura (mesma leitura), so mudam de lugar."""
import re

import pytest
from fastapi.testclient import TestClient

from test_painel import _app, demo  # noqa: F401
from test_visao_geral_montador import ADMIN, ANONIMO, ART, LEITOR, TRIADOR, VG, _quem, _real, _secoes, _vies

LIT = "Artigos do Google Scholar e das buscas manuais do relatório, sem os ocultos pelo modelo."
REGRA = ("Regra automática", "Pontuação por regra fixa sobre título, resumo, autores e link; não é decisão humana nem do modelo.")
TEXTO = "Artigos do Google Scholar e das buscas manuais (IEEE, ACM, Scopus, SBC OpenLib), já sem duplicatas."
DEF_REL = "Ajuda para priorizar a triagem (não exclui nada): sinais de Brasil e de tema nos títulos, resumos, autores e links."
LITERATURA = {"n_artigos": 120, "n_multi": 31, "n_ocultos_llm": 0}
TRIAGEM = {"total": 70, "incluidos": 20, "excluidos": 15, "pendentes": 35, "ocultos_llm": 9}
RELEV = {"alta": 12, "media": 40, "baixa": 68}


def _lit(secoes):
    blocos = [b for x in secoes for b in x["blocos"] if b["id"] == "literatura"]
    assert len(blocos) == 1, "o bloco Literatura deve aparecer uma vez"
    return blocos[0]


def _dados(**k):
    d = _real(literatura=dict(LITERATURA), triagem=dict(TRIAGEM), relevancia_lit=dict(RELEV))
    d.update(k)
    return d


def _todos(metodo, caminho):
    return True


def _com(quem, pode=_todos):
    q = dict(quem)
    q["pode_rota"] = pode
    return q


# ---------------------------------------------------------------- lugar do bloco
@pytest.mark.parametrize("quem", [ANONIMO, LEITOR, TRIADOR, ADMIN], ids=["anonimo", "leitor", "triador", "admin"])
def test_bloco_na_secao_a_pesquisa_depois_da_cobertura(quem):
    s = VG.montar(_dados(), quem)
    assert _secoes(s)[0] == ("pesquisa", "A pesquisa", ["identificacao", "cobertura", "literatura"])


def test_sem_a_leitura_da_literatura_nao_ha_bloco():
    assert _secoes(VG.montar(_real(), LEITOR))[0] == ("pesquisa", "A pesquisa", ["identificacao", "cobertura"])


def test_banco_vies_nao_ganha_o_bloco():
    s = VG.montar(_vies(literatura=dict(LITERATURA), relevancia_lit=dict(RELEV)), LEITOR)
    assert "literatura" not in [b["id"] for x in s for b in x["blocos"]]


def test_sem_ver_painel_nada():
    assert VG.montar(_dados(), _quem("Visitante", set(), logado=False)) == []


# ---------------------------------------------------------------- conteúdo
def test_titulo_texto_e_classe():
    b = _lit(VG.montar(_dados(), LEITOR))
    assert (b["titulo"], b["classe"], b["texto"], b["aviso"], b["vazio"]) == ("Literatura", "C1", [TEXTO], None, None)


def _esp(iid, origem, rotulo, valor, den, universo, definicao):
    rot, val = {"coleta": ("Coleta", "Contagem do que a busca recuperou; não envolve julgamento."),
                "humana": ("Decisão humana", "Decisão registrada por uma pessoa."), "regra": REGRA}[origem]
    return {"id": iid, "rotulo": rotulo, "valor": valor, "denominador": den, "formato": "numero", "origem": origem,
            "origem_rotulo": rot, "validacao": val, "universo": universo, "definicao": definicao, "classe": "C1", "exige": ()}


def test_os_oito_indicadores_em_ordem():
    b = _lit(VG.montar(_dados(), ANONIMO))
    assert b["indicadores"] == [
        _esp("lit_artigos", "coleta", "Artigos únicos", 120, None, LIT,
             "Artigos distintos do Scholar e das buscas manuais, contados uma vez."),
        _esp("lit_multitermo", "coleta", "Achados por 2 ou mais termos ou bases", 31, None, LIT,
             "Cada termo do Scholar e cada base manual conta uma vez; é o mesmo critério do filtro “Mais de um termo” da lista de artigos."),
        _esp("lit_triados", "humana", "Triados (título e resumo)", 35, 70, ART,
             "Artigos com decisão humana de inclusão ou exclusão na triagem por título e resumo."),
        _esp("lit_incluidos", "humana", "Incluídos", 20, None, ART, "Artigos incluídos pela triagem humana por título e resumo."),
        _esp("lit_pendentes", "humana", "Pendentes", 35, None, ART, "Artigos exibidos na triagem que ainda não têm decisão de uma pessoa."),
        _esp("lit_rel_alta", "regra", "Relevância alta · Brasil + tema", 12, None, LIT, DEF_REL),
        _esp("lit_rel_media", "regra", "Relevância média · só um dos dois", 40, None, LIT, DEF_REL),
        _esp("lit_rel_baixa", "regra", "Relevância baixa", 68, None, LIT, DEF_REL),
    ]


def test_origem_regra_no_dicionario():
    assert VG.ORIGENS["regra"] == REGRA


@pytest.mark.parametrize("n, aviso", [
    (0, None),
    (1, "1 artigo excluído pelo modelo está oculto destas contagens (quarentena temporária: nada foi apagado e a decisão é sua)."),
    (1234, "1.234 artigos excluídos pelo modelo estão ocultos destas contagens (quarentena temporária: nada foi apagado e a decisão é sua)."),
])
def test_aviso_dos_ocultos_pelo_modelo(n, aviso):
    b = _lit(VG.montar(_dados(literatura=dict(LITERATURA, n_ocultos_llm=n)), LEITOR))
    assert b["aviso"] == aviso


def test_sem_artigos_so_o_texto_de_vazio():
    b = _lit(VG.montar(_dados(literatura={"n_artigos": 0, "n_multi": 0, "n_ocultos_llm": 0}), _com(LEITOR)))
    assert (b["indicadores"], b["acoes"], b["vazio"], b["texto"]) == ([], [], "Ainda não há artigos.", [TEXTO])


def test_sem_artigos_visiveis_mas_com_ocultos_mantem_o_aviso():
    b = _lit(VG.montar(_dados(literatura={"n_artigos": 0, "n_multi": 0, "n_ocultos_llm": 2}), LEITOR))
    assert b["vazio"] == "Ainda não há artigos." and b["aviso"].startswith("2 artigos excluídos pelo modelo")


# ---------------------------------------------------------------- botões
TRI = {"texto": "Continuar a triagem (35)", "href": "/literatura/triagem"}
OBRAS = {"texto": "Ver todos os artigos", "href": "/literatura/artigos"}
PRISMA = {"texto": "Fluxo PRISMA", "href": "/literatura/prisma"}


@pytest.mark.parametrize("pendentes, pode, esperado", [
    (35, lambda m, c: True, [TRI, OBRAS, PRISMA]),
    (0, lambda m, c: True, [OBRAS, PRISMA]),
    (35, lambda m, c: c != "/literatura/triagem", [OBRAS, PRISMA]),
    (35, lambda m, c: c not in ("/literatura/triagem", "/literatura/prisma"), [OBRAS]),
    (35, lambda m, c: c == "/literatura/prisma", [PRISMA]),
    (35, lambda m, c: False, []),
])
def test_botoes_por_pendencia_e_permissao(pendentes, pode, esperado):
    tri = dict(TRIAGEM, pendentes=pendentes)
    b = _lit(VG.montar(_dados(triagem=tri), _com(TRIADOR, pode)))
    assert b["acoes"] == esperado


def test_numero_grande_no_botao_formatado():
    b = _lit(VG.montar(_dados(triagem=dict(TRIAGEM, pendentes=12345)), _com(TRIADOR)))
    assert b["acoes"][0] == {"texto": "Continuar a triagem (12.345)", "href": "/literatura/triagem"}


def test_o_resto_do_inicio_nao_muda():
    """Com e sem a leitura da literatura, todas as outras secoes e blocos sao iguais (o bloco so se acrescenta)."""
    for quem in (ANONIMO, LEITOR, ADMIN):
        com = VG.montar(_dados(), quem)
        sem = VG.montar(_real(triagem=dict(TRIAGEM)), quem)
        tira = [dict(x, blocos=[b for b in x["blocos"] if b["id"] != "literatura"]) for x in com]
        assert tira == sem


# ---------------------------------------------------------------- leitura (ler_dados) e a página
RESUMO_LIT = {"n_artigos": 5, "n_multi": 2, "n_ocultos_llm": 1, "incluidos": 1, "excluidos": 1, "pendentes": 3}


class _Leitura:
    """Leitura falsa que conta as chamadas e devolve formas reais."""
    def __init__(self):
        self.chamadas = []

    def __getattr__(self, nome):
        def f(*a, **k):
            self.chamadas.append(nome)
            return {"resumo_literatura": dict(RESUMO_LIT), "contagem_relevancia": dict(RELEV),
                    "resumo_geral": {}, "contagem_revisao": {}, "analise_prontidao": [], "execucoes_recentes": [],
                    "ultima_coleta_concluida": None}.get(nome, [])
        return f


class _Ctx:
    banco = "real"
    ufs = ["SP"]


@pytest.mark.parametrize("quem", [None, ANONIMO, LEITOR, TRIADOR, ADMIN], ids=["sem_quem", "anonimo", "leitor", "triador", "admin"])
def test_ler_dados_do_banco_real_faz_uma_leitura_da_literatura_e_uma_da_relevancia(monkeypatch, quem):
    from painel import analises_blocos
    monkeypatch.setattr(analises_blocos, "bloco_prontidao", lambda x: {"cartoes": []})
    l = _Leitura()
    d = VG.ler_dados(l, _Ctx(), quem=quem)
    assert d["literatura"] == {"n_artigos": 5, "n_multi": 2, "n_ocultos_llm": 1}
    assert d["triagem"] == {"total": 5, "incluidos": 1, "excluidos": 1, "pendentes": 3, "ocultos_llm": 1}
    assert d["relevancia_lit"] == RELEV
    assert [l.chamadas.count(n) for n in ("resumo_literatura", "contagem_relevancia", "literatura", "contagem_triagem")] == [1, 1, 0, 0]


# ---------------------------------------------------------------- a leitura única no adaptador
def test_resumo_literatura_igual_as_regras_de_antes(demo):  # noqa: F811
    """Uma consulta so devolve os mesmos numeros que as consultas separadas de antes (mesma base e mesmas condicoes), e a
    pagina /literatura e a contagem da triagem passam a usa-la."""
    import sqlite3

    from adaptadores.leitura_sqlite import LeituraPainelSQLite
    banco, _ = demo
    l = LeituraPainelSQLite(banco)
    r = l.resumo_literatura()
    con = sqlite3.connect(banco)
    con.row_factory = sqlite3.Row
    base = l._BASE_ARTIGOS

    def um(sql):
        return con.execute(sql).fetchone()[0]
    esperado = {
        "n_artigos": um(f"SELECT COUNT(*) FROM ({base}) WHERE llm_oculto = 0"),
        "n_multi": um(f"SELECT COUNT(*) FROM ({base}) WHERE llm_oculto = 0 AND (n_termos + n_bases_manuais) >= 2"),
        "n_ocultos_llm": um(f"SELECT COALESCE(SUM(llm_oculto), 0) FROM ({base})"),
        "incluidos": um(f"SELECT COUNT(*) FROM ({base}) WHERE llm_oculto = 0 AND decisao = 'incluir'"),
        "excluidos": um(f"SELECT COUNT(*) FROM ({base}) WHERE llm_oculto = 0 AND decisao = 'excluir'"),
        "pendentes": um(f"SELECT COUNT(*) FROM ({base}) WHERE llm_oculto = 0 AND decisao = 'pendente'"),
    }
    con.close()
    assert dict(r) == esperado and esperado["n_artigos"] > 0 and esperado["n_multi"] > 0
    assert l.contagem_triagem() == {"total": esperado["n_artigos"], "incluidos": esperado["incluidos"],
                                    "excluidos": esperado["excluidos"], "pendentes": esperado["pendentes"],
                                    "ocultos_llm": esperado["n_ocultos_llm"]}
    lit = l.literatura()
    assert {k: lit[k] for k in ("n_artigos", "n_multi", "n_ocultos_llm")} == {k: esperado[k] for k in ("n_artigos", "n_multi", "n_ocultos_llm")}


def test_literatura_e_triagem_usam_a_leitura_unica(demo, monkeypatch):  # noqa: F811
    from adaptadores.leitura_sqlite import LeituraPainelSQLite
    banco, _ = demo
    l = LeituraPainelSQLite(banco)
    falso = {"n_artigos": 91, "n_multi": 92, "n_ocultos_llm": 93, "incluidos": 94, "excluidos": 95, "pendentes": 96}
    monkeypatch.setattr(LeituraPainelSQLite, "resumo_literatura", lambda self: dict(falso))
    assert l.contagem_triagem() == {"total": 91, "incluidos": 94, "excluidos": 95, "pendentes": 96, "ocultos_llm": 93}
    lit = l.literatura()
    assert (lit["n_artigos"], lit["n_multi"], lit["n_ocultos_llm"]) == (91, 92, 93)


def test_grade_de_quatro_por_linha_no_css():
    from pathlib import Path
    css = (Path(__file__).resolve().parent.parent / "painel" / "static" / "painel.css").read_text(encoding="utf-8")
    regra = "#vg-bloco-literatura .kpis { grid-template-columns: repeat(4, minmax(0, 1fr)); }"
    assert css.count(regra) == 1
    blocos = [b[:b.index("\n}")] for b in css.split("@media (min-width: 1100px) {")[1:]]
    proprio = [b for b in blocos if regra in b]
    assert len(proprio) == 1 and proprio[0].strip() == regra          # num @media próprio, sem mexer nos outros blocos


@pytest.fixture(scope="module")
def cliente(demo, tmp_path_factory):  # noqa: F811
    banco, raw = demo
    return TestClient(_app(banco, raw, tmp_path_factory.mktemp("inicio_lit"))[0])


def _kpis(html, ids):
    return {i: re.search(rf'id="vg-ind-{i}"><span class="kpi-valor">([^<]*)', html).group(1).strip() for i in ids}


def test_pagina_inicial_mostra_os_mesmos_numeros_da_pagina_literatura(cliente):
    h = cliente.get("/").text
    lit = cliente.get("/literatura").text
    assert h.index('id="vg-bloco-cobertura"') < h.index('id="vg-bloco-literatura"')
    k = _kpis(h, ["lit_artigos", "lit_multitermo", "lit_incluidos", "lit_pendentes"])
    valores = re.findall(r'<span class="kpi-valor">([^<]+)</span><span class="kpi-rotulo">([^<]+)</span>', lit)
    na_lit = {r: v.strip() for v, r in valores}
    assert k["lit_artigos"] == na_lit["Artigos únicos"]
    assert k["lit_multitermo"] == na_lit["Achados por 2 ou mais termos ou bases"]
    assert k["lit_incluidos"] == na_lit["Incluídos"] and k["lit_pendentes"] == na_lit["Pendentes"]
    rel = dict((n, v) for v, n in re.findall(r'<strong>([^<]+)</strong> <span class="selo rel-(alta|media|baixa)">', lit))
    r = _kpis(h, ["lit_rel_alta", "lit_rel_media", "lit_rel_baixa"])
    assert (r["lit_rel_alta"], r["lit_rel_media"], r["lit_rel_baixa"]) == (rel["alta"], rel["media"], rel["baixa"])


def test_pagina_inicial_com_o_titulo_e_os_botoes(cliente):
    h = cliente.get("/").text
    sec = re.search(r'<section class="cartao vg-bloco" id="vg-bloco-literatura".*?</section>', h, re.S).group(0)
    assert '<h3 id="t-vg-bloco-literatura">Literatura</h3>' in sec and TEXTO in sec
    assert '<a class="botao" href="/literatura/artigos">Ver todos os artigos</a>' in sec
    assert '<a class="botao" href="/literatura/prisma">Fluxo PRISMA</a>' in sec
    assert "Regra automática" in sec
