"""Vitrine pública preliminar da rsl no painel: com o interruptor ligado, quem não entrou lê uma lista fechada de páginas, sempre
com o aviso de resultados preliminares; todo o resto continua levando à entrada. Desligado, nada muda."""
import re
import shutil
import sqlite3
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient

from adaptadores.bruto_local import BrutoLocal
from adaptadores.contas_sqlite import ContasSQLite
from adaptadores.leitura_sqlite import LeituraPainelSQLite
from adaptadores.repositorio_sqlite import RepositorioSQLite
from adaptadores.simulados import EmbeddingsSimulado
from config import consultas as C, vocabulario as V
from dominio import autenticacao as A, vitrine_rsl as VT
from painel.app import Contexto, criar_app
from test_divulgacao_acesso import _leitura_do_visitante, _vai_para_a_entrada
from test_pagina_execucao_paga_nova import SENHA, _entrar, _nunca_abre_o_data_real  # noqa: F401
from test_painel import demo  # noqa: F401

AGORA = datetime.now(timezone.utc).isoformat()
NAO_DIVULGADO = "Resultados automatizados ainda não divulgados."
REVISOR = "Ana Revisora"


class _Gerador(EmbeddingsSimulado):
    chamadas = 0

    def gerar(self, entradas, tarefa):
        type(self).chamadas += 1
        return super().gerar(entradas, tarefa)


def _montar(demo, tmp_path, vitrine=True, banco="vies", autenticacao=True, permissoes_visitante=None):  # noqa: F811
    db, raw = demo
    tmp_path.mkdir(parents=True, exist_ok=True)
    copia = tmp_path / "demo.db"
    shutil.copy(db, copia)
    con = sqlite3.connect(copia)
    con.execute("UPDATE triagem SET decisao = 'incluir', revisor = ?, revisado_em = '2026-10-01T00:00:00+00:00', "
                "motivo = 'motivo da inclusão'", (REVISOR,))
    con.execute("INSERT OR IGNORE INTO triagem_revisoes (artigo_id, revisor, decisao, importado_em) "
                "SELECT artigo_id, ?, 'incluir', '2026-10-01T00:00:00+00:00' FROM artigos", (REVISOR,))
    con.commit()
    con.close()
    ctx = Contexto(banco=banco, nome_banco=copia.name, somente_leitura=False, pasta_backup=tmp_path / "b", ufs=dict(C.UFS),
                   status_permitidos=set(V.STATUS) | set(V.STATUS_FINAL_EXTRA), status_definicoes=dict(V.STATUS),
                   hosts_permitidos=("testserver",), autenticacao=autenticacao, vitrine=vitrine,
                   busca_sentido_limite=200, busca_sentido_config=("hcfg", '{"operacao": "buscar-por-sentido"}'))
    contas = ContasSQLite(tmp_path / "contas.db") if autenticacao else None
    if contas is not None:
        contas.garantir_padrao()
        contas.definir_admin("chefe", "Chefe", A.hash_senha(SENHA), AGORA)
        if permissoes_visitante is not None:
            with contas._conexao() as conn:
                gid = conn.execute("SELECT grupo_id FROM grupos WHERE nome = ?", (A.GRUPO_VISITANTE,)).fetchone()[0]
            contas.definir_permissoes(gid, set(permissoes_visitante))
    _Gerador.chamadas = 0
    app = criar_app(LeituraPainelSQLite(copia), lambda: RepositorioSQLite(copia), BrutoLocal(raw), ctx,
                    **({"contas": contas} if contas else {}), executor=object(), gerador_embeddings=_Gerador(8))
    return TestClient(app), contas, copia


def _exemplo(rota):
    return rota          # `_leitura_do_visitante` já troca cada {parametro} por 1


def _liberada(rota):
    sem_consulta, _, consulta = rota.partition("?")
    secoes = re.findall(r"secao=([^&]*)", consulta)
    return VT.decisao("GET", sem_consulta, secoes) == "liberada"


def _links(html):
    return re.findall(r'href="(/[^"#]*)', html)


# ---------------------------------------------------------------- desligada: nada muda
@pytest.mark.parametrize("metodo", ["GET", "HEAD"])
def test_desligada_tudo_vai_para_a_entrada(demo, tmp_path, metodo):  # noqa: F811
    cli, _, _ = _montar(demo, tmp_path, vitrine=False)
    ruins = [r for r in _leitura_do_visitante() if not _vai_para_a_entrada(cli.request(metodo, r, follow_redirects=False))]
    assert ruins == []


def test_o_padrao_do_contexto_e_desligado():
    assert Contexto.__dataclass_fields__["vitrine"].default is False


# ---------------------------------------------------------------- ligada: só a lista
@pytest.mark.parametrize("banco", ["real", "demo", "simulado"])
def test_ligada_em_outro_banco_nao_abre_nada(demo, tmp_path, banco):  # noqa: F811
    cli, _, _ = _montar(demo, tmp_path, banco=banco)
    ruins = [r for r in _leitura_do_visitante() if not _vai_para_a_entrada(cli.request("GET", r, follow_redirects=False))]
    assert ruins == []


def test_ligada_abre_so_a_lista_e_o_resto_vai_para_a_entrada(demo, tmp_path):  # noqa: F811
    cli, _, _ = _montar(demo, tmp_path)
    erros = []
    abertas = 0
    for rota in _leitura_do_visitante():
        r = cli.get(rota, follow_redirects=False)
        if _liberada(rota):
            abertas += 1
            if _vai_para_a_entrada(r) or r.status_code not in (200, 404):
                erros.append((rota, r.status_code))
        elif not _vai_para_a_entrada(r):
            erros.append((rota, r.status_code))
    assert erros == [] and abertas >= 10


PRINCIPAIS = ["/", "/sobre", "/metodologia", "/literatura", "/literatura/prisma", "/literatura/artigos", "/literatura/buscar",
              "/literatura/referencias", "/observatorio", "/observatorio/obras", "/analises"]


@pytest.mark.parametrize("rota", PRINCIPAIS + [f"/analises?secao={s}" for s in ("panorama", "tipos", "temas", "tempo", "consultas", "web")])
def test_as_paginas_principais_abrem_com_200(demo, tmp_path, rota):  # noqa: F811
    cli, _, _ = _montar(demo, tmp_path)
    r = cli.get(rota, follow_redirects=False)
    assert r.status_code == 200, (rota, r.status_code, r.headers.get("location"))


def test_artigo_do_demo_abre(demo, tmp_path):  # noqa: F811
    cli, _, copia = _montar(demo, tmp_path)
    aid = sqlite3.connect(copia).execute("SELECT MIN(artigo_id) FROM artigos").fetchone()[0]
    assert cli.get(f"/literatura/artigos/{aid}", follow_redirects=False).status_code == 200
    assert cli.get(f"/literatura/artigos/{aid}/parecidas", follow_redirects=False).status_code in (200, 404)


@pytest.mark.parametrize("metodo", ["POST", "PUT", "DELETE", "PATCH"])
@pytest.mark.parametrize("rota", ["/literatura/buscar/sentido", "/termos/novo", "/", "/literatura/artigos/1", "/nova-execucao"])
def test_visitante_nunca_escreve(demo, tmp_path, metodo, rota):  # noqa: F811
    cli, _, copia = _montar(demo, tmp_path)
    antes = sqlite3.connect(copia).execute("SELECT (SELECT COUNT(*) FROM execucoes), (SELECT COUNT(*) FROM triagem_revisoes)").fetchone()
    r = cli.request(metodo, rota, data={"frase": "viés algorítmico"}, follow_redirects=False)
    assert not (200 <= r.status_code < 300)
    assert sqlite3.connect(copia).execute("SELECT (SELECT COUNT(*) FROM execucoes), (SELECT COUNT(*) FROM triagem_revisoes)").fetchone() == antes
    assert _Gerador.chamadas == 0


def test_a_busca_por_palavras_abre_e_a_por_sentido_nunca_paga(demo, tmp_path):  # noqa: F811
    cli, _, _ = _montar(demo, tmp_path)
    r = cli.get("/literatura/buscar?q=viés", follow_redirects=False)
    assert r.status_code == 200 and "Por sentido" not in r.text and "/literatura/buscar/sentido" not in r.text
    cli.get("/literatura/buscar?aba=sentido&q=viés algorítmico", follow_redirects=False)
    assert _Gerador.chamadas == 0


# ---------------------------------------------------------------- aviso de resultados preliminares
def test_aviso_em_toda_pagina_liberada(demo, tmp_path):  # noqa: F811
    cli, _, _ = _montar(demo, tmp_path)
    sem = []
    for rota in PRINCIPAIS + ["/analises?secao=tipos"]:
        t = cli.get(rota).text
        if t.count(VT.AVISO_PRELIMINAR) != 1:
            sem.append((rota, t.count(VT.AVISO_PRELIMINAR)))
    assert sem == []


def test_o_aviso_vem_antes_do_conteudo(demo, tmp_path):  # noqa: F811
    t = TestClient.get(_montar(demo, tmp_path)[0], "/literatura/artigos").text
    assert t.index(VT.AVISO_PRELIMINAR) < t.index('<main id="conteudo"') + t[t.index('<main id="conteudo"'):].index("<h1")


def test_sem_aviso_para_quem_entrou(demo, tmp_path):  # noqa: F811
    cli, contas, _ = _montar(demo, tmp_path)
    _entrar(cli, "chefe")
    assert VT.AVISO_PRELIMINAR not in cli.get("/literatura/artigos").text


def test_sem_aviso_com_o_interruptor_desligado(demo, tmp_path):  # noqa: F811
    cli, _, _ = _montar(demo, tmp_path, vitrine=False)
    assert VT.AVISO_PRELIMINAR not in cli.get("/entrar").text


def test_sem_login_no_painel_local_nao_ha_aviso(demo, tmp_path):  # noqa: F811
    cli, _, _ = _montar(demo, tmp_path, autenticacao=False)
    assert VT.AVISO_PRELIMINAR not in cli.get("/literatura/artigos").text


# ---------------------------------------------------------------- o que o público não pode ver
@pytest.mark.parametrize("permissoes", [None, {"ver_painel", "ver_nomes_revisores"}, {"ver_painel", "ver_chamadas"},
                                         {"ver_painel", "ver_nomes_revisores", "ver_chamadas"}])
def test_nenhuma_pagina_mostra_nome_de_revisor_custo_ou_link_restrito(demo, tmp_path, permissoes):  # noqa: F811
    cli, _, copia = _montar(demo, tmp_path, permissoes_visitante=permissoes)
    aid = sqlite3.connect(copia).execute("SELECT MIN(artigo_id) FROM artigos").fetchone()[0]
    rid = sqlite3.connect(copia).execute("SELECT COALESCE(MIN(referencia_id), 1) FROM referencias_web").fetchone()[0]
    rotas = PRINCIPAIS + [f"/literatura/artigos/{aid}", f"/literatura/artigos/{aid}/parecidas", f"/literatura/referencias/web/{rid}"] + \
        [f"/analises?secao={s}" for s in ("panorama", "tipos", "temas", "tempo", "consultas", "web")]
    achados = []
    for rota in rotas:
        r = cli.get(rota, follow_redirects=False)
        if r.status_code != 200:
            continue
        t = r.text
        for marca in (REVISOR, "US$", "Créditos", "csrf-restrito"):
            if marca in t:
                achados.append((rota, marca))
        for link in _links(t):
            caminho = link.split("?")[0]
            if caminho.endswith(".xlsx") or caminho.startswith(("/chamadas", "/execucoes", "/nova-execucao", "/conta", "/termos",
                                                                 "/validacao", "/classificadores", "/estatisticas-usuarios",
                                                                 "/usuarios", "/grupos", "/auditoria")):
                achados.append((rota, link))
    assert achados == []


def test_sem_ver_painel_no_visitante_a_vitrine_fica_fechada(demo, tmp_path):  # noqa: F811
    cli, _, _ = _montar(demo, tmp_path, permissoes_visitante=set())
    ruins = [r for r in _leitura_do_visitante() if not _vai_para_a_entrada(cli.get(r, follow_redirects=False))]
    assert ruins == [] or all(r in ("/entrar",) for r in ruins)


def test_a_secao_ferramentas_da_analises_fica_fechada(demo, tmp_path):  # noqa: F811
    cli, _, _ = _montar(demo, tmp_path)
    assert _vai_para_a_entrada(cli.get("/analises?secao=ferramentas", follow_redirects=False))
    assert _vai_para_a_entrada(cli.get("/analises?secao=panorama&secao=ferramentas", follow_redirects=False))
    assert _vai_para_a_entrada(cli.get("/analises?secao=ferramentas&secao=panorama", follow_redirects=False))
    assert cli.get("/analises?secao=panorama", follow_redirects=False).status_code == 200


def test_as_abas_do_menu_nao_levam_a_paginas_fechadas(demo, tmp_path):  # noqa: F811
    cli, _, _ = _montar(demo, tmp_path)
    fechados = []
    for rota in PRINCIPAIS:
        for link in _links(cli.get(rota).text):
            if link.startswith(("/static", "/entrar", "/sair")):
                continue
            sem_consulta, _, consulta = link.partition("?")
            secoes = re.findall(r"secao=([^&]*)", consulta)
            if VT.decisao("GET", sem_consulta, secoes) != "liberada":
                fechados.append((rota, link))
    assert fechados == []


# ---------------------------------------------------------------- o conteúdo do modelo aparece, com o aviso
def test_inicio_prisma_e_metodologia_mostram_o_que_o_modelo_fez(demo, tmp_path):  # noqa: F811
    cli, _, _ = _montar(demo, tmp_path)
    for rota in ("/", "/literatura/prisma", "/metodologia"):
        assert NAO_DIVULGADO not in cli.get(rota).text, rota
    inicio = cli.get("/").text
    assert "Segundo o modelo (preliminar)" in inicio


def test_com_o_interruptor_desligado_o_inicio_continua_sem_o_modelo(demo, tmp_path):  # noqa: F811
    from apoio_divulgacao import gravar_politica
    cli, contas, _ = _montar(demo, tmp_path, vitrine=False)
    gravar_politica(contas, "vies")
    t = cli.get("/").text
    assert NAO_DIVULGADO in t and VT.AVISO_PRELIMINAR not in t


def test_a_politica_de_divulgacao_continua_valendo_junto(demo, tmp_path):  # noqa: F811
    from apoio_divulgacao import gravar_politica
    cli, contas, _ = _montar(demo, tmp_path)
    gravar_politica(contas, "vies", publica=False)
    assert VT.decisao("GET", "/literatura/artigos", []) == "liberada"        # a vitrine é independente da política D145
    assert cli.get("/literatura/artigos", follow_redirects=False).status_code == 200
    assert _vai_para_a_entrada(cli.get("/execucoes", follow_redirects=False))


# ---------------------------------------------------------------- o interruptor no ambiente
@pytest.mark.parametrize("valor, banco, esperado", [("1", "vies", True), ("1", "real", False), ("0", "vies", False),
                                                    ("", "vies", False), ("true", "vies", False), (None, "vies", False)])
def test_main_liga_o_interruptor_pelo_ambiente(monkeypatch, valor, banco, esperado):
    import main
    if valor is None:
        monkeypatch.delenv("PAINEL_VITRINE_RSL", raising=False)
    else:
        monkeypatch.setenv("PAINEL_VITRINE_RSL", valor)
    assert main.vitrine_rsl_do_ambiente(banco) is esperado


# ---------------------------------------------------------------- caminho e consulta: a mesma leitura do pedido
@pytest.mark.parametrize("alvo", [
    "/analises?%73ecao=ferramentas", "/analises?secao=%66erramentas", "/analises?secao=panorama%26secao=ferramentas",
    "/analises?secao=panorama&%73ecao=ferramentas", "/analises?secao=", "/analises?secao=%00", "/analises?secao=panorama;secao=ferramentas",
    "/analises?secao=ferramentas%", "/analises?secao=Panorama", "/analises?secao=%70anorama%00",
])
def test_consulta_disfarcada_nao_abre_ferramentas(demo, tmp_path, alvo):  # noqa: F811
    cli, _, _ = _montar(demo, tmp_path)
    r = cli.get(alvo, follow_redirects=False)
    assert _vai_para_a_entrada(r) or ("Créditos" not in r.text and "US$" not in r.text)
    assert "ferramentas" not in " ".join(_links(r.text)).lower() or _vai_para_a_entrada(r)


@pytest.mark.parametrize("alvo", ["/analises;secao=ferramentas", "/analises;x", "/literatura%5Cartigos", "/literatura/artigos/%2e%2e/%2e%2e/execucoes",
                                  "/literatura/prisma.svg", "/api/coletas"])
def test_caminho_disfarcado_ou_fora_da_lista_vai_para_a_entrada(demo, tmp_path, alvo):  # noqa: F811
    cli, _, _ = _montar(demo, tmp_path)
    r = cli.get(alvo, follow_redirects=False)
    assert _vai_para_a_entrada(r) or r.status_code in (404, 405)
    assert VT.AVISO_PRELIMINAR not in r.text or r.status_code == 404


def test_o_caminho_codificado_vale_pelo_que_o_roteador_le(demo, tmp_path):  # noqa: F811
    cli, _, copia = _montar(demo, tmp_path)
    aid = sqlite3.connect(copia).execute("SELECT MIN(artigo_id) FROM artigos").fetchone()[0]
    r = cli.get(f"/literatura/artigos/{aid}".replace(str(aid), "%" + format(ord(str(aid)[0]), "02x") + str(aid)[1:]), follow_redirects=False)
    assert r.status_code == 200 and r.text.count(VT.AVISO_PRELIMINAR) == 1


# ---------------------------------------------------------------- verbos no pedido de verdade
@pytest.mark.parametrize("metodo", ["OPTIONS", "TRACE", "FOO", "post"])
@pytest.mark.parametrize("rota", ["/", "/literatura/artigos", "/execucoes", "/api/coletas"])
def test_outros_verbos_nao_abrem_nada(demo, tmp_path, metodo, rota):  # noqa: F811
    cli, _, _ = _montar(demo, tmp_path)
    r = cli.request(metodo, rota, follow_redirects=False)
    assert _vai_para_a_entrada(r), (metodo, rota, r.status_code)
    assert _Gerador.chamadas == 0


@pytest.mark.parametrize("rota", ["/execucoes", "/chamadas", "/literatura/referencias.xlsx", "/literatura/prisma.svg", "/analises?secao=ferramentas"])
def test_head_numa_pagina_fechada_vai_para_a_entrada_como_o_get(demo, tmp_path, rota):  # noqa: F811
    cli, _, _ = _montar(demo, tmp_path)
    assert _vai_para_a_entrada(cli.request("HEAD", rota, follow_redirects=False))
    assert _vai_para_a_entrada(cli.request("GET", rota, follow_redirects=False))


@pytest.mark.parametrize("rota", PRINCIPAIS)
def test_head_segue_o_get_nas_paginas_liberadas(demo, tmp_path, rota):  # noqa: F811
    cli, _, _ = _montar(demo, tmp_path)
    r = cli.request("HEAD", rota, follow_redirects=False)
    # as rotas são só GET: passada a porta, o roteador responde 405 ao HEAD (como nas rotas públicas da política); nunca a entrada
    assert r.status_code in (200, 405) and not _vai_para_a_entrada(r)
    assert cli.get(rota, follow_redirects=False).status_code == 200


def test_o_envio_por_token_nao_muda_com_a_vitrine(demo, tmp_path):  # noqa: F811
    cli, _, _ = _montar(demo, tmp_path)           # aceita_envios desligado: o caminho nunca abre
    assert not (200 <= cli.post("/api/coletas", json={}, follow_redirects=False).status_code < 300)


# ---------------------------------------------------------------- com o interruptor ligado, só a lista abre (a política aberta não amplia)
@pytest.mark.parametrize("rota", ["/buscar-texto", "/buscar-texto?q=policia", "/estados", "/execucoes", "/conta"])
@pytest.mark.parametrize("metodo", ["GET", "HEAD"])
def test_politica_aberta_nao_abre_o_que_a_lista_nao_tem(demo, tmp_path, rota, metodo):  # noqa: F811
    from apoio_divulgacao import gravar_politica
    cli, contas, _ = _montar(demo, tmp_path)
    gravar_politica(contas, "vies", publica=True)
    assert _vai_para_a_entrada(cli.request(metodo, rota, follow_redirects=False))


def test_politica_aberta_com_o_interruptor_desligado_continua_abrindo_a_busca_de_texto(demo, tmp_path):  # noqa: F811
    from apoio_divulgacao import gravar_politica
    cli, contas, _ = _montar(demo, tmp_path, vitrine=False)
    gravar_politica(contas, "vies", publica=True)
    assert cli.get("/buscar-texto", follow_redirects=False).status_code == 200
