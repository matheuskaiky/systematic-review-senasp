"""`triar-escopo --banco vies` com o prompt da execução (D171 (6)): `--prompt-arquivo <caminho>` lê o texto no computador
local e o registra; `--prompt <sha256>` usa um prompt já registrado (é o que o pedido pago leva). O texto igual ao padrão
vale o padrão. A versão efetiva (`v2+p<12 do sha256>`) vai para cada linha da triagem, para a chave de idempotência,
para o que já foi triado e para o hash da configuração; o texto vai para as instruções enviadas ao modelo e para a
configuração gravada da execução."""
import hashlib
import json
import sqlite3
import sys

import pytest

import config.execucao_paga as CEP
import main
from adaptadores import simulados
from composicao import Fabrica, banco_escolhido
from config import triagem_escopo as TE
from config.eixos_tematicos import EIXOS_EXPLORACAO

CFG = TE.config_vies(EIXOS_EXPLORACAO)
M = "===== MODELO DA MENSAGEM DO USUÁRIO ====="
PADRAO = CFG.sistema_artigo + "\n\n" + M + "\n\n" + CFG.usuario_template
SISTEMA = "Instruções novas do sistema.\nResponda no esquema."
USUARIO = "Itens: {n} ({origem}).\n{linhas}"
NOVO = SISTEMA + "\n\n" + M + "\n\n" + USUARIO
SHA = hashlib.sha256(NOVO.encode("utf-8")).hexdigest()
VERSAO = "v2+p" + SHA[:12]
BASE = ["triar-escopo", "--banco", "vies", "--fonte", "referencias", "--amostra", "2"]

T_SO_VIES = "--prompt e --prompt-arquivo valem só com --banco vies."
T_SHA = "--prompt precisa ser o sha256 de um prompt registrado (64 caracteres de 0 a 9 e de a a f)."
T_MARCADOR = ('O prompt precisa ter uma única linha "===== MODELO DA MENSAGEM DO USUÁRIO =====", que separa as '
              "instruções do sistema do modelo da mensagem do usuário.")
T_ARGS = "Os argumentos do pedido não são aceitos pela linha de comando; nada foi executado."
CRIADO = "2026-12-15T12:00:00+00:00"
CONF = "2026-12-15T12:05:00+00:00"


# ---------------------------------------------------------------- ambiente
@pytest.fixture
def cli(ambiente_cli, monkeypatch):
    monkeypatch.setattr(CEP, "EXECUCAO_PAGA_PELO_PAINEL", True)
    monkeypatch.delenv("CLOUD_RUN_EXECUTION", raising=False)
    monkeypatch.delenv("DB_BACKEND", raising=False)
    import config.settings as S
    monkeypatch.setitem(S.OPCOES["sqlite"], "caminho", ambiente_cli / "data" / "busca.db")   # nunca o banco de verdade
    vistos = []

    class Espiao(simulados.POR_PORTA["triador"]):
        def triar(self, grupo, instr):
            vistos.append(instr)
            return super().triar(grupo, instr)
    monkeypatch.setattr(Fabrica, "triador", property(lambda self: Espiao()))

    class _Pasta(type(ambiente_cli)):          # a pasta do teste, com a lista das instruções vistas pelo modelo
        pass
    pasta = _Pasta(ambiente_cli)
    pasta.vistos = vistos
    return pasta


@pytest.fixture
def vies(cli):
    from tests.test_triagem_vies import construir_vies
    (cli / "data" / "vies").mkdir(parents=True, exist_ok=True)
    construir_vies(cli / "data" / "vies" / "busca.db", cli / "data" / "vies" / "raw")
    return cli


def _rodar(monkeypatch, *argv):
    monkeypatch.setattr(sys, "argv", ["main.py", *argv])
    main.main()


def _q(pasta, sql, *p):
    con = sqlite3.connect(pasta / "data" / "vies" / "busca.db")
    try:
        return [tuple(x) for x in con.execute(sql, p).fetchall()]
    finally:
        con.close()


def _arquivo(pasta, texto, nome="prompt.txt", dados=None):
    f = pasta / nome
    f.write_bytes(dados if dados is not None else texto.encode("utf-8"))
    return str(f)


def _execucoes(pasta):
    return _q(pasta, "SELECT run_id, config_hash, config_json FROM execucoes WHERE comando LIKE 'triar-escopo%' "
                     "ORDER BY iniciado_em, run_id")


def _config_padrao():
    """(hash, configuração) da triagem do vies com o prompt padrão, calculados dentro do banco vies, como o comando faz."""
    with banco_escolhido("vies"):
        return main._config_triagem_run(10, CFG, "vies")


def _registrar(pasta, texto, sha=None, base="v2"):
    """Põe um prompt direto na tabela (para os testes de `--prompt`)."""
    sha = sha or hashlib.sha256(texto.encode("utf-8")).hexdigest()
    con = sqlite3.connect(pasta / "data" / "vies" / "busca.db")
    con.execute("INSERT INTO prompts_execucao (sha256, texto, versao_base, criado_por, criado_em) VALUES (?, ?, ?, ?, ?)",
                (sha, texto, base, "ana", CRIADO))
    con.commit()
    con.close()
    return sha


# ---------------------------------------------------------------- recusas (tabela: argumentos -> mensagem exata)
@pytest.mark.parametrize("argv, mensagem", [
    (["triar-escopo", "--fonte", "artigos", "--amostra", "1", "--prompt", "a" * 64], T_SO_VIES),
    (["triar-escopo", "--fonte", "artigos", "--amostra", "1", "--prompt-arquivo", "x.txt"], T_SO_VIES),
    (["triar-escopo", "--fonte", "referencias", "--estimar", "--prompt", "abc"], T_SO_VIES),          # banco antes do resto
    (["triar-escopo", "--banco", "real", "--fonte", "artigos", "--estimar", "--prompt", "a" * 64], T_SO_VIES),
    (BASE + ["--prompt", "abc"], T_SHA),
    (BASE + ["--prompt", "A" * 64], T_SHA),
    (BASE + ["--prompt", "a" * 63], T_SHA),
    (BASE + ["--prompt", "a" * 65], T_SHA),
    (BASE + ["--prompt", ""], T_SHA),
    (BASE + ["--prompt", " " + "a" * 64], T_SHA),
    (["triar-escopo", "--banco", "vies", "--fonte", "web", "--prompt", "abc"], T_SHA),               # o sha antes da fonte
])
def test_recusas_antes_de_abrir_o_banco(argv, mensagem, cli, monkeypatch):
    with pytest.raises(SystemExit) as e:
        _rodar(monkeypatch, *argv)
    assert str(e.value) == mensagem
    assert not (cli / "data" / "vies" / "busca.db").exists() and not (cli / "data" / "busca.db").exists()


def test_as_duas_opcoes_juntas_sao_recusadas_pelo_parser(cli, monkeypatch):
    with pytest.raises(SystemExit) as e:
        _rodar(monkeypatch, *BASE, "--prompt", "a" * 64, "--prompt-arquivo", "x.txt")
    assert e.value.code == 2


@pytest.mark.parametrize("caso, mensagem", [
    ("ausente", "Não foi possível ler o arquivo do prompt: {c}"),
    ("pasta", "Não foi possível ler o arquivo do prompt: {c}"),
    ("latin1", "O arquivo do prompt não está em UTF-8: {c}"),
    ("sem_marcador", T_MARCADOR),
    ("bom", "O prompt tem um caractere não permitido (U+FEFF) na linha 1; só são aceitos quebra de linha e tabulação."),
    ("vazio", "O prompt está vazio."),
])
def test_recusas_do_arquivo(caso, mensagem, vies, monkeypatch):
    c = {"ausente": lambda: str(vies / "nao_existe.txt"),
         "pasta": lambda: str(vies),
         "latin1": lambda: _arquivo(vies, None, dados=NOVO.encode("latin-1", "replace")),
         "sem_marcador": lambda: _arquivo(vies, "Só o sistema {n} {origem} {linhas}"),
         "bom": lambda: _arquivo(vies, None, dados=b"\xef\xbb\xbf" + NOVO.encode("utf-8")),
         "vazio": lambda: _arquivo(vies, "")}[caso]()
    with pytest.raises(SystemExit) as e:
        _rodar(monkeypatch, *BASE, "--prompt-arquivo", c)
    assert str(e.value) == mensagem.format(c=c)
    assert _execucoes(vies) == [] and _q(vies, "SELECT COUNT(*) FROM prompts_execucao") == [(0,)]


def test_o_prompt_e_conferido_antes_da_regra_11(vies, monkeypatch):
    f = _arquivo(vies, "sem marcador {n}")
    with pytest.raises(SystemExit) as e:
        _rodar(monkeypatch, "triar-escopo", "--banco", "vies", "--fonte", "referencias", "--prompt-arquivo", f)
    assert str(e.value) == T_MARCADOR


def test_prompt_desconhecido_e_recusado_sem_criar_execucao(vies, monkeypatch):
    with pytest.raises(SystemExit) as e:
        _rodar(monkeypatch, *BASE, "--prompt", "b" * 64)
    assert str(e.value) == f"Prompt não encontrado no banco: {'b' * 64}."
    assert _execucoes(vies) == [] and vies.vistos == []


@pytest.mark.parametrize("texto, sha, motivo", [
    ("sem marcador", None, T_MARCADOR),
    (NOVO, "c" * 64, "o sha256 do texto não confere."),
    (SISTEMA + "\n" + M + "\n{n} {linhas}", None, "O modelo da mensagem do usuário precisa manter o campo {origem}."),
])
def test_prompt_guardado_invalido_e_recusado(texto, sha, motivo, vies, monkeypatch):
    sha = _registrar(vies, texto, sha)
    with pytest.raises(SystemExit) as e:
        _rodar(monkeypatch, *BASE, "--prompt", sha)
    assert str(e.value) == f"O prompt {sha} guardado no banco é inválido: {motivo}"
    assert _execucoes(vies) == [] and vies.vistos == []


# ---------------------------------------------------------------- execução com prompt alterado
def test_prompt_do_arquivo_e_usado_registrado_e_gravado(vies, monkeypatch, capsys):
    f = _arquivo(vies, NOVO)
    _rodar(monkeypatch, *BASE, "--prompt-arquivo", f)
    assert f"Prompt alterado: sha256 {SHA} | versão {VERSAO}" in capsys.readouterr().out.splitlines()
    assert [(i.versao, i.sistema) for i in vies.vistos] == [(VERSAO, SISTEMA)]
    assert vies.vistos[0].usuario.startswith("Itens: 2 (web pages found by web searches in Portuguese).\n{")
    assert _q(vies, "SELECT DISTINCT prompt_versao FROM triagem_escopo") == [(VERSAO,)]
    assert _q(vies, "SELECT COUNT(*) FROM triagem_escopo") == [(2,)]
    linhas = _q(vies, "SELECT sha256, texto, versao_base, criado_por FROM prompts_execucao")
    assert linhas == [(SHA, NOVO, "v2", None)]
    [(run, h, cj)] = _execucoes(vies)
    te = json.loads(cj)["triagem_escopo"]
    assert (te["versao"], te["sistema_artigo"], te["sistema_web"], te["usuario_template"]) == (VERSAO, SISTEMA, SISTEMA, USUARIO)
    assert h != _config_padrao()[0]


def test_arquivo_com_quebras_crlf_tem_o_mesmo_sha(vies, monkeypatch):
    f = _arquivo(vies, None, dados=NOVO.replace("\n", "\r\n").encode("utf-8"))
    _rodar(monkeypatch, *BASE, "--prompt-arquivo", f)
    assert _q(vies, "SELECT sha256, texto FROM prompts_execucao") == [(SHA, NOVO)]


def test_arquivo_igual_ao_padrao_vale_o_padrao(vies, monkeypatch, capsys):
    _rodar(monkeypatch, *BASE)
    [(_, h_sem, cj_sem)] = _execucoes(vies)
    capsys.readouterr()
    _rodar(monkeypatch, *BASE, "--refazer", "--prompt-arquivo", _arquivo(vies, PADRAO))
    saida = capsys.readouterr().out.splitlines()
    assert "O prompt do arquivo é igual ao padrão: vale o prompt padrão (versão v2)." in saida
    assert not any(l.startswith("Prompt alterado") for l in saida)
    (_, h1, cj1), (_, h2, cj2) = _execucoes(vies)
    assert h1 == h2 == h_sem and cj1 == cj2                         # hash e configuração iguais aos de sem a opção
    assert _q(vies, "SELECT DISTINCT prompt_versao FROM triagem_escopo") == [("v2",)]
    assert _q(vies, "SELECT COUNT(*) FROM prompts_execucao") == [(0,)]
    assert {i.versao for i in vies.vistos} == {"v2"} and {i.sistema for i in vies.vistos} == {CFG.sistema_artigo}


def test_sem_opcao_o_hash_continua_o_de_hoje(vies, monkeypatch):
    _rodar(monkeypatch, *BASE)
    [(_, h, cj)] = _execucoes(vies)
    assert (h, cj) == _config_padrao()


def test_ja_triado_com_o_padrao_e_triado_de_novo_com_o_prompt_novo_e_so_uma_vez(vies, monkeypatch, capsys):
    _rodar(monkeypatch, *BASE)                                                 # 2 itens com v2
    f = _arquivo(vies, NOVO)
    _rodar(monkeypatch, *BASE, "--prompt-arquivo", f)                          # os mesmos 2 com o prompt novo
    assert sorted(_q(vies, "SELECT prompt_versao, COUNT(*) FROM triagem_escopo GROUP BY prompt_versao")) == \
        sorted([("v2", 2), (VERSAO, 2)])
    capsys.readouterr()
    _rodar(monkeypatch, *BASE, "--prompt-arquivo", f)                          # de novo: nada a triar
    assert "Nada a triar: todos os itens da seleção já têm triagem com este prompt (use --refazer para repetir)." in \
        capsys.readouterr().out
    _rodar(monkeypatch, *BASE, "--prompt", SHA)                                # pelo sha: a mesma versão
    assert "Nada a triar" in capsys.readouterr().out
    assert len(vies.vistos) == 2 and len(_execucoes(vies)) == 2
    assert _q(vies, "SELECT COUNT(*) FROM prompts_execucao") == [(1,)]


def test_estimar_mostra_a_versao_e_nao_grava(vies, monkeypatch, capsys):
    _rodar(monkeypatch, *BASE, "--estimar", "--prompt-arquivo", _arquivo(vies, NOVO))
    saida = capsys.readouterr().out
    assert f"Triagem de escopo (prompt {VERSAO}) | fonte: referencias" in saida
    assert _execucoes(vies) == [] and _q(vies, "SELECT COUNT(*) FROM prompts_execucao") == [(0,)]


def test_estimar_com_prompt_registrado_mostra_a_versao_e_nao_grava(vies, monkeypatch, capsys):
    _registrar(vies, NOVO)
    antes = _q(vies, "SELECT * FROM prompts_execucao")
    _rodar(monkeypatch, *BASE, "--estimar", "--prompt", SHA)
    saida = capsys.readouterr().out.splitlines()
    assert f"Prompt alterado: sha256 {SHA} | versão {VERSAO}" in saida
    assert f"Triagem de escopo (prompt {VERSAO}) | fonte: referencias" in saida
    assert _execucoes(vies) == [] and vies.vistos == [] and _q(vies, "SELECT * FROM prompts_execucao") == antes
    assert _q(vies, "SELECT COUNT(*) FROM triagem_escopo") == [(0,)]


def test_estimar_com_prompt_desconhecido_e_recusado_e_nao_grava(vies, monkeypatch):
    with pytest.raises(SystemExit) as e:
        _rodar(monkeypatch, *BASE, "--estimar", "--prompt", "e" * 64)
    assert str(e.value) == f"Prompt não encontrado no banco: {'e' * 64}."
    assert _execucoes(vies) == [] and vies.vistos == [] and _q(vies, "SELECT COUNT(*) FROM prompts_execucao") == [(0,)]
    assert _q(vies, "SELECT COUNT(*) FROM triagem_escopo") == [(0,)]


def test_nada_a_triar_nao_registra(vies, monkeypatch, capsys):
    _rodar(monkeypatch, *BASE, "--prompt-arquivo", _arquivo(vies, NOVO))
    con = sqlite3.connect(vies / "data" / "vies" / "busca.db")
    con.execute("DELETE FROM prompts_execucao")
    con.commit()
    con.close()
    _rodar(monkeypatch, *BASE, "--prompt-arquivo", _arquivo(vies, NOVO))
    assert "Nada a triar" in capsys.readouterr().out
    assert _q(vies, "SELECT COUNT(*) FROM prompts_execucao") == [(0,)]


def test_prompt_registrado_pelo_sha(vies, monkeypatch, capsys):
    _registrar(vies, NOVO)
    _rodar(monkeypatch, *BASE, "--prompt", SHA)
    assert f"Prompt alterado: sha256 {SHA} | versão {VERSAO}" in capsys.readouterr().out.splitlines()
    assert [(i.versao, i.sistema) for i in vies.vistos] == [(VERSAO, SISTEMA)]
    assert _q(vies, "SELECT DISTINCT prompt_versao FROM triagem_escopo") == [(VERSAO,)]
    assert _q(vies, "SELECT criado_por FROM prompts_execucao") == [("ana",)]              # nada regravado


def test_a_versao_usa_a_base_atual_e_nao_a_guardada(vies, monkeypatch):
    _registrar(vies, NOVO, base="v1")
    _rodar(monkeypatch, *BASE, "--prompt", SHA)
    assert [i.versao for i in vies.vistos] == [VERSAO]


def test_prompt_guardado_igual_ao_padrao_vale_o_padrao(vies, monkeypatch):
    sha = _registrar(vies, PADRAO)
    _rodar(monkeypatch, *BASE, "--prompt", sha)
    assert [i.versao for i in vies.vistos] == ["v2"]
    [(_, h, _)] = _execucoes(vies)
    assert h == _config_padrao()[0]


def test_o_prompt_vem_do_dominio(vies, monkeypatch):
    """A CLI usa `dominio.prompt_execucao.config_com_prompt`, sem regra própria."""
    from dominio import prompt_execucao as PE
    chamadas = []
    original = PE.config_com_prompt

    def espiao(config, texto):
        chamadas.append(texto)
        return original(config, texto)
    monkeypatch.setattr(PE, "config_com_prompt", espiao)
    _rodar(monkeypatch, *BASE, "--prompt-arquivo", _arquivo(vies, NOVO))
    assert chamadas == [NOVO]


# ---------------------------------------------------------------- pedido pago
@pytest.mark.parametrize("extra", [["--prompt", "a" * 64], ["--prompt", SHA]])
def test_pedido_aceita_prompt_pelo_sha(extra):
    ns = main.validar_argumentos_do_pedido(BASE + extra)
    assert ns.prompt == extra[1] and ns.prompt_arquivo is None


@pytest.mark.parametrize("extra", [
    ["--prompt-arquivo", "/tmp/x.txt"],
    ["--prompt-arquivo", "x.txt"],
    ["--prompt", "abc"],
    ["--prompt", "A" * 64],
    ["--prompt", ""],
    ["--prompt", "a" * 64, "--prompt-arquivo", "x.txt"],
    ["--prompt"],
])
def test_pedido_recusa_arquivo_e_sha_mal_formado(extra):
    assert main.validar_argumentos_do_pedido(BASE + ["--prompt", SHA]).prompt == SHA     # a opção existe
    with pytest.raises(ValueError) as e:
        main.validar_argumentos_do_pedido(BASE + extra)
    assert str(e.value) == T_ARGS


def test_estimativa_do_pedido_com_prompt_e_a_mesma(monkeypatch):
    assert main.estimativa_do_pedido(BASE + ["--prompt", SHA]) == main.estimativa_do_pedido(BASE)


def _repo_vies():
    with banco_escolhido("vies"):
        return Fabrica().repo


def _novo_pedido(argumentos):
    r = _repo_vies()
    try:
        pid = r.criar_pedido_execucao_paga(usuario_id=7, login="u7", banco="vies", argumentos=list(argumentos),
                                           estimativa_usd=0.5, codigo="ABCD2345", codigo_sal="ab" * 16, agora=CRIADO)
        res = r.confirmar_pedido_execucao_paga(pedido_id=pid, usuario_id=7, digitado="ABCD2345", agora=CONF,
                                               chave_geral=True, estado_concessao="vigente", teto_execucao_usd=1.0,
                                               limite_mensal_usuario_usd=5.0, teto_mensal_global_usd=20.0)
        assert res["resultado"] == "confirmado"
        return pid
    finally:
        r.fechar()


def _ver(pid):
    r = _repo_vies()
    try:
        p = r.pedido_execucao_paga(pid)
        hist = [(h["de_estado"], h["para_estado"], h["detalhe"]) for h in r.historico_pedido_execucao_paga(pid)]
        return p["estado"], p["run_id"], hist
    finally:
        r.fechar()


def test_executar_pedido_com_prompt_registrado(vies, monkeypatch):
    _registrar(vies, NOVO)
    pid = _novo_pedido(BASE + ["--prompt", SHA])
    _rodar(monkeypatch, "executar-pedido", "--pedido", str(pid))
    estado, run, _ = _ver(pid)
    assert estado == "concluido" and run is not None
    assert _q(vies, "SELECT DISTINCT prompt_versao FROM triagem_escopo WHERE run_id = ?", run) == [(VERSAO,)]
    assert [(i.versao, i.sistema) for i in vies.vistos] == [(VERSAO, SISTEMA)]


def test_executar_pedido_com_prompt_desconhecido_falha_o_pedido_sem_execucao(vies, monkeypatch):
    pid = _novo_pedido(BASE + ["--prompt", "d" * 64])
    msg = f"Prompt não encontrado no banco: {'d' * 64}."
    with pytest.raises(SystemExit) as e:
        _rodar(monkeypatch, "executar-pedido", "--pedido", str(pid))
    assert str(e.value) == msg
    estado, run, hist = _ver(pid)
    assert estado == "falhou" and run is None and hist[-1] == ("em_execucao", "falhou", msg)
    assert _execucoes(vies) == [] and vies.vistos == []


def test_executar_pedido_com_arquivo_e_recusado(vies, monkeypatch):
    f = _arquivo(vies, NOVO)
    pid = _novo_pedido(BASE + ["--prompt-arquivo", f])
    with pytest.raises(SystemExit) as e:
        _rodar(monkeypatch, "executar-pedido", "--pedido", str(pid))
    assert str(e.value) == T_ARGS
    estado, _, _ = _ver(pid)
    assert estado == "falhou" and _execucoes(vies) == [] and vies.vistos == []
    assert _q(vies, "SELECT COUNT(*) FROM prompts_execucao") == [(0,)]
