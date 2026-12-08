"""Comando `indexar-embeddings`: amostra obrigatória (--limite ou --ids, regra 11 do projeto), teto de custo obrigatório,
estimativa antes de qualquer chamada, execução registrada com a configuração dos vetores, e as mesmas saídas de interrupção,
falha e cota diária das outras etapas pagas. Só no SQLite local. Nenhum teste abre conexão: o simulado gera vetores sem rede."""
import contextlib
import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

import composicao
from adaptadores.repositorio_sqlite import RepositorioSQLite
from config import settings as S

RAIZ = Path(__file__).resolve().parent.parent
M_AMOSTRA = ("Recusado (regra 11 do projeto, busca amostral): informe --limite N ou --ids. A indexação chama a API de "
             "embeddings, que é paga; veja o custo antes, sem chamada, com --estimar.")
M_TETO = "Informe --max-custo (teto em US$): a indexação chama a API de embeddings, que é paga."
M_PRECO = "Preço dos embeddings não configurado em config/settings.py: o custo não pode ser estimado nem limitado."
M_NADA = "Nada a indexar na seleção (já indexados ou sem título)."
L_TOKENS = "Tokens estimados a 3,4 caracteres por token, sem o tokenizador oficial: ordem de grandeza, não valor exato."
L_NADA_FEITO = "Nenhuma chamada foi feita e nada foi gravado."


@pytest.fixture
def cli(ambiente_cli, monkeypatch):
    monkeypatch.setitem(S.OPCOES["sqlite"], "caminho", ambiente_cli / "data" / "real.db")    # nunca o banco da pesquisa
    monkeypatch.setitem(S.OPCOES["local"], "raiz", ambiente_cli / "data" / "raw")
    monkeypatch.delenv("DB_BACKEND", raising=False)
    r = RepositorioSQLite(S.DATA_DIR / "simulado.db")
    r._inserir("artigos", artigo_id=1, chave_dedup="k1", titulo="Policiamento preditivo", snippet="Trecho um")
    r._inserir("artigos", artigo_id=2, chave_dedup="k2", titulo="Reconhecimento facial", snippet=None)
    r._inserir("artigos", artigo_id=3, chave_dedup="k3", titulo="   ", snippet="Trecho três")
    r._inserir("artigo_metadados", artigo_id=2, fonte="crossref", doi="10.1/2", resumo="Resumo dois", titulo_fonte="x",
               ano_fonte=2021, chamada_id=None, criado_em="2026-12-03T12:00:00+00:00")
    r.conn.commit()
    r.fechar()
    return ambiente_cli


def _rodar(monkeypatch, *args):
    import main
    monkeypatch.setattr(sys, "argv", ["main.py", "indexar-embeddings", *args])
    return main.main()


def _banco(sql, *p):
    r = RepositorioSQLite(S.DATA_DIR / "simulado.db")
    try:
        return [tuple(l) for l in r.conn.execute(sql, p).fetchall()]
    finally:
        r.fechar()


def _execucoes():
    return _banco("SELECT run_id, comando, status, config_hash, config_json FROM execucoes ORDER BY rowid")


LOG = re.compile(r"^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d,\d+ \| ")       # linha do registro (log), que pode sair na tela


def _linhas(capsys):
    """O que o comando imprime, sem as linhas do registro."""
    return [l for l in capsys.readouterr().out.splitlines() if not LOG.match(l)]


def _registro(capsys):
    """Tudo o que saiu na tela e no erro padrão (o registro vai para um dos dois)."""
    s = capsys.readouterr()
    return s.out + s.err


# ---------------------------------------------------------------- recusas, na ordem
@pytest.mark.parametrize("args, msg", [
    (["--simulado"], M_AMOSTRA),
    (["--simulado", "--max-custo", "1"], M_AMOSTRA),
    (["--simulado", "--limite", "2"], M_TETO),
    (["--simulado", "--ids", "1,2"], M_TETO),
    (["--simulado", "--lote", "0", "--limite", "2", "--max-custo", "1"], "--lote deve estar entre 1 e 100 (recebido: 0)."),
    (["--simulado", "--lote", "101"], "--lote deve estar entre 1 e 100 (recebido: 101)."),
    (["--simulado", "--lote", "-3", "--estimar"], "--lote deve estar entre 1 e 100 (recebido: -3)."),
    (["--simulado", "--lote", "0", "--max-custo", "1"], "--lote deve estar entre 1 e 100 (recebido: 0)."),
])
def test_recusas_antes_de_abrir_qualquer_coisa(cli, monkeypatch, args, msg):
    tocadas = []
    monkeypatch.setattr(composicao.Fabrica, "embeddings", property(lambda self: tocadas.append(1) or None))
    monkeypatch.setattr(composicao.Fabrica, "repo", property(lambda self: tocadas.append(2) or None))
    with pytest.raises(SystemExit) as e:
        _rodar(monkeypatch, *args)
    assert str(e.value) == msg
    assert tocadas == [] and _execucoes() == []


@pytest.mark.parametrize("preco", [None, 0, 0.0, -1, -0.2, float("nan"), float("inf"), "0.2", True, [0.2]])
@pytest.mark.parametrize("args, esperado", [
    (["--simulado", "--estimar"], M_PRECO), (["--simulado", "--limite", "1", "--max-custo", "1"], M_PRECO),
    (["--simulado", "--lote", "0"], "--lote deve estar entre 1 e 100 (recebido: 0)."),
    (["--simulado"], M_AMOSTRA), (["--simulado", "--limite", "1"], M_TETO),
])
def test_preco_invalido_recusa_depois_das_outras_recusas(cli, monkeypatch, preco, args, esperado):
    monkeypatch.setitem(S.OPCOES, "gemini_embeddings", {**S.OPCOES["gemini_embeddings"], "preco_entrada_por_m": preco})
    tocadas = []
    monkeypatch.setattr(composicao.Fabrica, "embeddings", property(lambda self: tocadas.append(1) or None))
    monkeypatch.setattr(composicao.Fabrica, "repo", property(lambda self: tocadas.append(2) or None))
    with pytest.raises(SystemExit) as e:
        _rodar(monkeypatch, *args)
    assert str(e.value) == esperado and tocadas == [] and _execucoes() == []


@pytest.mark.parametrize("preco", [0.2, 1, 1e-9])
def test_preco_valido_passa(cli, monkeypatch, capsys, preco):
    monkeypatch.setitem(S.OPCOES, "gemini_embeddings", {**S.OPCOES["gemini_embeddings"], "preco_entrada_por_m": preco})
    _rodar(monkeypatch, "--simulado", "--estimar")
    assert _linhas(capsys)[-1] == L_NADA_FEITO


def test_so_no_sqlite(cli, monkeypatch):
    monkeypatch.setenv("DB_BACKEND", "postgres")
    with pytest.raises(SystemExit) as e:
        _rodar(monkeypatch, "--simulado", "--limite", "1", "--max-custo", "1")
    assert str(e.value) == "O comando indexar-embeddings roda só no SQLite local: tire DB_BACKEND=postgres do ambiente."


@pytest.mark.parametrize("args", [
    ["--limite", "2", "--ids", "1"], ["--limite", "0"], ["--limite", "x"], ["--ids", "a,b"], ["--ids", ""],
    ["--limite", "1", "--max-custo", "0"], ["--limite", "1", "--max-custo", "-1"], ["--limite", "1", "--max-custo", "nan"],
    ["--limite", "1", "--max-custo", "inf"], ["--limite", "1", "--lote", "x"], ["--limite", "1", "--lote", "2.5"],
    ["--limite", "1", "--pausa", "-1"], ["--limite", "1", "--pausa", "nan"],
])
def test_argumentos_invalidos_param_no_parser(cli, monkeypatch, capsys, args):
    import main
    chamadas = []
    monkeypatch.setattr(main.embeddings_app, "indexar", lambda *a, **k: chamadas.append(1))
    with pytest.raises(SystemExit) as e:
        _rodar(monkeypatch, "--simulado", *args)
    assert e.value.code == 2 and chamadas == [] and _execucoes() == []
    assert "main.py indexar-embeddings: error: argument --" in capsys.readouterr().err   # o subcomando existe; o erro é do argumento


# ---------------------------------------------------------------- estimativa
def test_estimar_nao_chama_nem_grava(cli, monkeypatch, capsys):
    import main
    from dominio import embeddings as DE
    chamadas = []
    monkeypatch.setattr(main.embeddings_app, "indexar", lambda *a, **k: chamadas.append(1))
    _rodar(monkeypatch, "--simulado", "--estimar")
    tokens = DE.tokens_estimados([(None, "Policiamento preditivo"), (None, "Trecho um"), (None, "Reconhecimento facial"),
                                  (None, "Resumo dois")], 3.4)
    custo = DE.custo_estimado_usd(tokens, S.OPCOES["gemini_embeddings"]["preco_entrada_por_m"])
    assert _linhas(capsys) == [
        "Artigos selecionados: 3 | sem título: 1 | textos já indexados com simulado (768 dimensões): 0 | textos a indexar: 4 "
        "(títulos: 2, resumos: 1, trechos da busca: 1)",
        f"Chamadas: 1 (lote de 100) | tokens estimados: {tokens} | custo estimado: US$ {custo:.4f}",
        L_TOKENS, L_NADA_FEITO]
    assert chamadas == [] and _execucoes() == [] and _banco("SELECT COUNT(*) FROM embeddings") == [(0,)]


@pytest.mark.parametrize("args, sel, chamadas", [(["--limite", "1"], 1, 1), (["--ids", "2,3"], 2, 1),
                                                 (["--lote", "1"], 3, 4), (["--lote", "3"], 3, 2)])   # 4 textos
def test_estimar_respeita_a_selecao_e_o_lote(cli, monkeypatch, capsys, args, sel, chamadas):
    _rodar(monkeypatch, "--simulado", "--estimar", *args)
    linhas = _linhas(capsys)
    assert linhas[0].startswith(f"Artigos selecionados: {sel} |")
    lote = args[1] if args[0] == "--lote" else "100"
    assert linhas[1].startswith(f"Chamadas: {chamadas} (lote de {lote}) |")


# ---------------------------------------------------------------- execução simulada de ponta a ponta
def test_simulado_de_ponta_a_ponta(cli, monkeypatch, capsys):
    _rodar(monkeypatch, "--simulado", "--limite", "2", "--max-custo", "1")
    linhas = _linhas(capsys)
    (run_id, comando, status, h, cfg), = _execucoes()
    assert (comando, status) == ("indexar-embeddings [simulado]", "concluida")
    assert linhas[0] == ("Artigos selecionados: 2 | sem título: 0 | textos já indexados com simulado (768 dimensões): 0 | "
                         "textos a indexar: 4 (títulos: 2, resumos: 1, trechos da busca: 1)")
    assert linhas[1].startswith("Chamadas: 1 (lote de 100) | tokens estimados: ")
    assert linhas[2] == L_TOKENS
    assert linhas[3] == (f"Execução {run_id}: 4 textos indexados em 1 chamadas (0 lotes com falha) | custo US$ 0.0000 "
                         "(teto US$ 1.00)")
    assert L_NADA_FEITO not in linhas
    assert _banco("SELECT artigo_id, campo, modelo, dimensao FROM embeddings ORDER BY embedding_id") == [
        (1, "titulo", "simulado", 768), (1, "trecho", "simulado", 768), (2, "titulo", "simulado", 768),
        (2, "resumo", "simulado", 768)]
    assert _banco("SELECT provedor, etapa, alvo_tipo, alvo_id FROM chamadas WHERE run_id = ?", run_id) == [
        ("simulado", "embeddings_artigos", "lote", "textos:4:1")]
    conteudo = json.loads(cfg)
    assert conteudo["embeddings"] == {"modelo": "simulado", "dimensao": 768, "lote": 100}
    assert h == hashlib.sha256(json.dumps(conteudo, sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()[:12]
    base = json.loads(S.snapshot_config("real")["json"])
    assert {k: v for k, v in conteudo.items() if k != "embeddings"} == base


def test_repetir_o_comando_nao_abre_execucao(cli, monkeypatch, capsys):
    _rodar(monkeypatch, "--simulado", "--limite", "2", "--max-custo", "1")
    capsys.readouterr()
    _rodar(monkeypatch, "--simulado", "--limite", "2", "--max-custo", "1")
    linhas = _linhas(capsys)
    assert linhas[0] == ("Artigos selecionados: 2 | sem título: 0 | textos já indexados com simulado (768 dimensões): 4 | "
                         "textos a indexar: 0 (títulos: 0, resumos: 0, trechos da busca: 0)")
    assert linhas[-1] == M_NADA and len(_execucoes()) == 1


def test_parametros_passados_a_etapa(cli, monkeypatch):
    import main
    vistos = []
    monkeypatch.setattr(main.embeddings_app, "indexar", lambda *a, **k: vistos.append((a, k)) or {
        "lotes": 1, "chamadas": 1, "textos_gravados": 1, "lotes_falhos": 0, "desistencias": 0, "parou_por_custo": False,
        "custo_usd": 0.0})
    _rodar(monkeypatch, "--simulado", "--ids", "2", "--max-custo", "0.5", "--lote", "7", "--pausa", "2.5")
    (a, k), = vistos
    repo, bruto, gerador, run_id, pendentes, lote, teto, preco, cpt = a
    assert [(p["artigo_id"], p["campo"]) for p in pendentes] == [(2, "titulo"), (2, "resumo")]
    assert (lote, teto, cpt) == (7, 0.5, 3.4)
    assert preco == S.OPCOES["gemini_embeddings"]["preco_entrada_por_m"] and gerador.modelo == "simulado"
    assert k["pausa"] == 0.0                                    # simulado nunca espera
    assert set(k) == {"segredos", "pausa", "max_falhas_por_lote"} and k["max_falhas_por_lote"] == 3


def test_comando_real_usa_a_pausa_pedida(cli, monkeypatch):
    import main
    vistos = []

    class G:
        nome, modelo, dimensao = "gemini_embeddings", "gemini-embedding-2", 768
    monkeypatch.setattr(composicao.Fabrica, "embeddings", property(lambda self: G()))
    monkeypatch.setattr(main.embeddings_app, "indexar", lambda *a, **k: vistos.append(k) or {
        "lotes": 1, "chamadas": 1, "textos_gravados": 1, "lotes_falhos": 0, "desistencias": 0, "parou_por_custo": False,
        "custo_usd": 0.0})
    r = RepositorioSQLite(S.OPCOES["sqlite"]["caminho"])
    r._inserir("artigos", artigo_id=1, chave_dedup="k1", titulo="Título")
    r.conn.commit()
    r.fechar()
    _rodar(monkeypatch, "--limite", "1", "--max-custo", "1", "--pausa", "2.5")
    assert vistos[0]["pausa"] == 2.5


def test_roda_dentro_da_trava_de_coleta(cli, monkeypatch):
    import main
    eventos = []

    @contextlib.contextmanager
    def trava(repo):
        eventos.append("entra")
        yield
        eventos.append("sai")
    monkeypatch.setattr(main, "_com_trava_de_coleta", trava)
    monkeypatch.setattr(main.embeddings_app, "indexar", lambda *a, **k: eventos.append("indexa") or {
        "lotes": 1, "chamadas": 1, "textos_gravados": 1, "lotes_falhos": 0, "desistencias": 0, "parou_por_custo": False,
        "custo_usd": 0.0})
    _rodar(monkeypatch, "--simulado", "--limite", "1", "--max-custo", "1")
    assert eventos == ["entra", "indexa", "sai"]


def test_parada_pelo_teto_e_avisada(cli, monkeypatch, capsys):
    import main
    monkeypatch.setattr(main.embeddings_app, "indexar", lambda *a, **k: {
        "lotes": 2, "chamadas": 1, "textos_gravados": 1, "lotes_falhos": 0, "desistencias": 0, "parou_por_custo": True,
        "custo_usd": 0.12345})
    _rodar(monkeypatch, "--simulado", "--limite", "2", "--max-custo", "0.2")
    linhas = _linhas(capsys)
    run_id = _execucoes()[0][0]
    assert linhas[-2:] == [f"Execução {run_id}: 1 textos indexados em 1 chamadas (0 lotes com falha) | custo US$ 0.1235 "
                           "(teto US$ 0.20)",
                           "PARADA pelo teto de custo antes de terminar; os textos restantes seguem sem vetor (ver metricas_run)."]


# ---------------------------------------------------------------- interrupção, falha e cota
def test_interrupcao_marca_interrompida_e_desfaz(cli, monkeypatch, capsys):
    import main

    def interrompe(repo, *a, **k):
        repo._inserir("artigos", artigo_id=50, chave_dedup="k50", titulo="Gravado antes da interrupção")
        raise KeyboardInterrupt
    monkeypatch.setattr(main.embeddings_app, "indexar", interrompe)
    _rodar(monkeypatch, "--simulado", "--limite", "1", "--max-custo", "1")
    assert _execucoes()[0][2] == "interrompida"
    assert _banco("SELECT COUNT(*) FROM artigos WHERE artigo_id = 50") == [(0,)]
    texto = _registro(capsys)
    assert "| WARNING | Interrupted." in texto and f"| INFO | Run {_execucoes()[0][0]}: interrompida" in texto


def test_falha_da_etapa_marca_a_execucao_e_propaga(cli, monkeypatch, capsys):
    import main

    def explode(repo, *a, **k):
        repo._inserir("artigos", artigo_id=51, chave_dedup="k51", titulo="Gravado antes da falha")
        raise RuntimeError("falha de teste")
    monkeypatch.setattr(main.embeddings_app, "indexar", explode)
    with pytest.raises(RuntimeError):
        _rodar(monkeypatch, "--simulado", "--limite", "1", "--max-custo", "1")
    assert _execucoes()[0][2] == "falhou"
    assert _banco("SELECT COUNT(*) FROM artigos WHERE artigo_id = 51") == [(0,)]
    assert "| ERROR | Run failed" in _registro(capsys)
    assert _banco("SELECT finalizado_em IS NOT NULL FROM execucoes") == [(1,)]


def test_cota_diaria_marca_interrompida_e_avisa_sem_retomar(cli, monkeypatch, capsys):
    import main
    from dominio.erros import CotaDiariaEsgotada
    avisos = []
    monkeypatch.setattr(main, "_avisar_cota_diaria", lambda *a: avisos.append(a))

    def cota(*a, **k):
        raise CotaDiariaEsgotada("simulado", "Os textos do lote afetado seguem sem vetor.", 60)
    monkeypatch.setattr(main.embeddings_app, "indexar", cota)
    _rodar(monkeypatch, "--simulado", "--limite", "1", "--max-custo", "1")
    run_id, _, status, _, _ = _execucoes()[0]
    assert status == "interrompida" and avisos == []           # o aviso comum manda usar --retomar, que este comando não tem
    texto = _registro(capsys)
    assert ("| WARNING | Parada pela cota diária da API de embeddings. Rode de novo o mesmo comando depois que a cota "
            "renovar: os textos já indexados são pulados.") in texto
    assert "--retomar" not in texto


# ---------------------------------------------------------------- ajuda
def _ajuda(*args):
    r = subprocess.run([sys.executable, "main.py", *args, "--help"], cwd=RAIZ, capture_output=True, text=True,
                       timeout=120, env={"PYTHON_DOTENV_DISABLED": "1", "PATH": "/usr/bin:/bin"})
    return " ".join(r.stdout.split())


def test_ajuda_do_comando():
    assert ("indexar-embeddings gera vetores de embeddings separados do título e do resumo (ou do trecho da busca) dos "
            "artigos que ainda não os têm com o modelo configurado") in _ajuda()
    texto = _ajuda("indexar-embeddings")
    for trecho in ("--limite LIMITE máximo de artigos nesta execução", "--ids IDS IDs de artigos separados por vírgula",
                   "--estimar mostra artigos, textos, chamadas e custo, sem nenhuma chamada e sem gravar nada",
                   "--lote LOTE textos por chamada, de 1 a 100 (padrão 100)",
                   "--max-custo MAX_CUSTO teto de custo em US$ (obrigatório, salvo com --estimar)",
                   "--pausa PAUSA pausa em segundos após cada chamada (padrão 1.0)"):
        assert trecho in texto, trecho
