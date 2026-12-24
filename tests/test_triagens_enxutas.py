"""A leitura das triagens da busca de viés traz do banco só as colunas que as páginas usam: a justificativa e os termos da
consulta, que são os textos longos da tabela, não viajam a cada página aberta."""
import re
import sqlite3

import pytest

from adaptadores.leitura_sqlite import LeituraPainelSQLite
from adaptadores.leitura_triagem_escopo import LeituraTriagemEscopo
from config import triagem_escopo as TE
from test_triagem_vies_painel import _cli, _ids, _linha, _triar, banco  # noqa: F401

VERSAO = TE.PROMPT_TRIAGEM_VIES_VERSAO
SEMPRE = {"id", "fonte", "item_id", "prompt_versao", "status_bruto", "confianca", "valido"}
NOVAS = ("tipo_fonte", "pais_escopo", "topicos", "eixo", "recorte")          # ausentes num banco antigo
PAGINAS = ("/", "/analises", "/observatorio", "/metodologia", "/literatura/prisma", "/literatura/referencias")


def _tudo(self, versao):
    """A leitura de antes, com todas as colunas: a referência para comparar as páginas."""
    if not versao or not self.tem_triagem_escopo():
        return {}
    linhas = self._consulta("""SELECT * FROM (
            SELECT te.*, ROW_NUMBER() OVER (PARTITION BY te.fonte, te.item_id ORDER BY te.criado_em DESC, te.id DESC) AS pos
            FROM triagem_escopo te WHERE te.fonte IN ('artigo', 'referencia') AND te.uf = '' AND (te.prompt_versao = ? OR (length(te.prompt_versao) = ? AND substr(te.prompt_versao, 1, ?) = ?))) x
        WHERE x.pos = 1""", (versao, len(versao) + 14, len(versao) + 2, versao + "+p"))
    return {(l["fonte"], l["item_id"]): l for l in linhas}


def _popular(banco):  # noqa: F811
    ref, art = _ids(banco)
    _triar(banco, [_linha("referencia", ref, topicos="antigo"), _linha("artigo", art, valido=False)])
    _triar(banco, [_linha("referencia", ref, recorte=next(iter(TE.RECORTES_VIES))),
                   _linha("artigo", art, justificativa="texto longo " * 500)])
    return ref, art


def _espiar(monkeypatch, classe):
    """As consultas feitas e as colunas que o banco devolveu em cada uma."""
    vistas, original = [], classe._consulta

    def consulta(self, sql, args=()):
        linhas = original(self, sql, args)
        vistas.append((" ".join(str(sql).split()), set(linhas[0]) if linhas else set()))
        return linhas
    monkeypatch.setattr(classe, "_consulta", consulta)
    return vistas


def _apagar_colunas(banco, colunas):  # noqa: F811
    con = sqlite3.connect(banco)
    for c in colunas:
        con.execute(f"ALTER TABLE triagem_escopo DROP COLUMN {c}")
    con.commit()
    con.close()


def test_so_as_colunas_usadas_vem_do_banco(banco, monkeypatch):  # noqa: F811
    ref, art = _popular(banco)
    vistas = _espiar(monkeypatch, LeituraPainelSQLite)
    t = LeituraPainelSQLite(banco).triagens_vies(VERSAO)
    assert set(t) == {("referencia", ref), ("artigo", art)}
    assert all(set(l) == SEMPRE | set(NOVAS) for l in t.values())
    lidas = set().union(*(colunas for _, colunas in vistas))
    assert not lidas & {"justificativa", "termos_consulta", "problemas", "run_id"}


@pytest.mark.parametrize("faltam", [(c,) for c in NOVAS] + [NOVAS])
def test_coluna_que_o_banco_antigo_nao_tem_fica_fora_da_linha(banco, faltam):  # noqa: F811
    ref, art = _popular(banco)
    _apagar_colunas(banco, faltam)
    t = LeituraPainelSQLite(banco).triagens_vies(VERSAO)
    assert set(t) == {("referencia", ref), ("artigo", art)}
    assert all(set(l) == (SEMPRE | set(NOVAS)) - set(faltam) for l in t.values())


def test_no_maximo_tres_consultas_com_qualquer_numero_de_triagens(banco, monkeypatch):  # noqa: F811
    ref, _ = _popular(banco)
    vistas = _espiar(monkeypatch, LeituraPainelSQLite)
    leitura = LeituraPainelSQLite(banco)
    leitura.triagens_vies(VERSAO)
    poucas = len(vistas)
    _triar(banco, [_linha("artigo", 100000 + i) for i in range(300)])
    vistas.clear()
    assert len(leitura.triagens_vies(VERSAO)) == 302
    assert len(vistas) == poucas <= 3


@pytest.mark.parametrize("versao", ["", None])
def test_sem_versao_nada_e_lido(banco, monkeypatch, versao):  # noqa: F811
    _popular(banco)
    vistas = _espiar(monkeypatch, LeituraPainelSQLite)
    assert LeituraPainelSQLite(banco).triagens_vies(versao) == {} and vistas == []


@pytest.mark.parametrize("pagina", PAGINAS)
def test_as_paginas_ficam_iguais(banco, tmp_path, monkeypatch, pagina):  # noqa: F811
    _popular(banco)
    limpar = lambda r: re.sub(r'(name="csrf" value=|nonce=)"[^"]*"', "", r.text)
    nova = _cli(banco, tmp_path).get(pagina)
    monkeypatch.setattr(LeituraTriagemEscopo, "triagens_vies", _tudo)
    antiga = _cli(banco, tmp_path).get(pagina)
    assert nova.status_code == antiga.status_code == 200 and limpar(nova) == limpar(antiga)


@pytest.mark.postgres
def test_postgres_traz_as_mesmas_colunas(banco, pg_url, monkeypatch):  # noqa: F811
    from adaptadores import migrador_postgres as M
    from adaptadores.leitura_postgres import LeituraPainelPostgres
    from adaptadores.postgres import importador as I
    from adaptadores.postgres.conexao import chaves_do_banco, criar_pool
    ref, art = _popular(banco)
    M.aplicar(pg_url)
    I.importar(banco, pg_url)
    pool = criar_pool(pg_url, maximo=2)
    try:
        vistas = _espiar(monkeypatch, LeituraPainelPostgres)
        t = LeituraPainelPostgres(pool, chaves_do_banco(pool)).triagens_vies(VERSAO)
        assert set(t) == {("referencia", ref), ("artigo", art)} and len(vistas) <= 3
        assert all(set(l) == SEMPRE | set(NOVAS) for l in t.values())
        assert not set().union(*(c for _, c in vistas)) & {"justificativa", "termos_consulta"}
    finally:
        pool.close()
