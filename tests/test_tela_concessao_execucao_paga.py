"""Tela de concessão da execução paga na página do usuário (Administração), só no painel do banco `vies`: a situação da
permissão, o formulário de conceder (motivo, limite mensal até o teto por pessoa da configuração, validade ou "sem
validade" com aviso marcado) e o de revogar (motivo). As regras de gravação são as do banco de contas."""
import html
import re
import shutil
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from adaptadores.bruto_local import BrutoLocal
from adaptadores.contas_sqlite import ContasSQLite
from adaptadores.leitura_sqlite import LeituraPainelSQLite
from adaptadores.repositorio_sqlite import RepositorioSQLite
from config import consultas as C, vocabulario as V
from dominio import autenticacao as A
from dominio import execucao_paga as EP
from painel.app import Contexto, criar_app
from test_painel import demo  # noqa: F401

SENHA = "senha-de-teste-123"
DADOS_REAIS = (Path(__file__).resolve().parents[1] / "data").resolve()
AVISO = "Esta permissão não vence. Revise-a periodicamente: ela autoriza gastar créditos da pesquisa."
SEM_TETO = "O teto mensal por pessoa ainda não foi configurado: nenhuma permissão pode ser concedida."
M_LIMITE = "Informe o limite mensal em dólares, maior que zero, por exemplo 5 ou 5,50."
M_DATA = "Data de validade inválida: escolha uma data no calendário."
M_CIENTE = "Marque o aviso para conceder sem validade."
M_NADA = "Esta conta não tem permissão de execução paga para revogar."


@pytest.fixture(autouse=True)
def _nunca_abre_o_data_real(monkeypatch):
    original = sqlite3.connect

    def conectar(caminho, *a, **k):
        alvo = Path(str(caminho)).resolve() if str(caminho) != ":memory:" else None
        if alvo is not None and (alvo == DADOS_REAIS or DADOS_REAIS in alvo.parents):
            raise AssertionError(f"teste tentou abrir {alvo}")
        return original(caminho, *a, **k)
    monkeypatch.setattr(sqlite3, "connect", conectar)


def _painel(demo, tmp_path, banco="vies", teto=10.0):
    db, raw = demo
    copia = tmp_path / "demo.db"
    shutil.copy(db, copia)
    ctx = Contexto(banco=banco, nome_banco=copia.name, somente_leitura=False, pasta_backup=tmp_path / "b",
                   ufs=dict(C.UFS), status_permitidos=set(V.STATUS) | set(V.STATUS_FINAL_EXTRA),
                   status_definicoes=dict(V.STATUS), hosts_permitidos=("testserver",), autenticacao=True,
                   teto_mensal_por_pessoa_usd=teto)
    contas = ContasSQLite(tmp_path / "contas.db")
    cli = TestClient(criar_app(LeituraPainelSQLite(copia), lambda: RepositorioSQLite(copia), BrutoLocal(raw), ctx, contas=contas))
    agora = datetime.now(timezone.utc).isoformat()
    contas.definir_admin("chefe", "Chefe", A.hash_senha(SENHA), agora)
    gid = next(g["grupo_id"] for g in contas.grupos() if g["nome"] == "Revisor")
    uid = contas.criar_usuario("maria", "Maria", gid, A.hash_senha(SENHA), agora)
    csrf = re.search(r'name="csrf" value="([^"]+)"', cli.get("/entrar").text).group(1)
    cli.post("/entrar", data={"login": "chefe", "senha": SENHA, "proximo": "/", "csrf": csrf}, follow_redirects=False)
    return cli, contas, uid


@pytest.fixture
def vies(demo, tmp_path):
    return _painel(demo, tmp_path)


def _pagina(cli, uid):
    r = cli.get(f"/admin/usuarios/{uid}")
    assert r.status_code == 200
    return r.text


def _bloco(texto):
    m = re.search(r'<section class="cartao"><h2>Execução paga pelo painel</h2>.*?</section>', texto, re.S)
    return m.group(0) if m else ""                      # ausente: texto vazio, para os testes falharem por asserção


def _post(cli, uid, **campos):
    csrf = re.search(r'name="csrf" value="([^"]+)"', cli.get(f"/admin/usuarios/{uid}").text).group(1)
    return cli.post(f"/admin/usuarios/{uid}", data={"csrf": csrf, **campos}, follow_redirects=False)


def _conceder(cli, uid, **m):
    campos = dict(acao="conceder_execucao_paga", motivo="Rodada de dezembro", limite="5,50", valida_ate="2099-01-31")
    campos.update(m)
    return _post(cli, uid, **campos)


def _erros(r):
    return [html.unescape(x) for x in re.findall(r'<ul class="aviso erro" role="alert">\s*(.*?)\s*</ul>', r.text, re.S)
            for x in re.findall(r"<li>(.*?)</li>", x)]


# ---------------------------------------------------------------- onde o bloco aparece

def test_bloco_so_no_painel_do_vies(demo, tmp_path):
    cli, _, uid = _painel(demo, tmp_path, banco="real")
    assert _bloco(_pagina(cli, uid)) == ""
    r = _conceder(cli, uid)
    assert r.status_code == 400 and _erros(r) == ["Ação desconhecida."]
    r = _post(cli, uid, acao="revogar_execucao_paga", motivo="x")
    assert r.status_code == 400 and _erros(r) == ["Ação desconhecida."]


def test_bloco_sem_permissao(vies):
    cli, _, uid = vies
    b = _bloco(_pagina(cli, uid))
    assert b != ""
    assert "<h2>Execução paga pelo painel</h2>" in b
    assert "<p>Sem permissão.</p>" in b
    assert 'name="acao" value="conceder_execucao_paga"' in b and 'name="acao" value="revogar_execucao_paga"' not in b
    for campo in ('name="motivo"', 'name="limite"', 'name="valida_ate"', 'name="sem_validade_ciente"'):
        assert campo in b
    assert 'type="date"' in b and 'type="checkbox"' in b
    assert html.unescape(b).count(AVISO) == 1
    assert "Teto mensal por pessoa: US$ 10,0000." in html.unescape(b)
    assert html.unescape(b).index("Execução paga pelo painel") > 0


def test_bloco_depois_da_chave_de_envio(vies):
    cli, _, uid = vies
    t = _pagina(cli, uid)
    assert "<h2>Chave de envio</h2>" in t and "<h2>Execução paga pelo painel</h2>" in t
    assert t.index("<h2>Chave de envio</h2>") < t.index("<h2>Execução paga pelo painel</h2>")


def test_sem_teto_configurado_nao_concede(demo, tmp_path):
    cli, contas, uid = _painel(demo, tmp_path, teto=None)
    b = html.unescape(_bloco(_pagina(cli, uid)))
    assert f"<p>{SEM_TETO}</p>" in b and 'value="conceder_execucao_paga"' not in b
    r = _conceder(cli, uid)
    assert r.status_code == 400 and _erros(r) == [SEM_TETO]
    assert contas.concessao_execucao_paga(uid, "vies") is None


# ---------------------------------------------------------------- conceder

def test_conceder_com_validade(vies):
    cli, contas, uid = vies
    r = _conceder(cli, uid)
    assert r.status_code == 303 and r.headers["location"] == f"/admin/usuarios/{uid}?ok=1"
    c = contas.concessao_execucao_paga(uid, "vies")
    assert (c["limite_mensal_usd"], c["valida_ate"], c["motivo"], c["concedida_por"]) == (
        5.5, "2099-02-01T00:00:00-03:00", "Rodada de dezembro", "chefe")
    b = html.unescape(_bloco(_pagina(cli, uid)))
    assert "<p>Permitida até 31/01/2099 (inclusive).</p>" in b
    assert "<dt>Limite mensal</dt><dd>US$ 5,5000</dd>" in b
    assert "<dt>Motivo</dt><dd>Rodada de dezembro</dd>" in b
    assert "<dt>Concedida por</dt><dd>chefe</dd>" in b
    assert 'value="revogar_execucao_paga"' in b and 'value="conceder_execucao_paga"' not in b
    assert contas.auditoria()[0]["acao"] == "conceder_execucao_paga"


def test_conceder_sem_validade_exige_o_aviso(vies):
    cli, contas, uid = vies
    r = _conceder(cli, uid, valida_ate="")
    assert r.status_code == 400 and _erros(r) == [M_CIENTE]
    assert contas.concessao_execucao_paga(uid, "vies") is None
    r = _conceder(cli, uid, valida_ate="", sem_validade_ciente="1")
    assert r.status_code == 303
    assert contas.concessao_execucao_paga(uid, "vies")["valida_ate"] is None
    b = html.unescape(_bloco(_pagina(cli, uid)))
    assert f"<p>Permitida, sem validade. {AVISO[len('Esta permissão não vence. '):]}</p>" in b


def test_data_e_aviso_juntos_valem_pela_data(vies):
    cli, contas, uid = vies
    assert _conceder(cli, uid, sem_validade_ciente="1").status_code == 303
    assert contas.concessao_execucao_paga(uid, "vies")["valida_ate"] == "2099-02-01T00:00:00-03:00"


@pytest.mark.parametrize("limite, erro", [
    ("", M_LIMITE), ("   ", M_LIMITE), ("abc", M_LIMITE), ("-1", M_LIMITE), ("0", M_LIMITE), ("0,00", M_LIMITE),
    ("1e3", M_LIMITE), ("5,55555", M_LIMITE), ("5.5.5", M_LIMITE), ("1234567890", M_LIMITE), ("５", M_LIMITE),
    ("10,01", "O limite passa do teto mensal por pessoa (US$ 10,0000)."),
    ("10", None), ("10,0000", None), (" 7.25 ", None), ("0,0001", None),
])
def test_limite(vies, limite, erro):
    cli, contas, uid = vies
    r = _conceder(cli, uid, limite=limite)
    if erro is None:
        assert r.status_code == 303
        return
    assert r.status_code == 400 and _erros(r) == [erro]
    assert contas.concessao_execucao_paga(uid, "vies") is None


@pytest.mark.parametrize("data", ["31/01/2099", "2099-02-30", "2099-1-5", "2099-01-31T10:00", "abc", "２０９９-01-31"])
def test_data_invalida(vies, data):
    cli, contas, uid = vies
    r = _conceder(cli, uid, valida_ate=data)
    assert r.status_code == 400 and _erros(r) == [M_DATA]
    assert contas.concessao_execucao_paga(uid, "vies") is None


def test_data_no_passado_usa_a_mensagem_do_banco_de_contas(vies):
    cli, contas, uid = vies
    r = _conceder(cli, uid, valida_ate="2020-01-01")
    assert r.status_code == 400 and _erros(r) == ["A validade precisa ser uma data futura com fuso horário."]


def test_ordem_dos_erros_do_formulario(vies):
    """Teto e limite primeiro, depois a data (ou o aviso), depois as regras do banco de contas (o motivo)."""
    cli, _, uid = vies
    assert _erros(_conceder(cli, uid, limite="x", valida_ate="x", motivo="")) == [M_LIMITE]
    assert _erros(_conceder(cli, uid, valida_ate="x", motivo="")) == [M_DATA]
    assert _erros(_conceder(cli, uid, motivo="")) == ["Informe o motivo da concessão."]


def test_erro_mantem_o_que_foi_digitado(vies):
    cli, _, uid = vies
    r = _conceder(cli, uid, motivo="Motivo <b>digitado</b>", limite="abc", valida_ate="2099-03-04")
    b = _bloco(r.text)
    assert "Motivo &lt;b&gt;digitado&lt;/b&gt;</textarea>" in b
    assert 'name="limite" value="abc"' in b and 'name="valida_ate" value="2099-03-04"' in b


def test_conceder_duas_vezes_mostra_a_regra_do_banco(vies):
    cli, _, uid = vies
    assert _conceder(cli, uid).status_code == 303
    r = _conceder(cli, uid)
    assert r.status_code == 400 and _erros(r) == [
        "Esta conta já tem uma permissão de execução paga não revogada; revogue-a antes de conceder outra."]


# ---------------------------------------------------------------- revogar e outras situações

def test_revogar(vies):
    cli, contas, uid = vies
    _conceder(cli, uid)
    r = _post(cli, uid, acao="revogar_execucao_paga", motivo="Fim da rodada")
    assert r.status_code == 303 and r.headers["location"] == f"/admin/usuarios/{uid}?ok=1"
    b = html.unescape(_bloco(_pagina(cli, uid)))
    assert "<p>Revogada por chefe. Motivo: Fim da rodada</p>" in b
    assert 'value="conceder_execucao_paga"' in b and 'value="revogar_execucao_paga"' not in b


def test_revogar_sem_motivo_ou_sem_permissao(vies):
    cli, _, uid = vies
    r = _post(cli, uid, acao="revogar_execucao_paga", motivo="Fim")
    assert r.status_code == 400 and _erros(r) == [M_NADA]
    _conceder(cli, uid)
    r = _post(cli, uid, acao="revogar_execucao_paga", motivo="  ")
    assert r.status_code == 400 and _erros(r) == ["Informe o motivo da revogação."]


def test_permissao_vencida(vies):
    cli, contas, uid = vies
    _conceder(cli, uid)
    sqlite3.connect(contas.caminho).execute(
        "UPDATE concessoes_execucao_paga SET valida_ate = '2020-02-01T00:00:00-03:00'").connection.commit()
    b = html.unescape(_bloco(_pagina(cli, uid)))
    assert "<p>Vencida: valeu até 31/01/2020 (inclusive).</p>" in b
    assert 'value="revogar_execucao_paga"' in b                       # não revogada: a regra pede revogar antes


def test_conta_desativada(vies):
    cli, contas, uid = vies
    _conceder(cli, uid)
    contas.definir_ativo(uid, 0)
    b = html.unescape(_bloco(_pagina(cli, uid)))
    assert "<p>Conta desativada: a permissão não vale enquanto a conta estiver desativada.</p>" in b
    assert 'value="revogar_execucao_paga"' in b


def test_conta_desativada_sem_permissao_nao_mostra_formulario(vies):
    cli, contas, uid = vies
    contas.definir_ativo(uid, 0)
    b = html.unescape(_bloco(_pagina(cli, uid)))
    assert "<p>Conta desativada: a permissão não vale enquanto a conta estiver desativada.</p>" in b
    assert 'value="conceder_execucao_paga"' not in b


def test_estado_vem_do_dominio(vies, monkeypatch):
    """Reuso, não cópia: a situação mostrada é a de execucao_paga.estado_concessao."""
    cli, _, uid = vies
    monkeypatch.setattr(EP, "estado_concessao", lambda c, a, agora: "usuario_inativo")
    assert "Conta desativada" in html.unescape(_bloco(_pagina(cli, uid)))


def test_sem_csrf_nada_grava(vies):
    cli, contas, uid = vies
    r = cli.post(f"/admin/usuarios/{uid}", data={"acao": "conceder_execucao_paga", "motivo": "x", "limite": "1",
                                                 "valida_ate": "2099-01-31"}, follow_redirects=False)
    assert r.status_code in (400, 403)
    assert contas.concessao_execucao_paga(uid, "vies") is None
    assert _conceder(cli, uid).status_code == 303                       # com o csrf, a mesma ação grava


# ---------------------------------------------------------------- configuração e ligação

def test_configuracao_comeca_desligada_e_sem_tetos():
    """Os valores são escolha do pesquisador: nada roda e nada se concede enquanto estiverem vazios."""
    from config import execucao_paga as CFG
    assert CFG.EXECUCAO_PAGA_PELO_PAINEL is False
    assert (CFG.TETO_EXECUCAO_USD, CFG.TETO_MENSAL_PESQUISA_USD, CFG.TETO_MENSAL_POR_PESSOA_USD) == (None, None, None)


def test_main_passa_o_teto_por_pessoa_ao_painel(ambiente_cli, monkeypatch):
    import types
    import uvicorn
    import main
    import painel.app as painel_app
    import painel_demo
    from composicao import Fabrica
    from config import execucao_paga as CFG
    capturado = {}
    criar_original = painel_app.criar_app
    monkeypatch.setattr(painel_app, "criar_app", lambda leitura, fab, bruto, contexto, **kw:
                        capturado.update(contexto=contexto) or criar_original(leitura, fab, bruto, contexto, **kw))
    monkeypatch.setattr(uvicorn, "run", lambda app, **kw: None)
    painel_demo.construir(main.S.DATA_DIR)
    a = types.SimpleNamespace(host="127.0.0.1", porta=8000, somente_leitura=True, demo=True, simulado=False)
    monkeypatch.setattr(CFG, "TETO_MENSAL_POR_PESSOA_USD", 7.5)
    main.abrir_painel(a, Fabrica(demo=True))
    assert capturado["contexto"].teto_mensal_por_pessoa_usd == 7.5
    monkeypatch.setattr(CFG, "TETO_MENSAL_POR_PESSOA_USD", None)
    main.abrir_painel(a, Fabrica(demo=True))
    assert capturado["contexto"].teto_mensal_por_pessoa_usd is None


def test_contexto_sem_teto_por_padrao():
    assert Contexto.__dataclass_fields__["teto_mensal_por_pessoa_usd"].default is None


def test_pagina_acessivel_em_cada_situacao(vies):
    from test_painel_acessibilidade import verificar
    cli, contas, uid = vies
    for t in (_pagina(cli, uid), _conceder(cli, uid, limite="x").text):             # formulário de conceder; erro
        assert 'value="conceder_execucao_paga"' in _bloco(t) and verificar(t) == []
    assert _conceder(cli, uid).status_code == 303
    t = _pagina(cli, uid)                                                            # ficha e formulário de revogar
    assert 'value="revogar_execucao_paga"' in _bloco(t) and verificar(t) == []


# ---------------------------------------------------------------- bordas: teto, ordem, data extrema, banco ocupado, escape

@pytest.mark.parametrize("teto", [-1.0, 0, 0.0, True, float("inf"), float("nan"), 10 ** 9 + 1, "10", 0.00005, 0.00009999])
def test_teto_invalido_na_configuracao_conta_como_nao_configurado(demo, tmp_path, teto):
    cli, contas, uid = _painel(demo, tmp_path, teto=teto)
    b = html.unescape(_bloco(_pagina(cli, uid)))
    assert f"<p>{SEM_TETO}</p>" in b and 'value="conceder_execucao_paga"' not in b
    r = _conceder(cli, uid)
    assert r.status_code == 400 and _erros(r) == [SEM_TETO]
    assert contas.concessao_execucao_paga(uid, "vies") is None


def test_teto_no_menor_valor_digitavel_e_aceito(demo, tmp_path):
    cli, contas, uid = _painel(demo, tmp_path, teto=0.0001)
    assert 'value="conceder_execucao_paga"' in _bloco(_pagina(cli, uid))
    assert _conceder(cli, uid, limite="0,0001").status_code == 303


def test_teto_valida_antes_de_tudo(demo, tmp_path):
    cli, _, uid = _painel(demo, tmp_path, teto=None)
    assert _erros(_conceder(cli, uid, limite="x", valida_ate="x", motivo="")) == [SEM_TETO]


def test_limite_acima_do_teto_vem_antes_da_data(vies):
    cli, _, uid = vies
    assert _erros(_conceder(cli, uid, limite="11", valida_ate="x")) == [
        "O limite passa do teto mensal por pessoa (US$ 10,0000)."]


def test_ultimo_dia_representavel_e_data_invalida(vies):
    cli, contas, uid = vies
    r = _conceder(cli, uid, valida_ate="9999-12-31")
    assert r.status_code == 400 and _erros(r) == [M_DATA]
    assert contas.concessao_execucao_paga(uid, "vies") is None


@pytest.mark.parametrize("onde", ["get", "erro"])
def test_contas_ocupadas_ao_ler_a_concessao(vies, monkeypatch, onde):
    cli, contas, uid = vies

    def ocupado(*a, **k):
        raise A.ContasOcupadas("database is locked")
    if onde == "get":
        monkeypatch.setattr(contas, "concessao_execucao_paga", ocupado)
        r = cli.get(f"/admin/usuarios/{uid}")
    else:
        csrf = re.search(r'name="csrf" value="([^"]+)"', cli.get(f"/admin/usuarios/{uid}").text).group(1)
        monkeypatch.setattr(contas, "concessao_execucao_paga", ocupado)
        r = cli.post(f"/admin/usuarios/{uid}", data={"csrf": csrf, "acao": "conceder_execucao_paga", "motivo": "x",
                                                     "limite": "abc", "valida_ate": ""}, follow_redirects=False)
    assert r.status_code == 503
    assert "O banco de contas está ocupado. Tente de novo em alguns segundos." in html.unescape(r.text)
    assert "database is locked" not in r.text


def test_bloco_antes_da_situacao_da_conta(vies):
    cli, _, uid = vies
    t = _pagina(cli, uid)
    assert "<h2>Execução paga pelo painel</h2>" in t and "<h2>Situação da conta</h2>" in t
    assert t.index("<h2>Execução paga pelo painel</h2>") < t.index("<h2>Situação da conta</h2>")


def test_campo_de_limite_e_texto_decimal(vies):
    cli, _, uid = vies
    m = re.search(r'<input[^>]*name="limite"[^>]*>', _bloco(_pagina(cli, uid)))
    assert m is not None
    campo = m.group(0)
    assert 'type="text"' in campo and 'inputmode="decimal"' in campo


def test_motivos_gravados_aparecem_escapados(vies):
    cli, _, uid = vies
    _conceder(cli, uid, motivo="<b>concessão</b>")
    b = _bloco(_pagina(cli, uid))
    assert "<dt>Motivo</dt><dd>&lt;b&gt;concessão&lt;/b&gt;</dd>" in b and "<b>concessão</b>" not in b
    _post(cli, uid, acao="revogar_execucao_paga", motivo="<i>fim</i>")
    b = _bloco(_pagina(cli, uid))
    assert "Motivo: &lt;i&gt;fim&lt;/i&gt;</p>" in b and "<i>fim</i>" not in b


def test_validade_ilegivel_no_banco_nao_quebra_a_pagina(vies):
    cli, contas, uid = vies
    _conceder(cli, uid)
    sqlite3.connect(contas.caminho).execute(
        "UPDATE concessoes_execucao_paga SET valida_ate = 'amanhã'").connection.commit()
    b = html.unescape(_bloco(_pagina(cli, uid)))
    assert "<p>Vencida: data de validade ilegível.</p>" in b
