"""Apagar os resultados de um termo pela página do termo no `vies` (D211): permissão própria (só o Administrador por
padrão), prévia com o que sai e o que fica, e confirmação digitando o código do termo. A regra mora no repositório
(`previa_remocao_termo`, `apagar_resultados_termo`); o painel só mostra e confirma."""
import re
import sqlite3

import pytest

from adaptadores.repositorio_sqlite import RepositorioSQLite
from dominio import autenticacao as A
from dominio.modelos import Termo
from test_painel import demo  # noqa: F401
from test_pagina_execucao_paga_nova import _entrar, _montar, _nunca_abre_o_data_real  # noqa: F401

AGORA = "2026-12-05T12:00:00+00:00"
PERM = "apagar_resultados_termo"
T_PERM = "Apagar os resultados de um termo do banco vies (remoção definitiva)"
INICIAIS = {"A": (Termo("LA1", "inteligência artificial", "pt", "conjunto_A"),
                  Termo("LA2", "policiamento preditivo", "pt", "conjunto_A"))}
BOTAO = '<p><a class="botao perigo" href="/termos/LA1/apagar-resultados">Apagar resultados</a></p>'
FORM = '<form method="post" action="/termos/LA1/apagar-resultados" class="termos-apagar">'
M_MUDOU = "Os resultados do termo mudaram desde a prévia; gere uma nova prévia."
M_CONFERE = "O código digitado não confere; nada foi apagado."


def _sql(copia, sql, args=()):
    c = sqlite3.connect(copia)
    try:
        r = c.execute(sql, args).fetchall()
        c.commit()
        return r
    finally:
        c.close()


class P:
    def __init__(self, cli, contas, ids, copia):
        self.cli, self.contas, self.ids, self.copia = cli, contas, ids, copia
        r = RepositorioSQLite(copia)
        try:
            r.garantir_cadastro(INICIAIS, AGORA)
            self.run = r.iniciar_execucao("academico", "h", "{}", "teste00")
            ch = r.conn.execute("INSERT INTO chamadas (run_id, etapa, provedor, parametros_json, chave_idempotencia, "
                                "requisitado_em) VALUES (?, 'busca_academica', 'p', '{}', 'kp', ?)", (self.run, AGORA)).lastrowid
            self.a1 = r.conn.execute("INSERT INTO artigos (chave_dedup, titulo) VALUES ('p1', 'P1')").lastrowid
            self.a2 = r.conn.execute("INSERT INTO artigos (chave_dedup, titulo) VALUES ('p2', 'P2')").lastrowid
            for a, t in ((self.a1, "LA1"), (self.a2, "LA1"), (self.a2, "LA2")):
                r.conn.execute("INSERT INTO ocorrencias (chamada_id, artigo_id, termo_id, run_id) VALUES (?, ?, ?, ?)", (ch, a, t, self.run))
            r.conn.commit()
        finally:
            r.fechar()

    def dar(self, perms):
        gid = next(g["grupo_id"] for g in self.contas.grupos() if g["nome"] == "Executa")
        self.contas.definir_permissoes(gid, {"ver_painel"} | set(perms))

    def csrf(self):
        return re.search(r'name="csrf" value="([^"]+)"', self.cli.get("/conta").text).group(1)

    def previa(self, codigo="LA1"):
        r = RepositorioSQLite(self.copia)
        try:
            return r.previa_remocao_termo(codigo)
        finally:
            r.fechar()

    def post(self, codigo="LA1", **dados):
        return self.cli.post(f"/termos/{codigo}/apagar-resultados", data={"csrf": self.csrf(), **dados}, follow_redirects=False)


@pytest.fixture
def p(demo, tmp_path):  # noqa: F811
    return P(*_montar(demo, tmp_path))


# ---------------------------------------------------------------- permissão e regras
def test_permissao():
    assert A.PERMISSOES[PERM] == T_PERM and list(A.PERMISSOES)[-2] == PERM
    assert A.CATALOGO_PERMISSOES[PERM] == {"modulo": "tecnico", "sensibilidade": "escrita", "depende_de": ("ver_painel",)}
    assert PERM in A.PERMISSOES_ESCRITA and PERM in A.PERMISSOES_PROIBIDAS_VISITANTE
    assert PERM in A.GRUPOS_PADRAO["Administrador"]
    assert all(PERM not in v for k, v in A.GRUPOS_PADRAO.items() if k != "Administrador")
    for metodo in ("GET", "POST"):
        assert A.regra_explicita(metodo, "/termos/LA1/apagar-resultados") == (metodo, "/termos/{codigo}/apagar-resultados", PERM)


# ---------------------------------------------------------------- botão na página do termo
def test_botao_so_para_quem_pode(p):
    p.dar({"editar_termos"})
    _entrar(p.cli, "maria")
    assert "apagar-resultados" not in p.cli.get("/termos/LA1").text
    p.dar({PERM})
    t = p.cli.get("/termos/LA1").text
    assert t.count(BOTAO) == 1 and t.index('<p><a href="/termos">Voltar aos termos</a></p>') < t.index(BOTAO) < t.index("<h2>Artigos")


def test_botao_tambem_na_consulta_livre(p):
    r = RepositorioSQLite(p.copia)
    try:
        lx = r.registrar_termo_temporario("consulta livre", p.run, AGORA)
    finally:
        r.fechar()
    p.dar({PERM})
    _entrar(p.cli, "maria")
    assert f'href="/termos/{lx}/apagar-resultados"' in p.cli.get(f"/termos/{lx}").text


# ---------------------------------------------------------------- prévia
def _itens(t):
    bloco = re.search(r'<ul class="resumo-remocao">(.*?)</ul>', t, re.S)
    assert bloco
    return [re.sub(r"\s+", " ", x).strip() for x in re.findall(r"<li>(.*?)</li>", bloco.group(1), re.S)]


def test_previa_mostra_o_que_sai_e_o_que_fica(p):
    p.dar({PERM})
    _entrar(p.cli, "maria")
    r = p.cli.get("/termos/LA1/apagar-resultados")
    assert r.status_code == 200
    t = r.text
    assert "<title>Apagar resultados do termo LA1" in t and "<h1>Apagar resultados do termo LA1</h1>" in t
    assert '<p class="sub">inteligência artificial</p>' in t
    assert _itens(t) == [
        "Ligações com artigos que saem: 2", "Ligações com referências que saem: 0",
        "Artigos que saem do banco: 1", "Referências que saem do banco: 0",
        "Artigos que ficam porque outra busca também os achou: 1", "Artigos que ficam por decisão humana: 0",
        "Artigos que ficam por dado obtido em chamada paga: 0",
        "Referências que ficam porque outra busca também as achou: 0", "Referências que ficam por decisão humana: 0",
        "Referências que ficam por dado obtido em chamada paga: 0"]
    assert '<p class="aviso" role="status">A remoção é definitiva. As chamadas pagas e os arquivos brutos ficam guardados.</p>' in t
    assert "Inclui as consultas livres" not in t
    assert t.count(FORM) == 1
    form = t.split(FORM)[1].split("</form>")[0]
    assert 'name="csrf" value="' in form
    assert f'<input type="hidden" name="assinatura" value="{p.previa()["assinatura"]}">' in form
    assert ('<label>Digite o código do termo para confirmar <input type="text" name="confirmacao" required autocomplete="off">'
            '</label>') in form
    assert '<button type="submit" class="botao perigo">Apagar resultados</button>' in form
    assert '<p><a href="/termos/LA1">Voltar ao termo</a></p>' in t


def test_previa_com_promovidas(p):
    r = RepositorioSQLite(p.copia)
    try:
        lx = r.registrar_termo_temporario("vigilância algorítmica", p.run, AGORA)
        novo = r.criar_termo("A", "vigilância algorítmica", "ana", AGORA)
    finally:
        r.fechar()
    p.dar({PERM})
    _entrar(p.cli, "maria")
    assert f"<p>Inclui as consultas livres promovidas a este termo: {lx}.</p>" in p.cli.get(f"/termos/{novo}/apagar-resultados").text


def test_previa_sem_resultados(p):
    _sql(p.copia, "DELETE FROM ocorrencias WHERE termo_id = 'LA1'")
    p.dar({PERM})
    _entrar(p.cli, "maria")
    t = p.cli.get("/termos/LA1/apagar-resultados").text
    assert '<p class="vazio">Este termo não tem resultados para apagar.</p>' in t and FORM not in t and "resumo-remocao" not in t


def test_numeros_pelo_formatador_do_painel(p, monkeypatch):
    from painel import formatacao
    monkeypatch.setattr(formatacao, "numero", lambda n: f"N{n}")
    p.dar({PERM})
    _entrar(p.cli, "maria")
    itens = _itens(p.cli.get("/termos/LA1/apagar-resultados").text)
    assert len(itens) == 10 and all(re.search(r": N[0-9]+$", i) for i in itens) and itens[0] == "Ligações com artigos que saem: N2"


@pytest.mark.parametrize("codigo, msg", [("LZ9", "Termo inexistente: LZ9.")])
def test_previa_de_codigo_desconhecido(p, codigo, msg):
    p.dar({PERM})
    _entrar(p.cli, "maria")
    r = p.cli.get(f"/termos/{codigo}/apagar-resultados")
    assert r.status_code == 404 and "Termo não encontrado" in r.text and msg in r.text


def test_previa_de_consulta_promovida(p):
    r = RepositorioSQLite(p.copia)
    try:
        lx = r.registrar_termo_temporario("vigilância algorítmica", p.run, AGORA)
        novo = r.criar_termo("A", "vigilância algorítmica", "ana", AGORA)
    finally:
        r.fechar()
    p.dar({PERM})
    _entrar(p.cli, "maria")
    r = p.cli.get(f"/termos/{lx}/apagar-resultados")
    assert r.status_code == 404 and f"A consulta livre {lx} foi promovida a {novo}; apague os resultados pelo termo {novo}." in r.text


def test_previa_usa_o_repositorio(p, monkeypatch):
    vistos = []
    real = RepositorioSQLite.previa_remocao_termo
    monkeypatch.setattr(RepositorioSQLite, "previa_remocao_termo", lambda self, c: vistos.append(c) or real(self, c))
    p.dar({PERM})
    _entrar(p.cli, "maria")
    p.cli.get("/termos/LA1/apagar-resultados")
    assert vistos == ["LA1"]


# ---------------------------------------------------------------- confirmar
def test_confirmar_apaga_e_volta_ao_termo(p):
    p.dar({PERM})
    _entrar(p.cli, "maria")
    r = p.post(assinatura=p.previa()["assinatura"], confirmacao=" LA1 ")
    assert r.status_code == 303 and r.headers["location"] == "/termos/LA1"
    assert _sql(p.copia, "SELECT COUNT(*) FROM ocorrencias WHERE termo_id = 'LA1'") == [(0,)]
    assert _sql(p.copia, "SELECT COUNT(*) FROM artigos WHERE artigo_id = ?", (p.a1,)) == [(0,)]
    assert _sql(p.copia, "SELECT usuario FROM remocoes_resultados") == [("maria",)]


def test_confirmar_usa_o_repositorio(p, monkeypatch):
    vistos = []
    monkeypatch.setattr(RepositorioSQLite, "apagar_resultados_termo", lambda self, c, a, u, ag: vistos.append((c, a, u)) or 7)
    p.dar({PERM})
    _entrar(p.cli, "maria")
    assert p.post(assinatura="abc", confirmacao="LA1").status_code == 303 and vistos == [("LA1", "abc", "maria")]


@pytest.mark.parametrize("confirmacao", ["la1", "LA2", "", "LA1x"])
def test_codigo_que_nao_confere(p, confirmacao):
    p.dar({PERM})
    _entrar(p.cli, "maria")
    antes = _sql(p.copia, "SELECT * FROM ocorrencias")
    r = p.post(assinatura=p.previa()["assinatura"], confirmacao=confirmacao)
    assert r.status_code == 400 and "Resultados não apagados" in r.text and M_CONFERE in r.text
    assert _sql(p.copia, "SELECT * FROM ocorrencias") == antes


def test_assinatura_velha(p):
    p.dar({PERM})
    _entrar(p.cli, "maria")
    r = p.post(assinatura="0" * 16, confirmacao="LA1")
    assert r.status_code == 400 and "Resultados não apagados" in r.text and M_MUDOU in r.text


@pytest.mark.parametrize("campos", [{"confirmacao": "LA1"}, {"assinatura": "x"}, {"assinatura": ["a", "b"], "confirmacao": "LA1"},
                                    {"assinatura": "x", "confirmacao": ["LA1", "LA1"]},
                                    {"assinatura": "x" * 101, "confirmacao": "LA1"}, {"assinatura": "x", "confirmacao": "L" * 101}])
def test_formulario_invalido(p, campos):
    p.dar({PERM})
    _entrar(p.cli, "maria")
    r = p.post(**campos)
    assert r.status_code == 400 and "Formulário inválido." in r.text


def test_sem_permissao(p):
    p.dar({"editar_termos"})
    _entrar(p.cli, "maria")
    antes = _sql(p.copia, "SELECT * FROM ocorrencias")
    assert p.cli.get("/termos/LA1/apagar-resultados").status_code == 403
    assert p.post(assinatura=p.previa()["assinatura"], confirmacao="LA1").status_code == 403
    assert _sql(p.copia, "SELECT * FROM ocorrencias") == antes


def test_sem_csrf(p):
    p.dar({PERM})
    _entrar(p.cli, "maria")
    r = p.cli.post("/termos/LA1/apagar-resultados", data={"assinatura": p.previa()["assinatura"], "confirmacao": "LA1"},
                   follow_redirects=False)
    assert r.status_code == 403 and "Formulário recusado" in r.text
    assert _sql(p.copia, "SELECT COUNT(*) FROM ocorrencias WHERE termo_id = 'LA1'") == [(2,)]


@pytest.mark.parametrize("banco", ["real", "demo", "simulado"])
@pytest.mark.parametrize("metodo", ["GET", "POST"])
def test_fora_do_vies_nao_existe(demo, tmp_path, banco, metodo):  # noqa: F811
    cli, contas, ids, copia = _montar(demo, tmp_path, banco=banco)
    _entrar(cli, "chefe")
    if metodo == "GET":
        r = cli.get("/termos/LA1/apagar-resultados")
    else:
        csrf = re.search(r'name="csrf" value="([^"]+)"', cli.get("/conta").text).group(1)
        r = cli.post("/termos/LA1/apagar-resultados", data={"csrf": csrf, "assinatura": "x", "confirmacao": "LA1"},
                     follow_redirects=False)
    assert r.status_code == 404 and "A página Termos existe só no banco vies." in r.text


def test_limites_de_100_caracteres(p):
    p.dar({PERM})
    _entrar(p.cli, "maria")
    r = p.post(assinatura="x" * 100, confirmacao="LA1")                                   # passa o formulário, cai no repositório
    assert r.status_code == 400 and M_MUDOU in r.text
    r = p.post(assinatura=p.previa()["assinatura"], confirmacao="L" * 100)
    assert r.status_code == 400 and M_CONFERE in r.text


# ---------------------------------------------------------------- cada número no seu lugar (P2)
def test_cada_contagem_no_seu_rotulo(p, monkeypatch):
    falsa = {"codigos": ("LA1",), "ligacoes_artigos": 11, "ligacoes_referencias": 12, "artigos_saem": 13, "referencias_saem": 14,
             "artigos_ficam": {"outra_busca": 15, "decisao_humana": 16, "dado_pago": 17},
             "referencias_ficam": {"outra_busca": 18, "decisao_humana": 19, "dado_pago": 20}, "assinatura": "a" * 16}
    monkeypatch.setattr(RepositorioSQLite, "previa_remocao_termo", lambda self, c: falsa)
    p.dar({PERM})
    _entrar(p.cli, "maria")
    assert [i.rsplit(": ", 1)[1] for i in _itens(p.cli.get("/termos/LA1/apagar-resultados").text)] == [str(n) for n in range(11, 21)]


# ---------------------------------------------------------------- posição do botão com o formulário de correção (P3)
def test_botao_depois_do_formulario_de_correcao(p):
    p.dar({PERM, "editar_termos"})
    _entrar(p.cli, "maria")
    t = p.cli.get("/termos/LA1").text
    form = '<form method="post" action="/termos/LA1/corrigir" class="termos-corrigir">'
    assert form in t and BOTAO in t
    assert t.index(form) < t.index(BOTAO) < t.index("<h2>Artigos")


# ---------------------------------------------------------------- duas consultas promovidas, na ordem dos temporários (P7)
def test_duas_promovidas_na_ordem(p):
    _sql(p.copia, "INSERT INTO termos_temporarios (codigo, texto, chave, run_id, criado_em, promovido_para) "
                  "VALUES ('LX10', 'dez', 'dez', 'r', ?, 'LA1'), ('LX2', 'dois', 'dois', 'r', ?, 'LA1')", (AGORA, AGORA))
    p.dar({PERM})
    _entrar(p.cli, "maria")
    codigos = p.previa()["codigos"]
    assert codigos[0] == "LA1" and set(codigos[1:]) == {"LX10", "LX2"}
    assert f"<p>Inclui as consultas livres promovidas a este termo: {', '.join(codigos[1:])}.</p>" in p.cli.get(
        "/termos/LA1/apagar-resultados").text


# ---------------------------------------------------------------- erros da confirmação são 400 (P9)
def test_confirmacao_de_codigo_desconhecido(p):
    p.dar({PERM})
    _entrar(p.cli, "maria")
    r = p.post("LZ9", assinatura="x", confirmacao="LZ9")
    assert r.status_code == 400 and "Resultados não apagados" in r.text and "Termo inexistente: LZ9." in r.text


def test_confirmacao_sem_resultados(p):
    _sql(p.copia, "DELETE FROM ocorrencias WHERE termo_id = 'LA1'")
    p.dar({PERM})
    _entrar(p.cli, "maria")
    r = p.post(assinatura=p.previa()["assinatura"], confirmacao="LA1")
    assert r.status_code == 400 and "O termo LA1 não tem resultados para apagar." in r.text


# ---------------------------------------------------------------- sem banco e somente leitura (P1)
def test_previa_sem_banco_nao_cria_o_arquivo(p):
    import os
    p.dar({PERM})
    _entrar(p.cli, "maria")
    os.remove(p.copia)
    r = p.cli.get("/termos/LA1/apagar-resultados")
    assert r.status_code == 503 and not os.path.exists(p.copia)


def test_sem_contas_e_com_escrita_ha_botao(demo, tmp_path):  # noqa: F811
    q = P(*_montar(demo, tmp_path, autenticacao=False))
    assert BOTAO in q.cli.get("/termos/LA1").text                                       # a mesma montagem, sem somente leitura


def test_somente_leitura_sem_botao_e_sem_previa(demo, tmp_path, monkeypatch):  # noqa: F811
    import test_pagina_execucao_paga_nova as T
    from painel.app import Contexto
    monkeypatch.setattr(T, "Contexto", lambda **k: Contexto(**{**k, "somente_leitura": True}))
    q = P(*_montar(demo, tmp_path, autenticacao=False))                                  # sem contas: todas as permissões
    assert "apagar-resultados" not in q.cli.get("/termos/LA1").text
    vistos = []
    monkeypatch.setattr(RepositorioSQLite, "__init__", lambda self, *a, **k: vistos.append(1) or (_ for _ in ()).throw(AssertionError("abriu")))
    r = q.cli.get("/termos/LA1/apagar-resultados")
    assert r.status_code == 403 and "O painel foi iniciado com --somente-leitura; nenhuma decisão é gravada." in r.text and vistos == []
