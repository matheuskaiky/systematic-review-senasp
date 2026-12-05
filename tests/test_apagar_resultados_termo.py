"""Apagar os resultados de um termo do `vies` (D201 (2) e (5), D211): saem as ligações do termo (e das consultas livres
promovidas a ele) a cada artigo e referência; um item só sai do banco quando nada mais o prende: outra busca (outro termo,
base manual), decisão humana ou dado obtido por chamada paga. Chamadas e brutos ficam. A remoção é definitiva, confere a
assinatura da prévia e fica registrada com cada ligação removida."""
import hashlib
import json
import re
import sqlite3

import pytest

from adaptadores.repositorio_sqlite import RepositorioSQLite
from dominio import cadastro_termos as CT
from dominio.modelos import Termo

AGORA = "2026-12-05T12:00:00+00:00"
DEPOIS = "2026-12-05T12:30:00+00:00"
INICIAIS = {"A": (Termo("LA1", "inteligência artificial", "pt", "conjunto_A"),
                  Termo("LA2", "policiamento preditivo", "pt", "conjunto_A"))}
M_MUDOU = "Os resultados do termo mudaram desde a prévia; gere uma nova prévia."

HUMANAS_ARTIGO = ["triagem", "triagem_revisoes", "leitura_referencias", "matriz_celulas", "validacao_vies", "sugestoes"]
PAGAS_ARTIGO = ["embeddings", "artigo_metadados", "artigo_documentos", "triagem_escopo"]


FIXOS = {
    "matriz_celulas": {"estado": "ia"},
    "embeddings": {"texto_sha256": "0" * 64, "dimensao": 3},
    "artigo_metadados": {"fonte": "crossref"},
    "artigo_documentos": {"formato": "pdf", "origem": "envio"},
    "sugestoes": {"alvo_tipo": "artigo"},
    "validacao_vies": {"fonte": "artigo"},
}


def _minima(conn, tabela, **valores):
    """Insere uma linha mínima válida: preenche as colunas NOT NULL sem padrão com valores do tipo."""
    cols = conn.execute(f"PRAGMA table_info({tabela})").fetchall()
    dados = dict(FIXOS.get(tabela, {}))                                          # valores que passam nos CHECK da tabela
    dados.update(valores)
    for c in cols:
        nome, tipo, notnull, padrao, pk = c[1], (c[2] or "").upper(), c[3], c[4], c[5]
        if nome in dados or pk or not notnull or padrao is not None:
            continue
        dados[nome] = 1 if "INT" in tipo or "REAL" in tipo else f"x-{nome}"
    nomes = list(dados)
    conn.execute(f"INSERT INTO {tabela} ({', '.join(nomes)}) VALUES ({', '.join('?' * len(nomes))})", [dados[n] for n in nomes])


def _alvo(tabela, artigo_id):
    if tabela == "triagem_escopo":
        return {"fonte": "artigo", "item_id": artigo_id}
    if tabela == "validacao_vies":
        return {"fonte": "artigo", "item_id": artigo_id}
    if tabela == "sugestoes":
        return {"alvo_tipo": "artigo", "alvo_id": artigo_id}
    return {"artigo_id": artigo_id}


class Base:
    def __init__(self, caminho):
        self.caminho = caminho
        self.r = RepositorioSQLite(caminho)
        self.r.garantir_cadastro(INICIAIS, AGORA)
        self.run = self.r.iniciar_execucao("academico", "h", "{}", "teste00")
        self.ch = self.r.conn.execute("INSERT INTO chamadas (run_id, etapa, provedor, parametros_json, chave_idempotencia, "
                                      "requisitado_em) VALUES (?, 'busca_academica', 'p', '{}', 'k1', ?)", (self.run, AGORA)).lastrowid
        self.r.conn.commit()
        self._n = 0

    def artigo(self, *codigos):
        self._n += 1
        aid = self.r.conn.execute("INSERT INTO artigos (chave_dedup, titulo) VALUES (?, ?)", (f"a{self._n}", f"A{self._n}")).lastrowid
        for c in codigos:
            self.r.conn.execute("INSERT INTO ocorrencias (chamada_id, artigo_id, termo_id, run_id) VALUES (?, ?, ?, ?)",
                                (self.ch, aid, c, self.run))
        self.r.conn.commit()
        return aid

    def referencia(self, *codigos):
        self._n += 1
        url = f"https://x.org/{self._n}"
        rid = self.r.conn.execute("INSERT INTO referencias_web (url_normalizada, url_original, dominio, primeira_vez_run, "
                                  "primeira_vez_em) VALUES (?, ?, 'x.org', ?, ?)", (url, url, self.run, AGORA)).lastrowid
        for c in codigos:
            self.r.conn.execute("INSERT INTO ocorrencias_web (chamada_id, run_id, conjunto, consulta_id, referencia_id) "
                                "VALUES (?, ?, 'C', ?, ?)", (self.ch, self.run, c, rid))
        self.r.conn.commit()
        return rid

    def prender(self, tabela, artigo_id):
        c = sqlite3.connect(self.caminho)
        try:
            _minima(c, tabela, **_alvo(tabela, artigo_id))
            c.commit()
        finally:
            c.close()

    def existe(self, tabela, coluna, valor):
        return self.r.conn.execute(f"SELECT COUNT(*) FROM {tabela} WHERE {coluna} = ?", (valor,)).fetchone()[0] > 0

    def foto(self):
        return {t: self.r.conn.execute(f"SELECT * FROM {t} ORDER BY 1").fetchall()
                for t in ("artigos", "ocorrencias", "referencias_web", "ocorrencias_web", "chamadas", "remocoes_resultados",
                          "remocoes_resultados_itens", "termos_cadastro", "termos_temporarios")}


@pytest.fixture
def b(tmp_path):
    base = Base(tmp_path / "vies.db")
    yield base
    base.r.fechar()


# ---------------------------------------------------------------- prévia
def test_previa_conta_o_que_sai_e_o_que_fica(b):
    so_la1 = b.artigo("LA1")
    dois_termos = b.artigo("LA1", "LA2")
    com_triagem = b.artigo("LA1")
    b.prender("triagem", com_triagem)
    com_embedding = b.artigo("LA1")
    b.prender("embeddings", com_embedding)
    b.referencia("LA1")
    b.referencia("LA1", "LA2")
    p = b.r.previa_remocao_termo("LA1")
    assert {k: p[k] for k in p if k != "assinatura"} == {
        "codigos": ("LA1",), "ligacoes_artigos": 4, "ligacoes_referencias": 2,
        "artigos_saem": 1, "referencias_saem": 1,
        "artigos_ficam": {"outra_busca": 1, "decisao_humana": 1, "dado_pago": 1},
        "referencias_ficam": {"outra_busca": 1, "decisao_humana": 0, "dado_pago": 0}}
    assert re.fullmatch(r"[0-9a-f]{16}", p["assinatura"])
    assert so_la1 and dois_termos                                                    # (ids usados abaixo)


def test_previa_nao_grava_nada(b):
    b.artigo("LA1")
    antes = b.foto()
    b.r.previa_remocao_termo("LA1")
    assert b.foto() == antes and not b.r.conn.in_transaction


def test_motivo_mais_forte_conta_uma_vez(b):
    aid = b.artigo("LA1", "LA2")
    b.prender("triagem", aid)
    b.prender("embeddings", aid)
    p = b.r.previa_remocao_termo("LA1")
    assert p["artigos_ficam"] == {"outra_busca": 1, "decisao_humana": 0, "dado_pago": 0}
    aid2 = b.artigo("LA1")
    b.prender("triagem", aid2)
    b.prender("embeddings", aid2)
    assert b.r.previa_remocao_termo("LA1")["artigos_ficam"] == {"outra_busca": 1, "decisao_humana": 1, "dado_pago": 0}


@pytest.mark.parametrize("tabela", HUMANAS_ARTIGO)
def test_cada_decisao_humana_prende_o_artigo(b, tabela):
    aid = b.artigo("LA1")
    b.prender(tabela, aid)
    assert b.r.previa_remocao_termo("LA1")["artigos_ficam"]["decisao_humana"] == 1


@pytest.mark.parametrize("tabela", PAGAS_ARTIGO)
def test_cada_dado_pago_prende_o_artigo(b, tabela):
    aid = b.artigo("LA1")
    b.prender(tabela, aid)
    assert b.r.previa_remocao_termo("LA1")["artigos_ficam"]["dado_pago"] == 1


def test_base_manual_e_outra_busca(b):
    aid = b.artigo("LA1")
    c = sqlite3.connect(b.caminho)
    _minima(c, "ocorrencias_manuais", artigo_id=aid)
    c.commit()
    c.close()
    assert b.r.previa_remocao_termo("LA1")["artigos_ficam"]["outra_busca"] == 1


def test_referencia_presa_por_validacao_e_por_triagem(b):
    r1, r2 = b.referencia("LA1"), b.referencia("LA1")
    c = sqlite3.connect(b.caminho)
    _minima(c, "validacao_vies", fonte="referencia", item_id=r1)
    _minima(c, "triagem_escopo", fonte="referencia", item_id=r2)
    c.commit()
    c.close()
    assert b.r.previa_remocao_termo("LA1")["referencias_ficam"] == {"outra_busca": 0, "decisao_humana": 1, "dado_pago": 1}


def test_promovido_entra_junto(b):
    lx = b.r.registrar_termo_temporario("vigilância algorítmica", b.run, AGORA)
    b.artigo(lx)
    novo = b.r.criar_termo("A", "vigilância algorítmica", "ana", AGORA)
    b.artigo(novo)
    p = b.r.previa_remocao_termo(novo)
    assert p["codigos"] == (novo, lx) and p["ligacoes_artigos"] == 2 and p["artigos_saem"] == 2


def test_consulta_livre_nao_promovida(b):
    lx = b.r.registrar_termo_temporario("vigilância algorítmica", b.run, AGORA)
    b.artigo(lx)
    assert b.r.previa_remocao_termo(lx)["codigos"] == (lx,)


@pytest.mark.parametrize("codigo, msg", [("LZ9", "Termo inexistente: LZ9."), (None, "Termo inexistente: None."),
                                         (["LA1"], "Termo inexistente: ['LA1']."), ("", "Termo inexistente: .")])
def test_codigo_desconhecido(b, codigo, msg):
    with pytest.raises(CT.ErroCadastroTermos) as e:
        b.r.previa_remocao_termo(codigo)
    assert str(e.value) == msg


def test_codigo_nas_duas_tabelas_vale_o_cadastro(b):
    b.r.conn.execute("INSERT INTO termos_temporarios (codigo, texto, chave, run_id, criado_em) VALUES ('LA1', 'x', 'x', 'r', ?)", (AGORA,))
    b.r.conn.commit()
    b.artigo("LA1")
    assert b.r.previa_remocao_termo("LA1")["codigos"] == ("LA1",)


def test_promovidos_na_ordem_dos_temporarios(b):
    for cod, txt in (("LX10", "dez"), ("LX2", "dois"), ("LXa", "torto")):
        b.r.conn.execute("INSERT INTO termos_temporarios (codigo, texto, chave, run_id, criado_em, promovido_para) "
                         "VALUES (?, ?, ?, 'r', ?, 'LA1')", (cod, txt, txt, AGORA))
    b.r.conn.commit()
    ordem = list(b.r.textos_dos_temporarios())                                            # a mesma ordem da F274
    assert b.r.previa_remocao_termo("LA1")["codigos"] == ("LA1", *[c for c in ordem if c in ("LX10", "LX2", "LXa")])


def test_consulta_promovida_aponta_o_termo(b):
    lx = b.r.registrar_termo_temporario("vigilância algorítmica", b.run, AGORA)
    novo = b.r.criar_termo("A", "vigilância algorítmica", "ana", AGORA)
    with pytest.raises(CT.ErroCadastroTermos) as e:
        b.r.previa_remocao_termo(lx)
    assert str(e.value) == f"A consulta livre {lx} foi promovida a {novo}; apague os resultados pelo termo {novo}."


def _assinatura(codigos, ligacoes, itens):
    texto = json.dumps({"codigos": list(codigos), "itens": sorted(itens), "ligacoes": sorted(ligacoes)},
                       sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(texto.encode("utf-8")).hexdigest()[:16]


def test_assinatura_pela_formula(b):
    a1 = b.artigo("LA1")
    a2 = b.artigo("LA1", "LA2")
    r1 = b.referencia("LA1")
    oc = {a: o for o, a in b.r.conn.execute("SELECT ocorrencia_id, artigo_id FROM ocorrencias WHERE termo_id = 'LA1'")}
    ow = b.r.conn.execute("SELECT ocorrencia_id FROM ocorrencias_web WHERE referencia_id = ?", (r1,)).fetchone()[0]
    esperado = _assinatura(["LA1"], [["artigo", oc[a1]], ["artigo", oc[a2]], ["referencia", ow]],
                           [["artigo", a1, "sai"], ["artigo", a2, "outra_busca"], ["referencia", r1, "sai"]])
    assert b.r.previa_remocao_termo("LA1")["assinatura"] == esperado


def test_assinatura_muda_com_cada_mudanca(b):
    aid = b.artigo("LA1")
    rid = b.referencia("LA1")
    vistas = [b.r.previa_remocao_termo("LA1")["assinatura"]]
    assert b.r.previa_remocao_termo("LA1")["assinatura"] == vistas[0]                    # estável
    b.referencia("LA1")                                                                    # ligação web nova
    vistas.append(b.r.previa_remocao_termo("LA1")["assinatura"])
    b.r.conn.execute("DELETE FROM ocorrencias_web WHERE referencia_id = ?", (rid,))         # ligação web removida
    b.r.conn.commit()
    vistas.append(b.r.previa_remocao_termo("LA1")["assinatura"])
    b.prender("triagem", aid)                                                              # o destino de um item muda
    vistas.append(b.r.previa_remocao_termo("LA1")["assinatura"])
    b.r.conn.execute("UPDATE ocorrencias SET termo_id = 'LA2' WHERE artigo_id = ?", (aid,))  # ligação passa a outro termo
    b.r.conn.commit()
    vistas.append(b.r.previa_remocao_termo("LA1")["assinatura"])
    assert len(set(vistas)) == len(vistas)


# ---------------------------------------------------------------- apagar
def test_apagar_remove_ligacoes_e_itens_soltos(b):
    so = b.artigo("LA1")
    dois = b.artigo("LA1", "LA2")
    humano = b.artigo("LA1")
    b.prender("matriz_celulas", humano)
    ref_so = b.referencia("LA1")
    p = b.r.previa_remocao_termo("LA1")
    rid = b.r.apagar_resultados_termo("LA1", p["assinatura"], "ana", DEPOIS)
    assert isinstance(rid, int) and not b.r.conn.in_transaction
    assert not b.existe("artigos", "artigo_id", so) and b.existe("artigos", "artigo_id", dois) and b.existe("artigos", "artigo_id", humano)
    assert not b.existe("referencias_web", "referencia_id", ref_so)
    assert b.r.conn.execute("SELECT termo_id FROM ocorrencias ORDER BY ocorrencia_id").fetchall()[0][:] == ("LA2",)
    assert b.r.conn.execute("SELECT COUNT(*) FROM ocorrencias WHERE termo_id = 'LA1'").fetchone()[0] == 0
    assert b.r.conn.execute("SELECT COUNT(*) FROM chamadas").fetchone()[0] == 1                     # chamadas ficam
    assert b.existe("matriz_celulas", "artigo_id", humano)                                          # decisão fica


def test_registro_da_remocao(b):
    so = b.artigo("LA1")
    fica = b.artigo("LA1", "LA2")
    ref = b.referencia("LA1")
    p = b.r.previa_remocao_termo("LA1")
    oc = dict(b.r.conn.execute("SELECT artigo_id, ocorrencia_id FROM ocorrencias WHERE termo_id = 'LA1'").fetchall())
    ow = b.r.conn.execute("SELECT ocorrencia_id FROM ocorrencias_web WHERE referencia_id = ?", (ref,)).fetchone()[0]
    rid = b.r.apagar_resultados_termo("LA1", p["assinatura"], "ana", DEPOIS)
    cab = b.r.conn.execute("SELECT codigo, codigos_json, usuario, em, ligacoes_artigos, ligacoes_referencias, artigos_removidos, "
                           "referencias_removidas FROM remocoes_resultados WHERE remocao_id = ?", (rid,)).fetchone()
    assert tuple(cab) == ("LA1", json.dumps(["LA1"]), "ana", DEPOIS, 2, 1, 1, 1)
    itens = b.r.conn.execute("SELECT fonte, ocorrencia_id, item_id, run_id, chamada_id, termo_id, saiu_do_banco "
                             "FROM remocoes_resultados_itens WHERE remocao_id = ? ORDER BY fonte, ocorrencia_id", (rid,)).fetchall()
    assert [tuple(i) for i in itens] == [
        ("artigo", oc[so], so, b.run, b.ch, "LA1", 1),
        ("artigo", oc[fica], fica, b.run, b.ch, "LA1", 0),
        ("referencia", ow, ref, b.run, b.ch, "LA1", 1)]


def test_assinatura_diferente_nada_muda(b):
    b.artigo("LA1")
    p = b.r.previa_remocao_termo("LA1")
    b.artigo("LA1")                                                                   # chegou um resultado depois da prévia
    antes = b.foto()
    with pytest.raises(CT.ErroCadastroTermos) as e:
        b.r.apagar_resultados_termo("LA1", p["assinatura"], "ana", DEPOIS)
    assert str(e.value) == M_MUDOU and b.foto() == antes and not b.r.conn.in_transaction


def test_prisao_nova_depois_da_previa_recusa(b):
    aid = b.artigo("LA1")
    p = b.r.previa_remocao_termo("LA1")                                                   # a prévia diz que sai
    b.prender("triagem", aid)                                                              # agora tem decisão humana
    antes = b.foto()
    with pytest.raises(CT.ErroCadastroTermos) as e:
        b.r.apagar_resultados_termo("LA1", p["assinatura"], "ana", DEPOIS)
    assert str(e.value) == M_MUDOU and b.foto() == antes


def test_prisao_retirada_depois_da_previa_recusa(b):
    aid = b.artigo("LA1")
    b.prender("triagem", aid)
    p = b.r.previa_remocao_termo("LA1")                                                   # a prévia diz que fica
    b.r.conn.execute("DELETE FROM triagem WHERE artigo_id = ?", (aid,))
    b.r.conn.commit()
    with pytest.raises(CT.ErroCadastroTermos) as e:
        b.r.apagar_resultados_termo("LA1", p["assinatura"], "ana", DEPOIS)
    assert str(e.value) == M_MUDOU and b.existe("artigos", "artigo_id", aid)


@pytest.mark.parametrize("assinatura", [None, "", 7, "z" * 16, "0" * 15, ["x"]])
def test_assinatura_invalida(b, assinatura):
    b.artigo("LA1")
    antes = b.foto()
    with pytest.raises(CT.ErroCadastroTermos) as e:
        b.r.apagar_resultados_termo("LA1", assinatura, "ana", DEPOIS)
    assert str(e.value) == M_MUDOU and b.foto() == antes


def test_sem_resultados(b):
    p = b.r.previa_remocao_termo("LA1")
    assert (p["ligacoes_artigos"], p["ligacoes_referencias"]) == (0, 0)
    with pytest.raises(CT.ErroCadastroTermos) as e:
        b.r.apagar_resultados_termo("LA1", p["assinatura"], "ana", DEPOIS)
    assert str(e.value) == "O termo LA1 não tem resultados para apagar."


@pytest.mark.parametrize("usuario, agora", [(None, DEPOIS), ("", DEPOIS), ("ana", None), ("ana", "")])
def test_usuario_e_data_invalidos(b, usuario, agora):
    b.artigo("LA1")
    p = b.r.previa_remocao_termo("LA1")
    antes = b.foto()
    with pytest.raises(CT.ErroCadastroTermos) as e:
        b.r.apagar_resultados_termo("LA1", p["assinatura"], usuario, agora)
    assert str(e.value) == "Usuário ou data inválidos." and b.foto() == antes


def test_termo_nao_e_arquivado_e_segue_aceitando_resultados(b):
    b.artigo("LA1")
    b.r.apagar_resultados_termo("LA1", b.r.previa_remocao_termo("LA1")["assinatura"], "ana", DEPOIS)
    assert [t.arquivado for t in b.r.cadastro_termos()[0] if t.id == "LA1"] == [False]


def test_falha_no_meio_desfaz_tudo(b):
    b.artigo("LA1")
    b.referencia("LA1")
    p = b.r.previa_remocao_termo("LA1")
    b.r.conn.execute("CREATE TRIGGER falha BEFORE INSERT ON remocoes_resultados_itens BEGIN SELECT RAISE(ABORT, 'falhou'); END")
    b.r.conn.commit()
    antes = b.foto()
    with pytest.raises(sqlite3.DatabaseError):
        b.r.apagar_resultados_termo("LA1", p["assinatura"], "ana", DEPOIS)
    assert b.foto() == antes and not b.r.conn.in_transaction


def test_previa_dentro_de_transacao_aberta_nao_a_fecha(b):
    b.artigo("LA1")
    b.r.conn.execute("BEGIN")
    try:
        b.r.previa_remocao_termo("LA1")
        assert b.r.conn.in_transaction                                                    # a transação do chamador segue aberta
    finally:
        b.r.conn.rollback()


def test_apagar_recusa_transacao_aberta(b):
    b.artigo("LA1")
    p = b.r.previa_remocao_termo("LA1")
    b.r.conn.execute("BEGIN")
    try:
        with pytest.raises(RuntimeError) as e:
            b.r.apagar_resultados_termo("LA1", p["assinatura"], "ana", DEPOIS)
        assert str(e.value) == "apagar_resultados_termo precisa começar sem transação aberta."
        assert b.r.conn.in_transaction                                                    # não mexe na transação alheia
    finally:
        b.r.conn.rollback()
    assert b.r.conn.execute("SELECT COUNT(*) FROM ocorrencias").fetchone()[0] == 1


def test_le_sob_a_trava(b):
    b.artigo("LA1")
    b.referencia("LA1")
    p = b.r.previa_remocao_termo("LA1")
    sqls = []
    b.r.conn.set_trace_callback(sqls.append)
    try:
        b.r.apagar_resultados_termo("LA1", p["assinatura"], "ana", DEPOIS)
    finally:
        b.r.conn.set_trace_callback(None)
    inicio = next(i for i, q in enumerate(sqls) if q.strip().upper().startswith("BEGIN IMMEDIATE"))
    leituras = [i for i, q in enumerate(sqls) if q.lstrip().upper().startswith("SELECT") and re.search(r"\bocorrencias\b", q)]
    web = [i for i, q in enumerate(sqls) if q.lstrip().upper().startswith("SELECT") and re.search(r"\bocorrencias_web\b", q)]
    assert leituras and web and all(i > inicio for i in leituras + web)


@pytest.mark.parametrize("tabela", HUMANAS_ARTIGO + PAGAS_ARTIGO)
def test_apagar_respeita_cada_prisao(b, tabela):
    aid = b.artigo("LA1")
    b.prender(tabela, aid)
    rid = b.r.apagar_resultados_termo("LA1", b.r.previa_remocao_termo("LA1")["assinatura"], "ana", DEPOIS)
    assert b.existe("artigos", "artigo_id", aid)
    assert b.r.conn.execute("SELECT saiu_do_banco FROM remocoes_resultados_itens WHERE remocao_id = ?", (rid,)).fetchall()[0][:] == (0,)


def test_apagar_respeita_prisao_de_referencia(b):
    r1, r2, r3 = b.referencia("LA1"), b.referencia("LA1"), b.referencia("LA1")
    c = sqlite3.connect(b.caminho)
    _minima(c, "validacao_vies", fonte="referencia", item_id=r1)
    _minima(c, "triagem_escopo", fonte="referencia", item_id=r2)
    c.commit()
    c.close()
    rid = b.r.apagar_resultados_termo("LA1", b.r.previa_remocao_termo("LA1")["assinatura"], "ana", DEPOIS)
    assert b.existe("referencias_web", "referencia_id", r1) and b.existe("referencias_web", "referencia_id", r2)
    assert not b.existe("referencias_web", "referencia_id", r3)
    assert dict(b.r.conn.execute("SELECT item_id, saiu_do_banco FROM remocoes_resultados_itens WHERE remocao_id = ?", (rid,))) == {
        r1: 0, r2: 0, r3: 1}


def test_item_ligado_por_dois_codigos_do_conjunto(b):
    lx = b.r.registrar_termo_temporario("vigilância algorítmica", b.run, AGORA)
    novo = b.r.criar_termo("A", "vigilância algorítmica", "ana", AGORA)
    aid = b.artigo(novo, lx)                                                             # duas ligações, um artigo
    p = b.r.previa_remocao_termo(novo)
    assert (p["ligacoes_artigos"], p["artigos_saem"]) == (2, 1)
    rid = b.r.apagar_resultados_termo(novo, p["assinatura"], "ana", DEPOIS)
    assert not b.existe("artigos", "artigo_id", aid)
    assert b.r.conn.execute("SELECT artigos_removidos FROM remocoes_resultados WHERE remocao_id = ?", (rid,)).fetchone()[0] == 1
    assert sorted(x[0] for x in b.r.conn.execute(
        "SELECT termo_id FROM remocoes_resultados_itens WHERE remocao_id = ? AND saiu_do_banco = 1", (rid,))) == sorted([novo, lx])


def test_origem_ids_da_referencia_removida_sai(b):
    rid_ref = b.referencia("LA1")
    b.r.conn.execute("INSERT INTO origem_ids (run_id, tabela, id_local, id_central) VALUES ('r', 'referencias_web', 9, ?)", (rid_ref,))
    b.r.conn.commit()
    b.r.apagar_resultados_termo("LA1", b.r.previa_remocao_termo("LA1")["assinatura"], "ana", DEPOIS)
    assert b.r.conn.execute("SELECT COUNT(*) FROM origem_ids").fetchone()[0] == 0


def test_esquema_das_tabelas_novas(b):
    cols = [tuple(c[1:4]) for c in b.r.conn.execute("PRAGMA table_info(remocoes_resultados)")]
    assert cols == [("remocao_id", "INTEGER", 0), ("codigo", "TEXT", 1), ("codigos_json", "TEXT", 1), ("usuario", "TEXT", 1),
                    ("em", "TEXT", 1), ("ligacoes_artigos", "INTEGER", 1), ("ligacoes_referencias", "INTEGER", 1),
                    ("artigos_removidos", "INTEGER", 1), ("referencias_removidas", "INTEGER", 1)]
    cols = [tuple(c[1:4]) for c in b.r.conn.execute("PRAGMA table_info(remocoes_resultados_itens)")]
    assert cols == [("remocao_id", "INTEGER", 1), ("fonte", "TEXT", 1), ("ocorrencia_id", "INTEGER", 1), ("item_id", "INTEGER", 1),
                    ("run_id", "TEXT", 1), ("chamada_id", "INTEGER", 1), ("termo_id", "TEXT", 1), ("saiu_do_banco", "INTEGER", 1)]
    b.r.conn.execute("INSERT INTO remocoes_resultados (codigo, codigos_json, usuario, em, ligacoes_artigos, ligacoes_referencias, "
                     "artigos_removidos, referencias_removidas) VALUES ('LA1', '[]', 'a', 'e', 0, 0, 0, 0)")
    for fonte, saiu in (("outra", 0), ("artigo", 2)):
        with pytest.raises(sqlite3.IntegrityError):
            b.r.conn.execute("INSERT INTO remocoes_resultados_itens VALUES (1, ?, 1, 1, 'r', 1, 'LA1', ?)", (fonte, saiu))
    b.r.conn.rollback()


def test_origem_ids_do_item_removido_sai(b):
    aid = b.artigo("LA1")
    b.r.conn.execute("INSERT INTO origem_ids (run_id, tabela, id_local, id_central) VALUES ('r', 'artigos', 9, ?)", (aid,))
    b.r.conn.execute("INSERT INTO origem_ids (run_id, tabela, id_local, id_central) VALUES ('r', 'paginas', 9, ?)", (aid,))
    b.r.conn.commit()
    b.r.apagar_resultados_termo("LA1", b.r.previa_remocao_termo("LA1")["assinatura"], "ana", DEPOIS)
    assert b.r.conn.execute("SELECT tabela FROM origem_ids").fetchall()[0][:] == ("paginas",)


@pytest.mark.postgres
def test_no_postgres(pg_url):
    from adaptadores import migrador_postgres as M
    from adaptadores.postgres import conexao as CX
    from adaptadores.repositorio_postgres import RepositorioPostgres
    M.aplicar(pg_url)
    pool = CX.criar_pool(pg_url)
    try:
        r = RepositorioPostgres(pool, CX.chaves_do_banco(pool))
        r.garantir_cadastro(INICIAIS, AGORA)
        run = r.iniciar_execucao("academico", "h", "{}", "teste00")
        with pool.connection() as c:
            ch = c.execute("INSERT INTO chamadas (run_id, etapa, provedor, parametros_json, chave_idempotencia, requisitado_em) "
                           "VALUES (%s, 'busca_academica', 'p', '{}', 'kpg', %s) RETURNING chamada_id", (run, AGORA)).fetchone()[0]
            a1 = c.execute("INSERT INTO artigos (chave_dedup, titulo) VALUES ('pg1', 'P1') RETURNING artigo_id").fetchone()[0]
            a2 = c.execute("INSERT INTO artigos (chave_dedup, titulo) VALUES ('pg2', 'P2') RETURNING artigo_id").fetchone()[0]
            for a, t in ((a1, "LA1"), (a2, "LA1"), (a2, "LA2")):
                c.execute("INSERT INTO ocorrencias (chamada_id, artigo_id, termo_id, run_id) VALUES (%s, %s, %s, %s)", (ch, a, t, run))
            ref = c.execute("INSERT INTO referencias_web (url_normalizada, url_original, dominio, primeira_vez_run, primeira_vez_em) "
                            "VALUES ('https://pg.org/1', 'https://pg.org/1', 'pg.org', %s, %s) RETURNING referencia_id",
                            (run, AGORA)).fetchone()[0]
            c.execute("INSERT INTO ocorrencias_web (chamada_id, run_id, conjunto, consulta_id, referencia_id) "
                      "VALUES (%s, %s, 'C', 'LA1', %s)", (ch, run, ref))
            c.execute("INSERT INTO origem_ids (run_id, tabela, id_local, id_central) VALUES ('r', 'referencias_web', 9, %s)", (ref,))
        p = r.previa_remocao_termo("LA1")
        assert (p["ligacoes_artigos"], p["artigos_saem"], p["artigos_ficam"]["outra_busca"], p["referencias_saem"]) == (2, 1, 1, 1)
        with pytest.raises(CT.ErroCadastroTermos):
            r.apagar_resultados_termo("LA1", "0" * 16, "ana", DEPOIS)                        # assinatura velha: nada muda
        rid = r.apagar_resultados_termo("LA1", p["assinatura"], "ana", DEPOIS)
        with pool.connection() as c:
            assert c.execute("SELECT COUNT(*) FROM artigos WHERE artigo_id = %s", (a1,)).fetchone()[0] == 0
            assert c.execute("SELECT COUNT(*) FROM referencias_web WHERE referencia_id = %s", (ref,)).fetchone()[0] == 0
            assert tuple(c.execute("SELECT artigos_removidos, referencias_removidas, ligacoes_artigos, ligacoes_referencias "
                                   "FROM remocoes_resultados WHERE remocao_id = %s", (rid,)).fetchone()) == (1, 1, 2, 1)
            assert c.execute("SELECT COUNT(*) FROM remocoes_resultados_itens WHERE remocao_id = %s", (rid,)).fetchone()[0] == 3
            colunas = [tuple(x) for x in c.execute("SELECT column_name, is_nullable FROM information_schema.columns WHERE table_name = "
                                                   "'remocoes_resultados_itens' AND table_schema = current_schema() ORDER BY ordinal_position")]
            assert colunas == [(n, "NO") for n in ("remocao_id", "fonte", "ocorrencia_id", "item_id", "run_id", "chamada_id",
                                                   "termo_id", "saiu_do_banco")]
            itens = sorted(tuple(x) for x in c.execute("SELECT fonte, item_id, termo_id, saiu_do_banco FROM remocoes_resultados_itens "
                                                       "WHERE remocao_id = %s", (rid,)))
            assert itens == sorted([("artigo", a1, "LA1", 1), ("artigo", a2, "LA1", 0), ("referencia", ref, "LA1", 1)])
            assert c.execute("SELECT COUNT(*) FROM origem_ids WHERE tabela = 'referencias_web' AND id_central = %s",
                             (ref,)).fetchone()[0] == 0
        import psycopg
        for valores in (("outra", 0, rid), ("artigo", 2, rid), ("artigo", 0, rid + 1000)):              # CHECK, CHECK, FK
            with pytest.raises(psycopg.errors.IntegrityError):
                with pool.connection() as c:
                    c.execute("INSERT INTO remocoes_resultados_itens (remocao_id, fonte, ocorrencia_id, item_id, run_id, chamada_id, "
                              "termo_id, saiu_do_banco) VALUES (%s, %s, 1, 1, 'r', 1, 'LA1', %s)", (valores[2], valores[0], valores[1]))
    finally:
        pool.close()


# ---------------------------------------------------------------- desempenho: idas ao banco não crescem com as ligações
def _idas(tmp_path, n):
    """Comandos que chegam ao banco (o trace do SQLite conta cada linha de um executemany, como o PostgreSQL as envia)."""
    base = Base(tmp_path / f"vies{n}.db")
    try:
        for i in range(n):
            base.artigo("LA1") if i % 2 else base.referencia("LA1")
        p = base.r.previa_remocao_termo("LA1")
        sqls = []
        base.r.conn.set_trace_callback(sqls.append)
        try:
            base.r.apagar_resultados_termo("LA1", p["assinatura"], "ana", DEPOIS)
        finally:
            base.r.conn.set_trace_callback(None)
        return len(sqls)
    finally:
        base.r.fechar()


def test_idas_ao_banco_nao_crescem_com_as_ligacoes(tmp_path):
    assert _idas(tmp_path, 40) == _idas(tmp_path, 90)                                    # até 100 linhas por comando


def test_indices_das_buscas_por_termo(b):
    def colunas(tabela):
        return {tuple(c[2] for c in b.r.conn.execute(f"PRAGMA index_info({i[1]})")) for i in b.r.conn.execute(f"PRAGMA index_list({tabela})")}
    assert ("termo_id",) in colunas("ocorrencias") and ("consulta_id",) in colunas("ocorrencias_web")
    assert {"ix_ocorrencias_termo", "ix_ocorrencias_web_consulta"} <= {
        r[0] for r in b.r.conn.execute("SELECT name FROM sqlite_master WHERE type = 'index'")}


@pytest.mark.postgres
def test_postgres_indices_e_tipos(pg_url):
    from adaptadores import migrador_postgres as M
    import psycopg
    M.aplicar(pg_url)
    with psycopg.connect(pg_url) as c:
        indices = {r[0] for r in c.execute("SELECT indexname FROM pg_indexes WHERE schemaname = current_schema()")}
        assert {"ix_ocorrencias_termo", "ix_ocorrencias_web_consulta"} <= indices
        tipos = dict(c.execute("SELECT column_name, data_type FROM information_schema.columns WHERE table_name = "
                               "'remocoes_resultados_itens' AND table_schema = current_schema()").fetchall())
        assert (tipos["ocorrencia_id"], tipos["item_id"], tipos["chamada_id"], tipos["remocao_id"]) == ("bigint",) * 4
