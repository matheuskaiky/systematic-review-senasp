"""Triagem feita com prompt alterado (versão "<base>+p<12 caracteres>") conta como a da versão base nas leituras do painel: a
triagem mais recente de cada item vale, seja do prompt padrão ou de um alterado, e o cartão do artigo reconhece a ficha do viés."""
import re

import pytest

from adaptadores.leitura_sqlite import LeituraPainelSQLite
from config import triagem_escopo as TE
from dominio import prompt_execucao as PE
from test_triagem_vies_painel import _cli, _ids, _linha, _triar, banco  # noqa: F401

BASE = TE.PROMPT_TRIAGEM_VIES_VERSAO
SUF = "+p0123456789ab"


class Texto(str):
    """Subclasse de str: versao_base a devolve como veio, sem olhar o conteúdo."""


# ---------- domínio: versao_base ----------
@pytest.mark.parametrize("valor, esperado", [
    ("v2+p0123456789ab", "v2"),
    ("v2", "v2"),
    ("vies-v3+pffffffffffff", "vies-v3"),
    ("v2+p0123456789abc", "v2+p0123456789abc"),          # 13 caracteres depois de +p: não é o sufixo
    ("v2+p0123456789a", "v2+p0123456789a"),              # 11 caracteres
    ("+p0123456789ab", "+p0123456789ab"),                # sem base: fica como está
    ("v2+q0123456789ab", "v2+q0123456789ab"),
    ("a+p0123456789ab+p0123456789ab", "a+p0123456789ab"),  # tira só o último sufixo
    ("v2+pABCDEF012345", "v2"),                          # a regra olha só a forma: +p e 12 caracteres quaisquer
    ("v2+pzzzzzzzzzzzz", "v2"),                          # nem precisam ser hexadecimais
    ("a+p0123456789ab", "a"),                            # a menor forma válida: 15 caracteres
    (Texto("v2+p0123456789ab"), Texto("v2+p0123456789ab")),  # só str exato: subclasse volta como veio
    ("", ""),
    (None, None),
    (5, 5),
    (["v2"], ["v2"]),
])
def test_versao_base(valor, esperado):
    r = PE.versao_base(valor)
    assert r == esperado and type(r) is type(esperado)


def test_versao_base_desfaz_versao_efetiva():
    sha = PE.sha256_texto("qualquer texto")
    assert PE.versao_base(PE.versao_efetiva(BASE, sha)) == BASE


# ---------- leitura: triagens_vies ----------
def test_triagem_com_prompt_alterado_entra_e_a_mais_recente_vale(banco):  # noqa: F811
    ref, art = _ids(banco)
    _triar(banco, [_linha("referencia", ref, topicos="padrão antigo"), _linha("artigo", art, topicos="padrão antigo")])
    _triar(banco, [_linha("referencia", ref, topicos="alterado")], versao=BASE + SUF)
    t = LeituraPainelSQLite(banco).triagens_vies(BASE)
    assert t[("referencia", ref)]["topicos"] == "alterado"
    assert t[("referencia", ref)]["prompt_versao"] == BASE + SUF
    assert t[("artigo", art)]["topicos"] == "padrão antigo"
    _triar(banco, [_linha("referencia", ref, topicos="padrão novo")])
    assert LeituraPainelSQLite(banco).triagens_vies(BASE)[("referencia", ref)]["topicos"] == "padrão novo"


@pytest.mark.parametrize("versao", [BASE + "x", BASE + "+p0123", BASE + "+p0123456789abc", "x" + BASE + SUF, "v1" + SUF,
                                    BASE + "+q0123456789ab"])
def test_outras_versoes_nao_entram(banco, versao):  # noqa: F811
    ref, _art = _ids(banco)
    _triar(banco, [_linha("referencia", ref, topicos="outra")], versao=versao)
    assert LeituraPainelSQLite(banco).triagens_vies(BASE) == {}


def test_sufixo_nao_hexadecimal_tambem_entra(banco):  # noqa: F811
    ref, _art = _ids(banco)
    _triar(banco, [_linha("referencia", ref, topicos="z")], versao=BASE + "+pzzzzzzzzzzzz")
    assert LeituraPainelSQLite(banco).triagens_vies(BASE)[("referencia", ref)]["topicos"] == "z"


def test_versao_vazia_continua_sem_nada(banco):  # noqa: F811
    ref, _art = _ids(banco)
    _triar(banco, [_linha("referencia", ref)], versao=BASE + SUF)
    assert LeituraPainelSQLite(banco).triagens_vies("") == {}


def test_postgres_igual_ao_sqlite_com_prompt_alterado(banco, tmp_path, pg_url):  # noqa: F811
    from adaptadores import migrador_postgres as M
    from adaptadores.leitura_postgres import LeituraPainelPostgres
    from adaptadores.postgres import importador as I
    from adaptadores.postgres.conexao import chaves_do_banco, criar_pool
    ref, art = _ids(banco)
    _triar(banco, [_linha("referencia", ref, topicos="padrão"), _linha("artigo", art, topicos="padrão")])
    _triar(banco, [_linha("referencia", ref, topicos="alterado")], versao=BASE + SUF)
    _triar(banco, [_linha("artigo", art, topicos="z")], versao=BASE + "+pzzzzzzzzzzzz")
    _triar(banco, [_linha("artigo", art, topicos="curta")], versao=BASE + "+p0123")              # mais recentes, mas fora
    _triar(banco, [_linha("artigo", art, topicos="marcador errado")], versao=BASE + "+q0123456789ab")
    M.aplicar(pg_url)
    I.importar(banco, pg_url)
    pool = criar_pool(pg_url, maximo=2)
    try:
        sq, pg = LeituraPainelSQLite(banco), LeituraPainelPostgres(pool, chaves_do_banco(pool))

        def plano(d):
            return {k: {c: v for c, v in dict(l).items() if c not in ("id", "criado_em")} for k, l in d.items()}
        assert plano(pg.triagens_vies(BASE)) == plano(sq.triagens_vies(BASE))
        assert pg.triagens_vies(BASE)[("referencia", ref)]["topicos"] == "alterado"
        assert pg.triagens_vies(BASE)[("artigo", art)]["topicos"] == "z"
    finally:
        pool.close()


# ---------- tela Referências (a visão geral e a amostra da validação leem o mesmo triagens_vies) ----------
def test_tela_referencias_mostra_a_triagem_feita_com_prompt_alterado(banco, tmp_path):  # noqa: F811
    ref, _art = _ids(banco)
    _triar(banco, [_linha("referencia", ref, topicos="Tema do prompt alterado")], versao=BASE + SUF)
    html = _cli(banco, tmp_path).get("/literatura/referencias").text
    linha = re.search(rf'<tr><td><a href="/literatura/referencias/web/{ref}">W-{ref}</a></td>.*?</tr>', html, re.S).group(0)
    assert "<td>Tema do prompt alterado</td>" in linha


# ---------- cartão do artigo ----------
@pytest.mark.parametrize("versao", [BASE + SUF, "v1" + SUF])
def test_cartao_do_artigo_reconhece_a_ficha_do_vies_com_prompt_alterado(banco, tmp_path, versao):  # noqa: F811
    _, art = _ids(banco)
    _triar(banco, [_linha("artigo", art, tipo_fonte="Artigo científico")], versao=versao)
    html = _cli(banco, tmp_path).get(f"/literatura/artigos/{art}").text
    assert "<dt>Tipo de fonte</dt><dd>Artigo científico</dd>" in html and "Termo gerador" not in html
    assert f"prompt {versao}" in html


def test_cartao_de_versao_desconhecida_com_sufixo_continua_o_antigo(banco, tmp_path):  # noqa: F811
    _, art = _ids(banco)
    _triar(banco, [_linha("artigo", art, tipo_fonte="Artigo científico")], versao="v9" + SUF)
    html = _cli(banco, tmp_path).get(f"/literatura/artigos/{art}").text
    assert "<dt>Tipo de fonte</dt>" not in html
