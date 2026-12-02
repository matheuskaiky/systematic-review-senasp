"""Etapa que busca o DOI e o resumo de cada artigo pelo titulo nas fontes abertas, em ordem (Crossref, depois OpenAlex): cada
chamada e gravada como as outras etapas (chave de idempotencia, bruto, falha de gravacao rastreada); o primeiro casamento
estrito grava uma linha em artigo_metadados e encerra o artigo; 429 desliga a fonte pelo resto da rodada."""
import pytest

from adaptadores.bruto_local import BrutoLocal
from adaptadores.repositorio_sqlite import RepositorioSQLite
from aplicacao import metadados as AM
from dominio import metadados as DM
from dominio.modelos import RegistroChamada
from dominio.servicos import hash_chave

T1 = "Policiamento preditivo: uma revisão"
REQ = "2026-12-02T10:00:00+00:00"


class Fonte:
    def __init__(self, nome, respostas=None, cota_no=None, erro_no=None):
        self.nome, self.respostas, self.cota_no, self.erro_no, self.pedidos = nome, respostas or {}, cota_no, erro_no, []

    def buscar(self, titulo):
        self.pedidos.append(titulo)
        n = len(self.pedidos)
        reg = RegistroChamada(provedor=self.nome, operacao="buscar_metadados", parametros={"q": titulo},
                              requisitado_em=REQ, http_status=200, raw=b"{}")
        if self.cota_no is not None and n >= self.cota_no:
            reg.erro, reg.http_status = "HTTP 429", 429
            reg.extras["cota_esgotada"] = True
            return [], reg
        if self.erro_no is not None and n == self.erro_no:
            reg.erro, reg.http_status = "ConnectionError", None
            return [], reg
        return self.respostas.get(titulo, []), reg


def _c(titulo=T1, ano=2021, doi="10.1234/abc", resumo="Resumo."):
    return {"titulo": titulo, "ano": ano, "doi": doi, "resumo": resumo}


@pytest.fixture
def amb(tmp_path):
    repo = RepositorioSQLite(tmp_path / "b.db")
    for i, t in ((1, T1), (2, "Outro título"), (3, "Terceiro"), (4, "Quarto")):
        repo._inserir("artigos", artigo_id=i, chave_dedup=f"k{i}", titulo=t, ano=2021)
    repo.conn.commit()
    run = repo.iniciar_execucao("matriz-metadados", "h", "{}", None)
    yield repo, BrutoLocal(tmp_path / "raw"), run
    repo.conn.close()


def _art(i, titulo=None, ano=2021):
    return {"artigo_id": i, "titulo": titulo if titulo is not None else {1: T1, 2: "Outro título", 3: "Terceiro", 4: "Quarto"}[i],
            "ano": ano}


def _rodar(amb, fontes, artigos, **k):
    repo, bruto, run = amb
    return AM.buscar_metadados(repo, bruto, fontes, run, artigos, dormir=lambda s: None, **k)


def test_crossref_casa_e_grava(amb):
    repo, _, run = amb
    cr, oa = Fonte("crossref", {T1: [_c()]}), Fonte("openalex")
    r = _rodar(amb, [cr, oa], [_art(1)])
    assert r == [{"artigo_id": 1, "situacao": "crossref"}]
    assert oa.pedidos == []                                                  # a primeira que casa encerra o artigo
    m = repo.metadados_do_artigo(1)
    assert [(x["fonte"], x["doi"], x["resumo"], x["titulo_fonte"], x["ano_fonte"], x["criado_em"]) for x in m] == [
        ("crossref", "10.1234/abc", "Resumo.", T1, 2021, REQ)]
    cid = m[0]["chamada_id"]
    linha = repo.conn.execute("SELECT etapa, chave_idempotencia, sucesso FROM chamadas WHERE chamada_id = ?", (cid,)).fetchone()
    assert tuple(linha) == (AM.ETAPA_METADADOS, hash_chave(AM.ETAPA_METADADOS, "crossref", 1, f"titulo:{T1}"), 1)


def test_sem_casamento_no_crossref_tenta_o_openalex(amb):
    repo, _, _ = amb
    cr, oa = Fonte("crossref", {T1: [_c(ano=2015)]}), Fonte("openalex", {T1: [_c(doi="10.5555/oa", resumo=None)]})
    assert _rodar(amb, [cr, oa], [_art(1)]) == [{"artigo_id": 1, "situacao": "openalex"}]
    assert [(m["fonte"], m["doi"], m["resumo"]) for m in repo.metadados_do_artigo(1)] == [("openalex", "10.5555/oa", None)]


def test_nenhuma_casa(amb):
    repo, _, run = amb
    cr, oa = Fonte("crossref"), Fonte("openalex")
    assert _rodar(amb, [cr, oa], [_art(1)]) == [{"artigo_id": 1, "situacao": "sem_casamento"}]
    assert repo.metadados_do_artigo(1) == [] and cr.pedidos == [T1] and oa.pedidos == [T1]
    n = repo.conn.execute("SELECT COUNT(*) FROM chamadas WHERE run_id = ?", (run,)).fetchone()[0]
    assert n == 2                                                            # as duas chamadas ficam registradas


def test_artigo_que_ja_tem_metadados_nao_chama(amb):
    repo, _, _ = amb
    repo.salvar_metadados_artigo(1, "openalex", "10.5555/x", None, T1, 2021, None, REQ)
    cr = Fonte("crossref", {T1: [_c()]})
    assert _rodar(amb, [cr], [_art(1)]) == [{"artigo_id": 1, "situacao": "ja_tem"}] and cr.pedidos == []


@pytest.mark.parametrize("titulo, ano", [("", 2021), ("   ", 2021), (None, 2021), ("!!!", 2021), (T1, None), (T1, True), (T1, "2021")])
def test_sem_titulo_ou_ano_nao_chama(amb, titulo, ano):
    cr = Fonte("crossref", {T1: [_c()]})
    art = {"artigo_id": 1, "titulo": titulo, "ano": ano}
    assert _rodar(amb, [cr], [art]) == [{"artigo_id": 1, "situacao": "sem_titulo_ou_ano"}] and cr.pedidos == []


def test_rodar_de_novo_nao_repete_chamada(amb):
    cr, oa = Fonte("crossref"), Fonte("openalex")
    _rodar(amb, [cr, oa], [_art(1)])
    _rodar(amb, [cr, oa], [_art(1)])
    assert cr.pedidos == [T1] and oa.pedidos == [T1]                        # mesma rodada: as chaves ja feitas pulam a fonte


def test_429_desliga_a_fonte_pelo_resto_da_rodada(amb):
    cr = Fonte("crossref", cota_no=2)
    oa = Fonte("openalex")
    r = _rodar(amb, [cr, oa], [_art(1), _art(2), _art(3)])
    assert cr.pedidos == [T1, "Outro título"]                               # a terceira nao vai ao Crossref
    assert oa.pedidos == [T1, "Outro título", "Terceiro"]
    assert [x["situacao"] for x in r] == ["sem_casamento"] * 3


def test_erro_de_rede_passa_para_a_proxima_fonte(amb):
    repo, _, _ = amb
    cr, oa = Fonte("crossref", erro_no=1), Fonte("openalex", {T1: [_c(doi="10.5555/oa")]})
    assert _rodar(amb, [cr, oa], [_art(1)]) == [{"artigo_id": 1, "situacao": "openalex"}]


def test_fonte_sem_chamada_segue(amb):
    class Vazia:
        nome = "crossref"
        def buscar(self, titulo):
            return [], None
    oa = Fonte("openalex", {T1: [_c(doi="10.5555/oa")]})
    assert _rodar(amb, [Vazia(), oa], [_art(1)]) == [{"artigo_id": 1, "situacao": "openalex"}]


def test_usa_a_regra_do_dominio(amb, monkeypatch):
    vistos = []
    monkeypatch.setattr(DM, "escolher_metadados", lambda t, a, c: vistos.append((t, a)) or None)
    _rodar(amb, [Fonte("crossref", {T1: [_c()]})], [_art(1)])
    assert vistos == [(T1, 2021)]


def test_pausa_so_depois_de_chamar(amb):
    repo, bruto, run = amb
    pausas = []
    AM.buscar_metadados(repo, bruto, [Fonte("crossref")], run, [_art(1), _art(2, titulo="")], pausa=0.5,
                        dormir=pausas.append)
    assert pausas == [0.5]


def test_ordem_dos_resultados_segue_a_entrada(amb):
    cr = Fonte("crossref", {"Quarto": [_c(titulo="Quarto", doi="10.1234/q")]})
    r = _rodar(amb, [cr], [_art(4), _art(2), _art(3)])
    assert [x["artigo_id"] for x in r] == [4, 2, 3] and r[0]["situacao"] == "crossref"


def test_camada():
    import ast
    import inspect
    arvore = ast.parse(inspect.getsource(AM))
    modulos = set()
    for no in ast.walk(arvore):
        if isinstance(no, ast.Import):
            modulos |= {a.name for a in no.names}
        elif isinstance(no, ast.ImportFrom):
            modulos.add(no.module)
    assert modulos <= {"time", "aplicacao.comum", "dominio", "dominio.metadados", "dominio.titulos", "dominio.servicos",
                       "dominio.documentos"}, modulos


# ---------------------------------------------------------------- respostas a pre-revisao
def test_doi_normalizado_antes_de_gravar(amb):
    repo, _, _ = amb
    cr = Fonte("crossref", {T1: [_c(doi="https://doi.org/10.1234/ABC")]})
    assert _rodar(amb, [cr], [_art(1)]) == [{"artigo_id": 1, "situacao": "crossref"}]
    assert repo.metadados_do_artigo(1)[0]["doi"] == "10.1234/abc"


@pytest.mark.parametrize("candidato", [
    {"titulo": T1, "ano": 2021, "doi": "10.1234/abc"},                       # sem a chave resumo: resumo None
])
def test_candidato_sem_resumo(amb, candidato):
    repo, _, _ = amb
    assert _rodar(amb, [Fonte("crossref", {T1: [candidato]})], [_art(1)])[0]["situacao"] == "crossref"
    assert repo.metadados_do_artigo(1)[0]["resumo"] is None


@pytest.mark.parametrize("candidato, fonte_final", [
    (_c(resumo=5), "openalex"),                       # o Crossref e recusado; o OpenAlex (resumo None) grava
    (_c(titulo=T1 + "\x00"), None),                    # as duas recusadas
    (_c(ano=0), None),
])
def test_recusa_do_banco_vira_sem_casamento_e_segue(amb, candidato, fonte_final):
    repo, _, run = amb
    titulo = candidato["titulo"]
    art = {"artigo_id": 1, "titulo": titulo, "ano": candidato["ano"]}
    cr = Fonte("crossref", {titulo: [candidato]})
    oa = Fonte("openalex", {titulo: [dict(candidato, doi="10.5555/oa", resumo=None, titulo=titulo)]})
    r = _rodar(amb, [cr, oa], [art, _art(2)])
    assert [x["artigo_id"] for x in r] == [1, 2]                              # a rodada continua
    assert [m["fonte"] for m in repo.metadados_do_artigo(1)] == ([fonte_final] if fonte_final else [])
    assert r[0]["situacao"] == (fonte_final or "sem_casamento")
    assert repo.conn.execute("SELECT COUNT(*) FROM chamadas WHERE run_id = ? AND sucesso = 1", (run,)).fetchone()[0] >= 2


@pytest.mark.parametrize("artigo_id", [None, "1", True, 0, -1, 1.0, 9223372036854775808])
def test_artigo_invalido_nao_chama(amb, artigo_id):
    cr = Fonte("crossref", {T1: [_c()]})
    assert _rodar(amb, [cr], [{"artigo_id": artigo_id, "titulo": T1, "ano": 2021}]) == [
        {"artigo_id": artigo_id, "situacao": "artigo_invalido"}] and cr.pedidos == []


def test_ordem_ja_tem_antes_de_titulo(amb):
    repo, _, _ = amb
    repo.salvar_metadados_artigo(1, "openalex", "10.5555/x", None, T1, 2021, None, REQ)
    assert _rodar(amb, [Fonte("crossref")], [{"artigo_id": 1, "titulo": "", "ano": None}]) == [
        {"artigo_id": 1, "situacao": "ja_tem"}]


def test_artigo_repetido_na_entrada(amb):
    cr = Fonte("crossref", {T1: [_c()]})
    r = _rodar(amb, [cr], [_art(1), _art(1)])
    assert [x["situacao"] for x in r] == ["crossref", "ja_tem"] and cr.pedidos == [T1]
    cr2 = Fonte("crossref")
    r2 = _rodar(amb, [cr2], [_art(2), _art(2)])
    assert [x["situacao"] for x in r2] == ["sem_casamento", "sem_casamento"] and cr2.pedidos == ["Outro título"]


def test_erro_nao_consulta_a_regra(amb, monkeypatch):
    vistos = []
    monkeypatch.setattr(DM, "escolher_metadados", lambda t, a, c: vistos.append(1) or None)
    _rodar(amb, [Fonte("crossref", erro_no=1), Fonte("openalex", cota_no=1)], [_art(1)])
    assert vistos == []


def test_falha_registrada_e_tentada_de_novo_em_outra_rodada(amb):
    repo, bruto, run = amb
    cr = Fonte("crossref", erro_no=1)
    _rodar(amb, [cr], [_art(1)])
    assert repo.conn.execute("SELECT sucesso FROM chamadas WHERE run_id = ?", (run,)).fetchall()[0][0] == 0
    run2 = repo.iniciar_execucao("matriz-metadados", "h", "{}", None)
    AM.buscar_metadados(repo, bruto, [cr], run2, [_art(1)], dormir=lambda s: None)
    assert cr.pedidos == [T1, T1]


def test_429_ainda_tenta_a_proxima_fonte_no_mesmo_artigo(amb):
    oa = Fonte("openalex", {T1: [_c(doi="10.5555/oa")]})
    assert _rodar(amb, [Fonte("crossref", cota_no=1), oa], [_art(1)]) == [{"artigo_id": 1, "situacao": "openalex"}]


def test_sem_registro_nao_conta_como_chamada(amb):
    repo, bruto, run = amb

    class Vazia:
        nome = "crossref"
        def buscar(self, titulo):
            return [], None
    pausas = []
    AM.buscar_metadados(repo, bruto, [Vazia()], run, [_art(1)], pausa=0.5, dormir=pausas.append)
    assert pausas == []
