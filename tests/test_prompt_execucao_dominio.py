"""Prompt da execução da triagem do `vies` (D171 (6)): o texto editável junta as instruções do sistema e o modelo da
mensagem do usuário, separados por uma linha fixa; é validado (não vazio, no máximo 20.000 caracteres, sem caracteres
de controle além de quebra de linha e tabulação, com cada campo do modelo da mensagem); igual ao padrão, caractere por
caractere, vale o padrão; diferente, a versão vira `<base>+p<12 primeiros do sha256>`."""
import dataclasses
import hashlib
import math

import pytest

from config import triagem_escopo as TE
from config.eixos_tematicos import EIXOS_EXPLORACAO
from dominio import prompt_execucao as PE

CFG = TE.config_vies(EIXOS_EXPLORACAO)
M = "===== MODELO DA MENSAGEM DO USUÁRIO ====="
PADRAO = CFG.sistema_artigo + "\n\n" + M + "\n\n" + CFG.usuario_template
USU = "Screen {n} items ({origem}).\n{linhas}"

T_TEXTO = "O prompt precisa ser um texto."
T_VAZIO = "O prompt está vazio."
T_MARCADOR = ('O prompt precisa ter uma única linha "===== MODELO DA MENSAGEM DO USUÁRIO =====", que separa as '
              "instruções do sistema do modelo da mensagem do usuário.")
T_SISTEMA = ('As instruções do sistema (antes da linha "===== MODELO DA MENSAGEM DO USUÁRIO =====") estão vazias.')
T_USUARIO = ('O modelo da mensagem do usuário (depois da linha "===== MODELO DA MENSAGEM DO USUÁRIO =====") está vazio.')
T_CHAVE = "O modelo da mensagem do usuário tem uma chave { ou } sem par; para escrever uma chave, use {{ ou }}."
T_CAMPOS = "os campos são {n}, {origem} e {linhas}."


def _p(sistema="Sistema.", usuario=USU):
    return sistema + "\n\n" + M + "\n\n" + usuario


def _ctrl(cod, linha):
    return (f"O prompt tem um caractere não permitido (U+{cod:04X}) na linha {linha}; só são aceitos quebra de linha "
            "e tabulação.")


def _desconhecido(campo):
    return f"Campo desconhecido no modelo da mensagem do usuário: {{{campo}}}; {T_CAMPOS}"


def _falta(campo):
    return f"O modelo da mensagem do usuário precisa manter o campo {{{campo}}}."


# ---------------------------------------------------------------- constantes e o texto padrão
def test_constantes_e_texto_padrao():
    assert PE.MAX_CARACTERES == 20000 and PE.MARCADOR_USUARIO == M
    assert PE.texto_padrao(CFG) == PADRAO
    assert PE.campos_obrigatorios(CFG) == ("n", "origem", "linhas")


def test_campos_obrigatorios_seguem_o_modelo_da_configuracao_sem_repetir():
    outra = dataclasses.replace(CFG, usuario_template="{linhas} {n} {linhas} {{literal}}")
    assert PE.campos_obrigatorios(outra) == ("linhas", "n")


def test_o_padrao_e_valido_e_volta_o_proprio_config():
    assert PE.validar(PADRAO, CFG) == PADRAO
    cfg, sha = PE.config_com_prompt(CFG, PADRAO)
    assert cfg is CFG and sha is None


def test_padrao_com_quebras_crlf_e_o_padrao():
    cfg, sha = PE.config_com_prompt(CFG, PADRAO.replace("\n", "\r\n"))
    assert cfg is CFG and sha is None


@pytest.mark.parametrize("texto", [
    PADRAO + "\n",                       # uma quebra a mais no fim
    " " + PADRAO,                        # um espaço no início
    PADRAO.replace("Brazilian", "brazilian", 1),
])
def test_qualquer_diferenca_e_prompt_alterado(texto):
    cfg, sha = PE.config_com_prompt(CFG, texto)
    assert sha == hashlib.sha256(texto.encode("utf-8")).hexdigest()
    assert cfg.versao == f"{CFG.versao}+p{sha[:12]}"


# ---------------------------------------------------------------- validação: tabela (texto -> mensagem exata)
LONGO = _p(usuario=USU + "x" * (20000 - len(_p())))
assert len(LONGO) == 20000


@pytest.mark.parametrize("texto, mensagem", [
    # 1. tipo
    (None, T_TEXTO), (b"abc", T_TEXTO), (123, T_TEXTO), (["a"], T_TEXTO), ({"a": 1}, T_TEXTO),
    # 2. vazio
    ("", T_VAZIO), ("   ", T_VAZIO), ("\n\t \r\n", T_VAZIO),
    # 3. tamanho (antes da conversão de CRLF não conta: conta-se o texto já convertido)
    (LONGO + "x", "O prompt passa do máximo de 20.000 caracteres (tem 20001)."),
    ("x" * 1_000_000, "O prompt passa do máximo de 20.000 caracteres (tem 1000000)."),
    # 4. caracteres não permitidos (o primeiro, com a linha)
    (_p(sistema="A\rB"), _ctrl(0x0D, 1)),
    (_p(sistema="A\x00"), _ctrl(0x00, 1)),
    (_p(sistema="A\nB\x1b"), _ctrl(0x1B, 2)),
    (_p(sistema="A\x7f"), _ctrl(0x7F, 1)),
    (_p(sistema="A\x85"), _ctrl(0x85, 1)),
    (_p(sistema="A\u200b"), _ctrl(0x200B, 1)),               # Cf: espaço de largura zero
    ("\ufeff" + _p(), _ctrl(0xFEFF, 1)),                       # BOM
    (_p(sistema="A\ud800"), _ctrl(0xD800, 1)),                # surrogate sozinho (JSON do painel)
    (_p(sistema="A\ue000"), _ctrl(0xE000, 1)),                # uso privado
    (_p(sistema="A\u0378"), _ctrl(0x0378, 1)),                # ponto de código não atribuído (Cn)
    (_p(sistema="A\x0b"), _ctrl(0x0B, 1)),                    # tabulação vertical
    (_p(sistema="A\x0c"), _ctrl(0x0C, 1)),                    # quebra de página
    (_p(sistema="ok", usuario=USU + "\x01"), _ctrl(0x01, 6)),
    # 4 antes de 5: sem marcador e com controle, vale o controle
    ("A\x00 sem marcador", _ctrl(0x00, 1)),
    # 5. marcador
    ("Sistema.\n\n" + USU, T_MARCADOR),
    (_p() + "\n" + M + "\n", T_MARCADOR),                        # duas vezes
    ("Sistema.\n " + M + "\n" + USU, T_MARCADOR),                 # com espaço antes: não é a linha
    ("Sistema.\n" + M + " \n" + USU, T_MARCADOR),                 # com espaço depois
    ("Sistema. " + M + " " + USU, T_MARCADOR),                    # no meio de uma linha
    # 6 e 7. partes vazias
    (M + "\n" + USU, T_SISTEMA), ("  \n\n" + M + "\n" + USU, T_SISTEMA),
    ("Sistema.\n" + M, T_USUARIO), ("Sistema.\n" + M + "\n \t\n", T_USUARIO),
    (M, T_SISTEMA),                                               # as duas vazias: a do sistema primeiro
    # 8. chaves sem par
    (_p(usuario=USU + " {"), T_CHAVE), (_p(usuario=USU + " }"), T_CHAVE), (_p(usuario="{n {origem} {linhas}"), T_CHAVE),
    (_p(usuario=USU + " {n"), T_CHAVE),
    # 8 antes de 9 e 10
    (_p(usuario="{texto} }"), T_CHAVE),
    # 9. campos desconhecidos ou com forma não permitida (o primeiro no texto)
    (_p(usuario=USU + " {texto}"), _desconhecido("texto")),
    (_p(usuario="{x} {y} " + USU), _desconhecido("x")),
    (_p(usuario=USU + " {}"), _desconhecido("")),
    (_p(usuario=USU + " {0}"), _desconhecido("0")),
    (_p(usuario=USU + " {n!r}"), _desconhecido("n!r")),
    (_p(usuario=USU + " {n:>5}"), _desconhecido("n:>5")),
    (_p(usuario=USU + " {origem.upper}"), _desconhecido("origem.upper")),
    (_p(usuario=USU + " {linhas[0]}"), _desconhecido("linhas[0]")),
    (_p(usuario=USU + " {N}"), _desconhecido("N")),
    (_p(usuario=USU + " { n}"), _desconhecido(" n")),
    # 9 antes de 10: falta {n} e há {texto}
    (_p(usuario="{origem} {linhas} {texto}"), _desconhecido("texto")),
    # 10. campo obrigatório faltando (o primeiro na ordem do padrão)
    (_p(usuario="{origem} {linhas}"), _falta("n")),
    (_p(usuario="{n} {linhas}"), _falta("origem")),
    (_p(usuario="{n} {origem}"), _falta("linhas")),
    (_p(usuario="sem campos"), _falta("n")),
    (_p(usuario="{{n}} {{origem}} {{linhas}}"), _falta("n")),           # chave dobrada é texto, não campo
])
def test_validacao(texto, mensagem):
    with pytest.raises(PE.ErroPrompt) as e:
        PE.validar(texto, CFG)
    assert str(e.value) == mensagem
    with pytest.raises(PE.ErroPrompt) as e:
        PE.config_com_prompt(CFG, texto)
    assert str(e.value) == mensagem


OUTRA = dataclasses.replace(CFG, usuario_template="Itens {lista} de {fonte} ({total}).")


@pytest.mark.parametrize("usuario, mensagem", [
    ("{lista} {fonte} {total} {n}",
     "Campo desconhecido no modelo da mensagem do usuário: {n}; os campos são {lista}, {fonte} e {total}."),
    ("{lista} {total}", "O modelo da mensagem do usuário precisa manter o campo {fonte}."),
])
def test_campos_seguem_a_configuracao_recebida(usuario, mensagem):
    """Os campos aceitos e a lista da mensagem vêm do modelo da configuração recebida, nunca de uma lista fixa."""
    assert PE.validar(_p(usuario="{total}{fonte}{lista}"), OUTRA) == _p(usuario="{total}{fonte}{lista}")
    with pytest.raises(PE.ErroPrompt) as e:
        PE.validar(_p(usuario=usuario), OUTRA)
    assert str(e.value) == mensagem


def test_erro_do_prompt_e_um_value_error():
    assert issubclass(PE.ErroPrompt, ValueError)


@pytest.mark.parametrize("texto", [
    LONGO,                                                             # exatamente 20.000
    _p(sistema="Sistema\tcom tabulação"),
    _p(sistema="Chaves {livres} no sistema } {"),                      # o sistema não é formatado
    _p(usuario="{n}{n} {origem} {linhas} {{literal}}"),                 # campo repetido e chave dobrada
    _p(sistema="Acentuação: ção, É, 中文, emoji 🙂"),
    "Sistema.\n" + M + "\n" + USU,                                     # sem linha em branco em volta do marcador
    "\n\nSistema.\n\n\n" + M + "\n\n\n" + USU + "\n",
])
def test_aceitos(texto):
    assert PE.validar(texto, CFG) == texto


def test_crlf_vira_lf_e_conta_depois_da_conversao():
    base = _p()
    assert PE.validar(base.replace("\n", "\r\n"), CFG) == base
    # 20.000 caracteres depois da conversão, mais de 20.000 antes: aceito
    texto = LONGO.replace("\n", "\r\n")
    assert len(texto) > 20000 and PE.validar(texto, CFG) == LONGO


# ---------------------------------------------------------------- divisão e configuração efetiva
@pytest.mark.parametrize("texto, sistema, usuario", [
    (_p(), "Sistema.", USU),
    ("Sistema.\n" + M + "\n" + USU, "Sistema.", USU),
    ("\n\nSistema.  \n\n\n" + M + "\n\n\n  " + USU + "\n", "\n\nSistema.  ", "  " + USU + "\n"),
    (_p(sistema="L1\n\tL2"), "L1\n\tL2", USU),
])
def test_divisao_entre_sistema_e_modelo_da_mensagem(texto, sistema, usuario):
    cfg, sha = PE.config_com_prompt(CFG, texto)
    assert (cfg.sistema_artigo, cfg.sistema_web, cfg.usuario_template) == (sistema, sistema, usuario)
    assert sha == hashlib.sha256(texto.encode("utf-8")).hexdigest()


def test_config_efetiva_muda_so_versao_textos_e_tokens_fixos():
    texto = _p()
    cfg, sha = PE.config_com_prompt(CFG, texto)
    assert cfg.versao == "v2+p" + sha[:12]
    mudou = {k for k in CFG.__dict__ if getattr(cfg, k) != getattr(CFG, k)}
    assert mudou == {"versao", "sistema_artigo", "sistema_web", "usuario_template"}       # texto curto: tokens iguais
    assert CFG.versao == "v2"                                                              # o padrão não muda


@pytest.mark.parametrize("acrescimo, extra", [(0, 0), (1, 1), (3, 1), (4, 2), (34, 10), (35, 11)])
def test_prompt_mais_longo_aumenta_os_tokens_fixos(acrescimo, extra):
    texto = PADRAO + "x" * acrescimo
    if acrescimo == 0:
        texto = PADRAO.replace("Brazilian", "Brazilien", 1)          # mesmo tamanho, texto diferente
    cfg, sha = PE.config_com_prompt(CFG, texto)
    assert sha is not None
    assert cfg.tokens_fixos_por_chamada == CFG.tokens_fixos_por_chamada + extra
    assert extra == max(0, math.ceil(acrescimo / CFG.caracteres_por_token))


def test_prompt_mais_curto_nao_reduz_os_tokens_fixos():
    cfg, _ = PE.config_com_prompt(CFG, _p())
    assert len(_p()) < len(PADRAO) and cfg.tokens_fixos_por_chamada == CFG.tokens_fixos_por_chamada


def test_crlf_e_lf_dao_o_mesmo_sha():
    a = PE.config_com_prompt(CFG, _p())
    b = PE.config_com_prompt(CFG, _p().replace("\n", "\r\n"))
    assert a[1] == b[1] and a[0] == b[0]


# ---------------------------------------------------------------- sha256 e versão
def test_sha256_texto():
    assert PE.sha256_texto("") == hashlib.sha256(b"").hexdigest()
    assert PE.sha256_texto("ção") == hashlib.sha256("ção".encode("utf-8")).hexdigest()


@pytest.mark.parametrize("valor, esperado", [
    ("a" * 64, True), ("0123456789abcdef" * 4, True),
    ("A" * 64, False), ("a" * 63, False), ("a" * 65, False), ("g" * 64, False), (" " + "a" * 63, False),
    ("a" * 64 + "\n", False), ("", False), (None, False), (b"a" * 64, False), (123, False), (["a" * 64], False),
    ({"a": 1}, False), (10 ** 10000, False), ("٠" * 64, False),                # dígitos arábicos não contam
], ids=lambda v: type(v).__name__)
def test_sha256_valido(valor, esperado):
    assert PE.sha256_valido(valor) is esperado


def test_versao_efetiva():
    assert PE.versao_efetiva("v2", "0123456789abcdef" * 4) == "v2+p0123456789ab"
