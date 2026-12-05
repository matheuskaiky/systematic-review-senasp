"""Prompt desta execução na aba Triagem da Nova execução: o editor vem preenchido com o prompt padrão; igual ao padrão, nada
muda; alterado, o texto é conferido pelas regras do domínio, guardado no banco com o login de quem pediu e a execução recebe
--prompt <sha256>; texto inválido recusa a prévia com a mensagem do domínio e não grava nada."""
import dataclasses
import html
import json
import re
import sqlite3
from types import SimpleNamespace

import pytest

import main
from config import triagem_escopo as TE
from config.eixos_tematicos import EIXOS_EXPLORACAO
from dominio import parametros_coleta as PC
from dominio import prompt_execucao as PE
from painel.rotas_extras import execucao_paga_nova as ROTA
from test_painel import demo  # noqa: F401
from test_pagina_execucao_paga_nova import _conceder, _entrar, _montar, _nunca_abre_o_data_real  # noqa: F401
from test_previa_execucao_paga import CODIGO, T_FORMULARIO_INVALIDO, _csrf, _estimativa, _pedidos, _postar, _recusado, _texto
from test_formulario_triagem_painel import BASE, TRIAGEM, URL

CFG = TE.config_vies(EIXOS_EXPLORACAO)
TRIAGEM_P = dataclasses.replace(TRIAGEM, config_prompt=CFG)
PADRAO = PE.texto_padrao(CFG)
ALTERADO = PADRAO + "\nResponda com cuidado redobrado."
ARGS = ["--fonte", "artigos", "--amostra", "5"]
CAMPOS = [("comando", "triar-escopo"), ("fonte", "artigos"), ("amostra", "5")]
DICA = ('<p class="explica">O texto abaixo é o prompt padrão. Se você o alterar, a triagem usa o texto alterado, que fica '
        'guardado no banco; deixado como está, vale o prompt padrão. A linha "===== MODELO DA MENSAGEM DO '
        'USUÁRIO =====" separa as instruções do sistema do modelo da mensagem do usuário, que precisa manter os campos '
        'entre chaves.</p>')


def _crlf(t):
    return t.replace("\n", "\r\n")


def _prompts(copia):
    c = sqlite3.connect(copia)
    try:
        return c.execute("SELECT sha256, texto, versao_base, criado_por FROM prompts_execucao ORDER BY criado_em, sha256").fetchall()
    except sqlite3.OperationalError:
        return []
    finally:
        c.close()


def _fixture(demo, tmp_path, monkeypatch, triagem=TRIAGEM_P, conceder=True, recusa=None):
    vistos = []

    def estimar(argumentos):
        vistos.append(list(argumentos))
        main.validar_argumentos_do_pedido(list(argumentos))
        if recusa:
            raise ValueError(recusa)
        return _estimativa(chamadas=1, custo=0.5)
    cli, contas, ids, copia = _montar(demo, tmp_path, estimar=estimar, triagem=triagem)
    monkeypatch.setattr(ROTA, "gerar_codigo", lambda: CODIGO)
    monkeypatch.setattr(ROTA, "gerar_sal", lambda: "0" * 32)
    if conceder:
        _conceder(contas, ids["maria"])
    _entrar(cli, "maria")
    return SimpleNamespace(cli=cli, contas=contas, ids=ids, copia=copia, vistos=vistos)


@pytest.fixture
def trp(demo, tmp_path, monkeypatch):
    return _fixture(demo, tmp_path, monkeypatch)


# ---------------------------------------------------------------- configuração
def test_opcoes_do_pedido_trazem_a_configuracao_da_triagem_vies():
    assert main.opcoes_triagem_do_pedido().config_prompt == TE.config_vies(EIXOS_EXPLORACAO)


def test_o_padrao_nao_comeca_com_quebra_de_linha():
    # o navegador descarta uma quebra de linha logo depois de <textarea>: um padrão que comece com ela voltaria alterado
    assert not PADRAO.startswith(("\n", "\r"))


def test_opcoes_sem_configuracao_por_padrao():
    assert PC.OpcoesTriagem(fontes=("artigos",), lote_maximo=1, lote_padrao=1, max_custo_padrao_usd=0.1).config_prompt is None


# ---------------------------------------------------------------- a página
def _bloco(r):
    m = re.search(r'\n    <details class="ep-prompt">\n.*?\n    </details>\n', r.text, re.S)
    assert m, "sem o bloco do prompt"
    return m.group(0)


@pytest.mark.parametrize("conceder", [True, False])
def test_editor_preenchido_com_o_prompt_padrao_antes_do_botao(demo, tmp_path, monkeypatch, conceder):  # noqa: F811
    t = _fixture(demo, tmp_path, monkeypatch, conceder=conceder)
    r = t.cli.get(URL + "?aba=triagem")
    assert r.status_code == 200
    bloco = _bloco(r)
    d = "" if conceder else " disabled"
    assert bloco.startswith('\n    <details class="ep-prompt">\n      <summary>Prompt desta execução (opcional)</summary>\n      '
                            + DICA + f'\n      <textarea name="prompt" rows="16" spellcheck="false" aria-label="Prompt desta execução"{d}>')
    corpo = re.search(r'<textarea name="prompt"[^>]*>(.*?)</textarea>', bloco, re.S).group(1)
    assert html.unescape(corpo) == PADRAO
    depois = r.text[r.text.index(bloco) + len(bloco):]
    assert depois.lstrip().startswith('<div class="ep-acoes"><button type="submit" class="botao"' + d + '>Ver a prévia da triagem')
    assert r.text.count('name="prompt"') == 1


def test_sem_configuracao_do_prompt_nao_ha_editor(demo, tmp_path, monkeypatch):  # noqa: F811
    t = _fixture(demo, tmp_path, monkeypatch, triagem=TRIAGEM)
    r = t.cli.get(URL + "?aba=triagem")
    assert r.status_code == 200 and 'name="prompt"' not in r.text and "ep-prompt" not in r.text


def test_aba_de_busca_nao_tem_editor(trp):
    r = trp.cli.get(URL + "?aba=busca")
    assert r.status_code == 200 and 'name="prompt"' not in r.text


# ---------------------------------------------------------------- prévia com o prompt padrão
@pytest.mark.parametrize("campo", [[], [("prompt", PADRAO)], [("prompt", _crlf(PADRAO))]], ids=["ausente", "lf", "crlf"])
def test_prompt_padrao_nao_muda_nada(trp, campo):
    r = _postar(trp.cli, CAMPOS + campo)
    assert r.status_code == 200
    assert trp.vistos == [BASE + ARGS]
    assert _prompts(trp.copia) == []
    assert 'id="prompt-alterado"' not in r.text


# ---------------------------------------------------------------- prévia com o prompt alterado
def test_prompt_alterado_vai_para_o_banco_e_para_o_comando(trp):
    r = _postar(trp.cli, CAMPOS + [("prompt", _crlf(ALTERADO))])
    sha = PE.sha256_texto(ALTERADO)
    esperado = BASE + ARGS + ["--prompt", sha]
    assert r.status_code == 200
    assert trp.vistos == [esperado]
    assert "python main.py " + " ".join(esperado) in _texto(r)
    [(_pid, _uid, estado, argumentos, _est)] = _pedidos(trp.copia)
    assert (estado, json.loads(argumentos)) == ("aguardando_codigo", esperado)
    assert _prompts(trp.copia) == [(sha, ALTERADO, CFG.versao, "maria")]
    versao = PE.versao_efetiva(CFG.versao, sha)
    assert (f'</code></pre>\n<p class="ep-dica" id="prompt-alterado">Esta triagem usa um prompt alterado (versão {versao}); o texto fica '
            f'guardado no banco com o sha256 <code>{sha}</code>.</p>') in r.text


def test_o_mesmo_prompt_duas_vezes_guarda_um_texto_e_dois_pedidos(trp):
    for _ in range(2):
        assert _postar(trp.cli, CAMPOS + [("prompt", ALTERADO)]).status_code == 200
    assert len(_pedidos(trp.copia)) == 2 and len(_prompts(trp.copia)) == 1


def test_prompt_com_outros_campos_da_triagem_fica_no_fim(trp):
    r = _postar(trp.cli, CAMPOS + [("lote", "3"), ("prompt", ALTERADO), ("estratificar", "1")])
    assert r.status_code == 200
    assert trp.vistos == [BASE + ARGS + ["--estratificar", "--lote", "3", "--prompt", PE.sha256_texto(ALTERADO)]]


# ---------------------------------------------------------------- recusas
M_VAZIO = "O prompt está vazio."
M_MARCADOR = ('O prompt precisa ter uma única linha "===== MODELO DA MENSAGEM DO USUÁRIO =====", que separa as instruções do '
              'sistema do modelo da mensagem do usuário.')
M_CAMPO_N = "O modelo da mensagem do usuário precisa manter o campo {n}."
M_CHAVE = "O modelo da mensagem do usuário tem uma chave { ou } sem par; para escrever uma chave, use {{ ou }}."


@pytest.mark.parametrize("texto, motivo", [
    ("", M_VAZIO),
    ("   \r\n  ", M_VAZIO),
    ("Só instruções, sem a linha separadora.", M_MARCADOR),
    (ALTERADO + "\n" + PE.MARCADOR_USUARIO + "\nmais", M_MARCADOR),
    (ALTERADO.replace("{n}", "n"), M_CAMPO_N),
    (ALTERADO + " {", M_CHAVE),
    ("x" * 20001, None),
    (ALTERADO + "\x00", None),
], ids=["vazio", "espacos", "sem-marcador", "dois-marcadores", "sem-campo", "chave", "longo", "controle"])
def test_prompt_invalido_recusa_com_a_mensagem_do_dominio(trp, texto, motivo):
    if motivo is None:
        with pytest.raises(PE.ErroPrompt) as e:
            PE.validar(texto, CFG)
        motivo = str(e.value)
    _recusado(trp, _postar(trp.cli, CAMPOS + [("prompt", texto)]), [motivo])
    assert _prompts(trp.copia) == []


def test_prompt_recusado_pela_estimativa_nao_e_guardado(demo, tmp_path, monkeypatch):  # noqa: F811
    t = _fixture(demo, tmp_path, monkeypatch, recusa="estimativa indisponível")
    r = _postar(t.cli, CAMPOS + [("prompt", ALTERADO)])
    assert t.vistos == [BASE + ARGS + ["--prompt", PE.sha256_texto(ALTERADO)]]      # a estimativa viu o --prompt
    assert "estimativa indisponível" in _texto(r) and "Nada foi gravado nem executado." in _texto(r)
    assert _prompts(t.copia) == [] and _pedidos(t.copia) == [] and 'id="prompt-alterado"' not in r.text


def test_erro_do_formulario_vem_antes_do_prompt(trp):
    r = _postar(trp.cli, [("comando", "triar-escopo"), ("fonte", "artigos"), ("prompt", "")])
    assert r.status_code == 400 and M_VAZIO not in _texto(r)
    assert _prompts(trp.copia) == []


def test_erro_do_formulario_e_dois_prompts_dao_um_motivo_so(trp):
    r = _postar(trp.cli, [("comando", "triar-escopo"), ("fonte", "artigos"), ("prompt", "a"), ("prompt", "b")])
    _recusado(trp, r, [T_FORMULARIO_INVALIDO])


@pytest.mark.parametrize("campos", [
    [("prompt", ALTERADO), ("prompt", ALTERADO)],
    [("prompt", "x" * 40001)],
], ids=["dois-valores", "acima-de-40000"])
def test_formulario_invalido_no_campo_do_prompt(trp, campos):
    _recusado(trp, _postar(trp.cli, CAMPOS + campos), [T_FORMULARIO_INVALIDO])
    assert _prompts(trp.copia) == []


def test_prompt_como_arquivo_e_formulario_invalido(trp):
    dados = {"csrf": _csrf(trp.cli), "comando": "triar-escopo", "fonte": "artigos", "amostra": "5"}
    r = trp.cli.post(URL, data=dados, files={"prompt": ("p.txt", ALTERADO.encode(), "text/plain")}, follow_redirects=False)
    _recusado(trp, r, [T_FORMULARIO_INVALIDO])
    assert _prompts(trp.copia) == []


def test_40000_caracteres_chegam_ao_dominio(trp):
    texto = "x" * 40000
    with pytest.raises(PE.ErroPrompt) as e:
        PE.validar(texto, CFG)
    _recusado(trp, _postar(trp.cli, CAMPOS + [("prompt", texto)]), [str(e.value)])


@pytest.mark.parametrize("texto", [ALTERADO, ""], ids=["alterado", "invalido"])
def test_sem_concessao_o_prompt_nem_e_conferido(demo, tmp_path, monkeypatch, texto):  # noqa: F811
    t = _fixture(demo, tmp_path, monkeypatch, conceder=False)
    r = _postar(t.cli, CAMPOS + [("prompt", texto)])
    assert r.status_code == 403 and _prompts(t.copia) == [] and _pedidos(t.copia) == []
    assert M_VAZIO not in _texto(r) and 'id="prompt-alterado"' not in r.text and "--prompt" not in r.text
    assert "python main.py " + " ".join(BASE + ARGS) in _texto(r)


# ---------------------------------------------------------------- campo ignorado
@pytest.mark.parametrize("campos", [
    [("comando", "academico"), ("termos", "LA1")],
    [("comando", "buscar-literatura"), ("conjunto", "A")],
], ids=["academico", "literatura"])
def test_prompt_ignorado_nas_buscas(trp, campos):
    assert _postar(trp.cli, campos).status_code == 200
    sem = list(trp.vistos)
    trp.vistos.clear()
    assert _postar(trp.cli, campos + [("prompt", ALTERADO)]).status_code == 200
    assert sem != [] and trp.vistos == sem and _prompts(trp.copia) == []


def test_prompt_ignorado_sem_configuracao(demo, tmp_path, monkeypatch):  # noqa: F811
    t = _fixture(demo, tmp_path, monkeypatch, triagem=TRIAGEM)
    r = _postar(t.cli, CAMPOS + [("prompt", ALTERADO)])
    assert r.status_code == 200 and t.vistos == [BASE + ARGS] and _prompts(t.copia) == []


# ---------------------------------------------------------------- âncoras
def test_usa_config_com_prompt_do_dominio(trp, monkeypatch):
    chamadas = []
    original = PE.config_com_prompt
    monkeypatch.setattr(PE, "config_com_prompt", lambda cfg, texto: chamadas.append((cfg, texto)) or original(cfg, texto))
    _postar(trp.cli, CAMPOS + [("prompt", ALTERADO)])
    assert chamadas == [(CFG, ALTERADO)]


def test_usa_o_registro_do_repositorio(trp, monkeypatch):
    from adaptadores.repositorio_sqlite import RepositorioSQLite
    chamadas = []
    original = RepositorioSQLite.registrar_prompt_execucao
    monkeypatch.setattr(RepositorioSQLite, "registrar_prompt_execucao",
                        lambda self, texto, base, por, agora: chamadas.append((texto, base, por)) or original(self, texto, base, por, agora))
    _postar(trp.cli, CAMPOS + [("prompt", _crlf(ALTERADO))])
    assert chamadas == [(ALTERADO, CFG.versao, "maria")]
