"""Regras puras das execuções pagas pelo painel: concessão individual, avaliação do pedido, código de confirmação e
impressão digital do comando. Sem banco, sem rede e sem relógio do sistema."""
import hashlib
import json
from datetime import datetime, timedelta, timezone, tzinfo

import pytest

import dominio.execucao_paga as EP

AGORA = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)
VIGENTE = {"banco": "vies", "valida_ate": "2026-12-31T00:00:00+00:00", "revogada_em": None}


# ---------------------------------------------------------------- estado_concessao

@pytest.mark.parametrize("concessao, ativo, esperado", [
    (None, True, "ausente"),
    (VIGENTE, True, "vigente"),
    ({**VIGENTE, "valida_ate": None}, True, "vigente_sem_validade"),
    ({**VIGENTE, "revogada_em": "2026-11-30T10:00:00+00:00"}, True, "revogada"),
    ({**VIGENTE, "revogada_em": ""}, True, "revogada"),               # qualquer valor que não seja None conta como revogada
    ({**VIGENTE, "revogada_em": 0}, True, "revogada"),
    ({**VIGENTE, "valida_ate": "2026-12-01T12:00:00+00:00"}, True, "vencida"),   # vence no instante exato
    ({**VIGENTE, "valida_ate": "2026-12-01T11:59:59+00:00"}, True, "vencida"),
    ({**VIGENTE, "valida_ate": "2026-12-01T12:00:01+00:00"}, True, "vigente"),
    ({**VIGENTE, "valida_ate": "2026-12-01T09:00:01-03:00"}, True, "vigente"),   # mesmo instante +1 s em outro fuso
    ({**VIGENTE, "valida_ate": "2026-12-31T00:00:00"}, True, "vencida"),         # sem fuso: falha fechada
    ({**VIGENTE, "valida_ate": "amanhã"}, True, "vencida"),
    ({**VIGENTE, "valida_ate": ""}, True, "vencida"),
    ({**VIGENTE, "valida_ate": 20261231}, True, "vencida"),
    ({**VIGENTE, "banco": "real"}, True, "ausente"),                  # concessão de outro banco não vale
    ({**VIGENTE, "banco": None}, True, "ausente"),
    ("vies", True, "ausente"),                                         # concessão que não é dict: falha fechada
    ([], True, "ausente"),
    ({"banco": "vies", "valida_ate": None}, True, "ausente"),          # falta revogada_em: falha fechada
    ({"banco": "vies", "revogada_em": None}, True, "ausente"),         # falta valida_ate
    ({"valida_ate": None, "revogada_em": None}, True, "ausente"),      # falta banco
    ({"banco": "vies"}, False, "usuario_inativo"),                     # conta inativa vem antes da forma da concessão
    (VIGENTE, False, "usuario_inativo"),
    (None, False, "usuario_inativo"),                                  # conta inativa vem antes de tudo
    (VIGENTE, 1, "usuario_inativo"),                                   # só o booleano True conta como ativo
    (VIGENTE, None, "usuario_inativo"),
])
def test_estado_concessao_tabela(concessao, ativo, esperado):
    assert EP.estado_concessao(concessao, ativo, AGORA) == esperado


class _FusoSemDeslocamento(tzinfo):
    def utcoffset(self, dt):
        return None


AGORAS_SEM_FUSO = [
    datetime(2026, 12, 1, 12, 0),                                  # ingênuo
    datetime(2026, 12, 1, 12, 0, tzinfo=_FusoSemDeslocamento()),   # tzinfo presente, utcoffset() None
    "2026-12-01T12:00:00+00:00",                                   # não é datetime
    None,
]


@pytest.mark.parametrize("agora", AGORAS_SEM_FUSO)
@pytest.mark.parametrize("ativo", [True, False])                   # a checagem de agora vem antes de tudo
def test_estado_concessao_exige_agora_com_fuso(agora, ativo):
    with pytest.raises(ValueError, match="^agora precisa ter fuso horário$"):
        EP.estado_concessao(VIGENTE, ativo, agora)


@pytest.mark.parametrize("estado, esperado", [
    ("vigente", True), ("vigente_sem_validade", True), ("ausente", False), ("revogada", False),
    ("vencida", False), ("usuario_inativo", False), ("VIGENTE", False), ("", False), (None, False),
    ([], False), ({}, False), (["vigente"], False), (1, False),     # valor lido do banco de qualquer tipo: não levanta
])
def test_concessao_permite(estado, esperado):
    assert EP.concessao_permite(estado) is esperado


# ---------------------------------------------------------------- avaliar_pedido

BASE = dict(chave_geral=True, banco="vies", estado="vigente", estimativa_usd=0.05, teto_execucao_usd=1.0,
            limite_mensal_usuario_usd=5.0, teto_mensal_global_usd=20.0, usado_mes_usuario_usd=0.0,
            usado_mes_global_usd=0.0, execucao_em_andamento=False)


def _av(**mudancas):
    return EP.avaliar_pedido(**{**BASE, **mudancas})


def test_pedido_valido_e_permitido():
    av = _av()
    assert av.permitido is True and av.motivos == ()


@pytest.mark.parametrize("mudancas, motivos", [
    # 1 a 3 param na primeira falha e não revelam tetos nem gastos
    ({"chave_geral": False}, (EP.M_DESLIGADO,)),
    ({"chave_geral": None}, (EP.M_DESLIGADO,)),
    ({"chave_geral": 1}, (EP.M_DESLIGADO,)),
    ({"chave_geral": False, "banco": "real", "estado": "ausente"}, (EP.M_DESLIGADO,)),
    ({"banco": "real"}, (EP.M_BANCO,)),
    ({"banco": "VIES"}, (EP.M_BANCO,)),
    ({"banco": "real", "estado": "ausente"}, (EP.M_BANCO,)),
    ({"estado": "ausente"}, (EP.M_AUSENTE,)),
    ({"estado": "revogada"}, (EP.M_REVOGADA,)),
    ({"estado": "vencida"}, (EP.M_VENCIDA,)),
    ({"estado": "usuario_inativo"}, (EP.M_INATIVO,)),
    ({"estado": "desconhecido"}, (EP.M_AUSENTE,)),
    ({"estado": None}, (EP.M_AUSENTE,)),
    ({"estado": []}, (EP.M_AUSENTE,)),                               # tipos não hasheáveis: desconhecido, sem exceção
    ({"estado": {}}, (EP.M_AUSENTE,)),
    ({"estado": ["revogada"]}, (EP.M_AUSENTE,)),
    ({"estado": "ausente", "teto_execucao_usd": None, "estimativa_usd": 99.0}, (EP.M_AUSENTE,)),
    ({"estado": "vigente_sem_validade"}, ()),
    # 4 a 6 também param na primeira falha
    ({"teto_execucao_usd": None}, (EP.M_TETO_NAO_CONFIGURADO,)),
    ({"limite_mensal_usuario_usd": None}, (EP.M_TETO_NAO_CONFIGURADO,)),
    ({"teto_mensal_global_usd": None}, (EP.M_TETO_NAO_CONFIGURADO,)),
    ({"teto_mensal_global_usd": None, "estimativa_usd": None}, (EP.M_TETO_NAO_CONFIGURADO,)),
    ({"estimativa_usd": None}, (EP.M_SEM_ESTIMATIVA,)),
    ({"estimativa_usd": None, "teto_execucao_usd": -1.0}, (EP.M_SEM_ESTIMATIVA,)),
    ({"estimativa_usd": -0.01}, (EP.M_VALOR_INVALIDO,)),
    ({"estimativa_usd": float("nan")}, (EP.M_VALOR_INVALIDO,)),
    ({"estimativa_usd": float("inf")}, (EP.M_VALOR_INVALIDO,)),
    ({"estimativa_usd": True}, (EP.M_VALOR_INVALIDO,)),
    # limite antes de qualquer conversão: inteiro gigante não chega a float nem a str
    ({"estimativa_usd": 10 ** 10000}, (EP.M_VALOR_INVALIDO,)),
    ({"usado_mes_global_usd": 10 ** 10000}, (EP.M_VALOR_INVALIDO,)),
    ({"teto_execucao_usd": 10 ** 9 + 1}, (EP.M_VALOR_INVALIDO,)),
    ({"teto_mensal_global_usd": 1e9 + 1}, (EP.M_VALOR_INVALIDO,)),
    ({"limite_mensal_usuario_usd": 1e300}, (EP.M_VALOR_INVALIDO,)),
    ({"teto_mensal_global_usd": 10 ** 9}, ()),                       # o limite é inclusivo
    ({"teto_mensal_global_usd": 1e9}, ()),
    ({"estimativa_usd": "0.05"}, (EP.M_VALOR_INVALIDO,)),
    ({"teto_execucao_usd": -1.0}, (EP.M_VALOR_INVALIDO,)),
    ({"limite_mensal_usuario_usd": float("nan")}, (EP.M_VALOR_INVALIDO,)),
    ({"teto_mensal_global_usd": "20"}, (EP.M_VALOR_INVALIDO,)),
    ({"usado_mes_usuario_usd": -0.5}, (EP.M_VALOR_INVALIDO,)),
    ({"usado_mes_global_usd": None}, (EP.M_VALOR_INVALIDO,)),
    ({"usado_mes_usuario_usd": False}, (EP.M_VALOR_INVALIDO,)),
])
def test_avaliacao_que_para_na_primeira_falha(mudancas, motivos):
    av = _av(**mudancas)
    assert av.motivos == motivos
    assert av.permitido is (motivos == ())


def test_tetos_e_andamento_acumulam_na_ordem_fixa():
    av = _av(estimativa_usd=2.0, teto_execucao_usd=1.0, limite_mensal_usuario_usd=5.0, usado_mes_usuario_usd=4.0,
             teto_mensal_global_usd=20.0, usado_mes_global_usd=19.0, execucao_em_andamento=True)
    assert av.permitido is False
    assert av.motivos == (
        "A estimativa (US$ 2,0000) passa do teto por execução (US$ 1,0000).",
        "A execução passaria do seu teto mensal: já usado US$ 4,0000 de US$ 5,0000; esta execução pode custar até US$ 2,0000.",
        "A execução passaria do teto mensal da pesquisa: já usado US$ 19,0000 de US$ 20,0000; esta execução pode custar até US$ 2,0000.",
        EP.M_EM_ANDAMENTO,
    )


@pytest.mark.parametrize("mudancas, permitido", [
    ({"estimativa_usd": 1.0, "teto_execucao_usd": 1.0}, True),                     # igual ao teto passa
    ({"estimativa_usd": 1.0001, "teto_execucao_usd": 1.0}, False),
    ({"estimativa_usd": 0.0, "teto_execucao_usd": 0.0}, True),                     # teto zero só deixa estimativa zero
    ({"estimativa_usd": 0.0001, "teto_execucao_usd": 0.0}, False),
    ({"estimativa_usd": 0.2, "usado_mes_usuario_usd": 0.1, "limite_mensal_usuario_usd": 0.3}, True),  # 0.1 + 0.2 == 0.3 exato
    ({"estimativa_usd": 0.2, "usado_mes_global_usd": 0.1, "teto_mensal_global_usd": 0.3}, True),
    ({"estimativa_usd": 0.2, "usado_mes_usuario_usd": 0.1000001, "limite_mensal_usuario_usd": 0.3}, False),
    ({"estimativa_usd": 1, "teto_execucao_usd": 1, "limite_mensal_usuario_usd": 5, "teto_mensal_global_usd": 20,
      "usado_mes_usuario_usd": 0, "usado_mes_global_usd": 0}, True),               # inteiros valem
])
def test_comparacoes_sao_exatas(mudancas, permitido):
    assert _av(**mudancas).permitido is permitido


@pytest.mark.parametrize("valor", [True, 1, "sim", None])
def test_execucao_em_andamento_que_nao_e_false_bloqueia(valor):
    av = _av(execucao_em_andamento=valor)
    assert av.motivos == (EP.M_EM_ANDAMENTO,)


def test_avaliacao_e_imutavel():
    av = _av()
    with pytest.raises(Exception):
        av.permitido = False


@pytest.mark.parametrize("valor, texto", [
    (0, "US$ 0,0000"), (0.05, "US$ 0,0500"), (2, "US$ 2,0000"), (1234.5, "US$ 1234,5000"), (0.12345678, "US$ 0,1235"),
])
def test_formatar_usd(valor, texto):
    assert EP.formatar_usd(valor) == texto


def test_formatar_usd_no_limite():
    assert EP.MAX_VALOR_USD == 10 ** 9
    assert EP.formatar_usd(10 ** 9) == "US$ 1000000000,0000"


@pytest.mark.parametrize("valor", [pytest.param(10 ** 10000, id="inteiro-gigante"), 10 ** 9 + 1, 1e300, -1, -0.01, float("nan"), float("inf"), True, "1", None, []])
def test_formatar_usd_recusa_o_que_a_avaliacao_recusa(valor):
    with pytest.raises(ValueError, match="^valor de custo inválido$"):
        EP.formatar_usd(valor)


# ---------------------------------------------------------------- código de confirmação

@pytest.mark.parametrize("digitado, esperado", [
    ("ABCD2345", "ABCD2345"),
    ("abcd2345", "ABCD2345"),
    (" ABCD-2345 ", "ABCD2345"),
    ("AB CD 23 45", "ABCD2345"),
    ("ABCD234", None),            # curto
    ("ABCD23456", None),          # longo
    ("ABCD234O", None),           # O fora do alfabeto
    ("ABCD2341", None),           # 1 fora do alfabeto
    ("ABCD234I", None),
    ("ABCD234L", None),
    ("ABCD2340", None),
    ("ABCD23É45", None),     # letra acentuada
    ("ＡBCD2345", None),           # largura cheia
    ("", None), ("   ", None), (None, None), (12345678, None),
    ("\tABCD2345\n", "ABCD2345"),    # tabulação e quebra nas pontas: strip
    ("ABCD\t2345", None),            # só espaço U+0020 e hífen U+002D são removidos no meio
    ("ABCD\n2345", None),
    ("ABCD\u00a02345", None),        # espaço não separável
    ("ABCD\u20132345", None),        # meia-risca
    ("ABCD\ufb0023", None),          # ligadura ﬀ: upper() viraria ABCDFF23 (8 letras válidas); recusada por não ser ASCII
])
def test_normalizar_codigo(digitado, esperado):
    assert EP.normalizar_codigo(digitado) == esperado


def test_alfabeto_e_tamanho():
    assert EP.ALFABETO_CODIGO == "23456789ABCDEFGHJKMNPQRSTUVWXYZ"
    assert EP.TAMANHO_CODIGO == 8 and EP.MAX_TENTATIVAS_CODIGO == 5


def test_sha256_codigo():
    assert EP.sha256_codigo("ABCD2345", "sal1") == hashlib.sha256(b"sal1:ABCD2345").hexdigest()
    assert EP.sha256_codigo("ABCD2345", "sal1") != EP.sha256_codigo("ABCD2345", "sal2")


def _pedido(**m):
    p = {"estado": "aguardando_codigo", "codigo_sal": "s", "codigo_sha256": hashlib.sha256(b"s:ABCD2345").hexdigest(),
         "expira_em": (AGORA + timedelta(minutes=10)).isoformat(), "tentativas": 0}
    p.update(m)
    return p


@pytest.mark.parametrize("pedido, digitado, esperado", [
    (_pedido(), "ABCD2345", "ok"),
    (_pedido(), "abcd-2345", "ok"),
    (_pedido(), "ABCD2346", "invalido"),
    (_pedido(), "", "invalido"),
    (_pedido(), None, "invalido"),
    (_pedido(tentativas=4), "ABCD2345", "ok"),
    (_pedido(tentativas=5), "ABCD2345", "tentativas_esgotadas"),
    (_pedido(tentativas=-1), "ABCD2345", "tentativas_esgotadas"),       # valor do banco fora do esperado: fecha
    (_pedido(tentativas="0"), "ABCD2345", "tentativas_esgotadas"),
    (_pedido(tentativas=True), "ABCD2345", "tentativas_esgotadas"),
    (_pedido(tentativas=None), "ABCD2345", "tentativas_esgotadas"),
    (_pedido(expira_em=AGORA.isoformat()), "ABCD2345", "expirado"),      # expira no instante exato
    (_pedido(expira_em=(AGORA + timedelta(seconds=1)).isoformat()), "ABCD2345", "ok"),
    (_pedido(expira_em="2026-12-01T12:10:00"), "ABCD2345", "expirado"),  # sem fuso
    (_pedido(expira_em=None), "ABCD2345", "expirado"),
    (_pedido(expira_em="ontem"), "ABCD2345", "expirado"),
    (_pedido(estado="confirmado"), "ABCD2345", "indisponivel"),
    (_pedido(estado="em_execucao"), "ABCD2345", "indisponivel"),
    (_pedido(estado="expirado"), "ABCD2345", "indisponivel"),
    (_pedido(estado=None), "ABCD2345", "indisponivel"),
    # ordem: estado → tentativas → validade → código
    (_pedido(estado="confirmado", tentativas=9, expira_em=None), "XXXX", "indisponivel"),
    (_pedido(tentativas=9, expira_em=None), "XXXX", "tentativas_esgotadas"),
    (_pedido(expira_em=None), "XXXX", "expirado"),
    (_pedido(codigo_sha256=None), "ABCD2345", "invalido"),
    (_pedido(codigo_sal=None), "ABCD2345", "invalido"),
    # forma do pedido: falha fechada antes de tudo
    (None, "ABCD2345", "indisponivel"),
    ("aguardando_codigo", "ABCD2345", "indisponivel"),
    ({k: v for k, v in _pedido().items() if k != "estado"}, "ABCD2345", "indisponivel"),
    ({k: v for k, v in _pedido().items() if k != "codigo_sal"}, "ABCD2345", "indisponivel"),
    ({k: v for k, v in _pedido().items() if k != "codigo_sha256"}, "ABCD2345", "indisponivel"),
    ({k: v for k, v in _pedido().items() if k != "expira_em"}, "ABCD2345", "indisponivel"),
    ({k: v for k, v in _pedido().items() if k != "tentativas"}, "ABCD2345", "indisponivel"),
    # hash e sal armazenados fora do formato: inválido, sem exceção
    (_pedido(codigo_sha256="é" * 64), "ABCD2345", "invalido"),
    (_pedido(codigo_sha256=hashlib.sha256(b"s:ABCD2345").hexdigest().upper()), "ABCD2345", "invalido"),
    (_pedido(codigo_sha256=hashlib.sha256(b"s:ABCD2345").hexdigest()[:63]), "ABCD2345", "invalido"),
    (_pedido(codigo_sha256=hashlib.sha256(b"s:ABCD2345").hexdigest() + " "), "ABCD2345", "invalido"),
    (_pedido(codigo_sal=""), "ABCD2345", "invalido"),
    (_pedido(codigo_sal="sé", codigo_sha256=hashlib.sha256("sé:ABCD2345".encode()).hexdigest()), "ABCD2345", "invalido"),
    (_pedido(codigo_sal="\ud800"), "ABCD2345", "invalido"),     # surrogate isolado não vira UTF-8
    (_pedido(codigo_sal=5), "ABCD2345", "invalido"),
])
def test_verificar_codigo(pedido, digitado, esperado):
    assert EP.verificar_codigo(pedido, digitado, AGORA) == esperado


def test_mensagens_do_codigo():
    assert EP.MENSAGENS_CODIGO == {
        "indisponivel": "Esta prévia não aceita mais código. Gere uma nova prévia.",
        "tentativas_esgotadas": "Tentativas esgotadas para esta prévia. Gere uma nova prévia.",
        "expirado": "O código expirou. Gere uma nova prévia.",
        "invalido": "Código incorreto.",
    }


def test_verificar_codigo_compara_em_tempo_constante(monkeypatch):
    chamadas = []
    original = EP.hmac.compare_digest

    def espia(a, b):
        chamadas.append((a, b))
        return original(a, b)

    monkeypatch.setattr(EP.hmac, "compare_digest", espia)
    assert EP.verificar_codigo(_pedido(), "ABCD2346", AGORA) == "invalido"
    assert len(chamadas) == 1
    assert EP.verificar_codigo(_pedido(), "ABCD2345", AGORA) == "ok"
    assert len(chamadas) == 2


@pytest.mark.parametrize("mudancas", [
    {"codigo_sha256": "é" * 64}, {"codigo_sha256": "A" * 64}, {"codigo_sal": ""}, {"codigo_sal": "sé"}, {"codigo_sal": None},
])
def test_hash_ou_sal_fora_do_formato_nao_chega_a_comparar(monkeypatch, mudancas):
    chamadas = []
    monkeypatch.setattr(EP.hmac, "compare_digest", lambda a, b: chamadas.append((a, b)) or False)
    assert EP.verificar_codigo(_pedido(**mudancas), "ABCD2345", AGORA) == "invalido"
    assert chamadas == []


@pytest.mark.parametrize("agora", AGORAS_SEM_FUSO)
@pytest.mark.parametrize("pedido", [_pedido(), _pedido(estado="confirmado"), None])   # a checagem de agora vem antes de tudo
def test_verificar_codigo_exige_agora_com_fuso(agora, pedido):
    with pytest.raises(ValueError, match="^agora precisa ter fuso horário$"):
        EP.verificar_codigo(pedido, "ABCD2345", agora)


# ---------------------------------------------------------------- impressão digital do comando

def test_comando_sha256_exato():
    args = ["academico", "--banco", "vies", "--termos", "LA1", "--paginas", "1"]
    esperado = hashlib.sha256(json.dumps(args, ensure_ascii=False, separators=(",", ":")).encode("utf-8")).hexdigest()
    assert EP.comando_sha256(args) == esperado


@pytest.mark.parametrize("a, b", [
    (["academico", "--termos", "LA1"], ["academico", "--termos", "LA1 "]),
    (["academico", "--termos", "LA1", "LA2"], ["academico", "--termos", "LA2", "LA1"]),   # a ordem conta
    (["a b"], ["a", "b"]),
    (["inteligência"], ["inteligencia"]),
])
def test_comando_sha256_distingue(a, b):
    assert EP.comando_sha256(a) != EP.comando_sha256(b)


@pytest.mark.parametrize("valor", [("academico",), "academico", ["academico", 1], ["academico", None], [], None])
def test_comando_sha256_recusa(valor):
    with pytest.raises(ValueError, match="^argumentos precisa ser uma lista não vazia de textos$"):
        EP.comando_sha256(valor)


# ---------------------------------------------------------------- textos

def test_textos_exatos():
    assert EP.M_DESLIGADO == "As execuções pagas pelo painel estão desligadas na configuração."
    assert EP.M_BANCO == "Execuções pagas pelo painel não existem neste banco."
    assert EP.M_AUSENTE == "Você não tem permissão para executar chamadas pagas. Peça a um Administrador."
    assert EP.M_REVOGADA == "Sua permissão para executar chamadas pagas foi revogada."
    assert EP.M_VENCIDA == "Sua permissão para executar chamadas pagas venceu. Peça a um Administrador para renová-la."
    assert EP.M_INATIVO == "Esta conta está desativada."
    assert EP.M_TETO_NAO_CONFIGURADO == "Teto de gasto não configurado: nenhuma execução paga pode rodar."
    assert EP.M_SEM_ESTIMATIVA == "Não foi possível estimar o custo desta execução (preço não informado); nada foi executado."
    assert EP.M_VALOR_INVALIDO == "Valor de custo inválido; nada foi executado."
    assert EP.M_EM_ANDAMENTO == "Já há uma execução paga em andamento neste banco; espere ela terminar."


def test_modulo_e_puro():
    import inspect
    fonte = inspect.getsource(EP)
    for proibido in ("import os", "import sqlite3", "import requests", "import random", "datetime.now", "time.time",
                     "from config", "import config", "import secrets"):
        assert proibido not in fonte


def test_datas_usam_o_leitor_unico_de_instantes(monkeypatch):
    """A validade da concessão e a do código passam pelo mesmo leitor de instantes do domínio (reuso, não cópia)."""
    lidos = []

    def falso(texto):
        lidos.append(texto)
        return None

    monkeypatch.setattr(EP, "ler_instante", falso)
    assert EP.estado_concessao(VIGENTE, True, AGORA) == "vencida"
    assert EP.verificar_codigo(_pedido(), "ABCD2345", AGORA) == "expirado"
    assert lidos == [VIGENTE["valida_ate"], _pedido()["expira_em"]]
