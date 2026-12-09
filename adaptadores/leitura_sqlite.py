"""Leituras do painel sobre o banco SQLite. Abre uma conexao somente leitura por consulta (ou uma so por bloco, em `instantaneo`) e nunca roda o schema."""
import contextlib
import copy
import json
import re
import sqlite3
from pathlib import Path

from adaptadores import repositorio_sqlite
from dominio import cadastro_termos, documentos, embeddings as E, escopo_execucao, matriz

LIMITE_POR_PAGINA = 200
FILTRO_BRASIL = ("sim", "certo", "talvez", "fora", "sem")   # opcoes do filtro `brasil` de /literatura/artigos

# ordem da fila de revisao (secao 17 da especificacao): nao verificados primeiro, depois evidencia que nao confere,
# texto so de snippet, confianca baixa e fonte nao oficial
ORDEM_FILA = ("verificado, COALESCE(evidencia_confere, 0), COALESCE(evidencia_cita_tecnologia, 0), "
              "CASE origem_texto WHEN 'snippet' THEN 0 ELSE 1 END, "
              "CASE confianca WHEN 'baixa' THEN 0 WHEN 'media' THEN 1 ELSE 2 END, "
              "COALESCE(fonte_oficial_final, fonte_oficial, 0), uf, achado_id")


from adaptadores.leitura_analises import LeituraAnalises
from adaptadores.leitura_classificadores import LeituraClassificadores
from adaptadores.leitura_metodologia import LeituraMetodologia
from adaptadores.leitura_solucoes import LeituraSolucoes
from adaptadores.leitura_termos_cobertura import LeituraTermosCobertura
from adaptadores.leitura_termos_ruido import LeituraTermosRuido
from adaptadores.leitura_triagem_escopo import LeituraTriagemEscopo
from adaptadores.consultas_exportacao import ler_tabelas
from adaptadores.repositorio_sqlite import SQL_CATALOGO

from dominio.entrada import separar_runs
from dominio.erros import BancoIndisponivel
from dominio.relevancia import NIVEIS, pontuar_relevancia
from dominio.sugestoes import CAMPOS_ACHADO, CAMPOS_ARTIGO, ficha_da_decisao


_ULTIMO_RESULTADO = ("SELECT r.{c} FROM resultados_web r JOIN chamadas c ON c.chamada_id = r.chamada_id "
                     "WHERE r.url_id = k.url_id AND r.uf = k.uf ORDER BY c.requisitado_em DESC, r.resultado_id DESC LIMIT 1")
SQL_CASOS_ESTADUAIS = f"""
    SELECT a.achado_id, a.uf, k.cidade, a.tecnologia, a.status_reportado, a.status_final, a.verificado, a.fornecedor,
           a.nome_solucao, a.observacao, u.url_original AS url, f.dominio_efetivo AS dominio,
           f.fonte_oficial_efetiva AS fonte_oficial,
           ({_ULTIMO_RESULTADO.format(c="titulo")}) AS titulo, ({_ULTIMO_RESULTADO.format(c="data_pub")}) AS data_pub
    FROM r_achados a
    JOIN r_classificacoes k ON k.classificacao_id = a.classificacao_id
    JOIN urls u ON u.url_id = k.url_id
    JOIN v_fonte_da_classificacao f ON f.classificacao_id = k.classificacao_id
    ORDER BY a.uf, a.achado_id"""

_OCORRENCIA_RECENTE = ("SELECT o.{c} FROM ocorrencias_web o JOIN chamadas c ON c.chamada_id = o.chamada_id "
                       "WHERE o.referencia_id = r.referencia_id ORDER BY c.requisitado_em DESC, o.ocorrencia_id DESC LIMIT 1")
SQL_REFERENCIAS_WEB = f"""
    SELECT r.referencia_id, r.dominio, r.url_original,
           ({_OCORRENCIA_RECENTE.format(c="titulo")}) AS titulo, ({_OCORRENCIA_RECENTE.format(c="data_pub")}) AS data_pub,
           (SELECT GROUP_CONCAT(DISTINCT o.consulta_id) FROM ocorrencias_web o WHERE o.referencia_id = r.referencia_id) AS consultas,
           (SELECT GROUP_CONCAT(DISTINCT o.conjunto) FROM ocorrencias_web o WHERE o.referencia_id = r.referencia_id) AS conjuntos,
           (SELECT GROUP_CONCAT(DISTINCT o.run_id) FROM ocorrencias_web o WHERE o.referencia_id = r.referencia_id) AS execucoes
    FROM referencias_web r ORDER BY r.referencia_id"""

# uma passada so por ocorrencias (sem subconsulta por artigo: ocorrencias nao tem indice por artigo_id)
SQL_ARTIGOS_DAS_CONSULTAS = """
    SELECT a.artigo_id, a.autores_publicacao, a.ano, a.titulo, a.link, GROUP_CONCAT(DISTINCT o.termo_id) AS consultas,
           GROUP_CONCAT(DISTINCT o.run_id) AS execucoes, GROUP_CONCAT(DISTINCT CAST(o.chamada_id AS TEXT)) AS chamadas
    FROM artigos a JOIN ocorrencias o ON o.artigo_id = a.artigo_id
    WHERE o.termo_id IN ({marcas})
    GROUP BY a.artigo_id, a.autores_publicacao, a.ano, a.titulo, a.link
    ORDER BY a.artigo_id"""


def _idioma_da_chamada(parametros_json):
    """A chave neutra do filtro de idioma de uma chamada do Scholar (o nome do parametro fica aqui, no adaptador):
    'sem_filtro' sem `lr` ou com `lr` nulo; 'so_portugues' com `lr` = "lang_pt"; 'outro' com outro valor de `lr` (texto
    vazio, numero, lista) ou com parametros que nao sao um objeto JSON."""
    try:
        parametros = json.loads(parametros_json)
    except (TypeError, ValueError):
        return "outro"
    if not isinstance(parametros, dict):
        return "outro"
    lr = parametros.get("lr")
    if lr is None:
        return "sem_filtro"
    return "so_portugues" if lr == "lang_pt" else "outro"


MAX_EXECUCOES_DE_ENTRADA = 20


class LeituraPainelSQLite(LeituraClassificadores, LeituraMetodologia, LeituraTriagemEscopo, LeituraAnalises, LeituraTermosCobertura,
                          LeituraTermosRuido, LeituraSolucoes):
    def __init__(self, caminho):
        self._caminho = Path(caminho)

    def existe(self):
        return self._caminho.exists()

    def _consulta(self, sql, args=()):
        conn = sqlite3.connect(f"file:{self._caminho.as_posix()}?mode=ro", uri=True)
        try:
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA busy_timeout = 5000")
            return [dict(l) for l in conn.execute(sql, args).fetchall()]
        finally:
            conn.close()

    @contextlib.contextmanager
    def instantaneo(self):
        """Leitura consistente: uma copia desta leitura cujas consultas usam uma so conexao e uma so transacao de leitura ate o
        fim do bloco (todas veem o mesmo estado do banco). A conexao fecha no fim do bloco, mesmo com erro."""
        conn = sqlite3.connect(f"file:{self._caminho.as_posix()}?mode=ro", uri=True)
        try:
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA busy_timeout = 5000")
            conn.execute("BEGIN")
            copia = copy.copy(self)
            copia._consulta = lambda sql, args=(): [dict(linha) for linha in conn.execute(sql, args).fetchall()]
            yield copia
        finally:
            conn.close()

    def tabelas_para_exportacao(self):
        """{aba: (colunas, linhas)} da planilha completa (as consultas do comando `exportar`), numa so transacao de leitura:
        todas as abas veem o mesmo estado do banco."""
        try:
            conn = sqlite3.connect(f"file:{self._caminho.as_posix()}?mode=ro", uri=True)
            try:
                conn.execute("PRAGMA busy_timeout = 5000")
                conn.execute("BEGIN")
                return ler_tabelas(conn)
            finally:
                conn.close()
        except sqlite3.OperationalError:
            raise BancoIndisponivel() from None

    def estado_decisao(self, alvo_tipo, alvo_id):
        """Ficha da decisao de hoje de um achado ou artigo (a mesma que a gravacao confere); None se o item nao existe."""
        if alvo_tipo == "achado":
            l = self._um(f"SELECT {', '.join(CAMPOS_ACHADO)} FROM achados WHERE achado_id=?", (alvo_id,))
            return None if l is None else ficha_da_decisao(tuple(l[c] for c in CAMPOS_ACHADO))
        if self._um("SELECT 1 AS um FROM artigos WHERE artigo_id=?", (alvo_id,)) is None:
            return None
        t = self._um(f"SELECT {', '.join(CAMPOS_ARTIGO)} FROM triagem WHERE artigo_id=?", (alvo_id,))
        return ficha_da_decisao(tuple(t[c] for c in CAMPOS_ARTIGO) if t else (None,) * len(CAMPOS_ARTIGO))

    def _tem_sugestoes(self):
        return bool(self._consulta("SELECT 1 FROM sqlite_master WHERE type='table' AND name='sugestoes'"))

    def sugestoes_abertas(self, alvo_tipo, alvo_id):
        """Sugestoes abertas de um item, na ordem em que foram feitas."""
        if not self._tem_sugestoes():
            return []
        return self._consulta("""SELECT sugestao_id, valor, motivo, autor, criado_em, estado_alvo, valor_alvo FROM sugestoes
                                 WHERE alvo_tipo=? AND alvo_id=? AND situacao='aberta' ORDER BY sugestao_id""", (alvo_tipo, alvo_id))

    def sugestao(self, sugestao_id):
        """Uma sugestao (todas as colunas) ou None."""
        if not self._tem_sugestoes():
            return None
        return self._um("SELECT * FROM sugestoes WHERE sugestao_id=?", (sugestao_id,))

    def _um(self, sql, args=()):
        linhas = self._consulta(sql, args)
        return linhas[0] if linhas else None

    # ---------- visao geral ----------
    def funil(self):
        return self._um("""
            SELECT
              (SELECT COUNT(*) FROM r_chamadas WHERE etapa='busca_web' AND sucesso=1) AS consultas_web,
              (SELECT COUNT(*) FROM r_resultados_web) AS resultados,
              (SELECT COUNT(DISTINCT url_id) FROM r_resultados_web) AS urls_unicas,
              (SELECT COUNT(*) FROM selecao_download s JOIN execucoes e ON e.run_id=s.run_id
                WHERE e.no_relatorio=1 AND s.selecionada=1) AS selecionadas,
              (SELECT COUNT(*) FROM paginas p JOIN execucoes e ON e.run_id=p.run_id WHERE e.no_relatorio=1) AS paginas,
              (SELECT COUNT(*) FROM paginas p JOIN execucoes e ON e.run_id=p.run_id
                WHERE e.no_relatorio=1 AND p.extracao_ok=1) AS paginas_com_texto,
              (SELECT COUNT(*) FROM r_classificacoes) AS classificacoes,
              (SELECT COALESCE(SUM(relevante), 0) FROM r_classificacoes) AS relevantes,
              (SELECT COUNT(*) FROM r_achados) AS achados,
              (SELECT COALESCE(SUM(verificado), 0) FROM r_achados) AS verificados,
              (SELECT COUNT(*) FROM v_secretarias_confirmadas) AS confirmados""")

    def resumo_geral(self):
        d = self._um("""
            SELECT
              (SELECT COUNT(*) FROM r_achados) AS achados,
              (SELECT COALESCE(SUM(evidencia_confere), 0) FROM r_achados) AS evidencia_ok,
              (SELECT COUNT(DISTINCT uf) FROM r_achados) AS ufs_com_achados,
              (SELECT COUNT(DISTINCT uf) FROM v_secretarias_confirmadas) AS ufs_confirmadas,
              (SELECT COALESCE(SUM(custo_usd), 0) FROM chamadas) AS custo_total_usd,
              (SELECT COUNT(*) FROM chamadas WHERE sucesso=0) AS chamadas_com_falha,
              (SELECT COUNT(*) FROM artigos) AS artigos,
              (SELECT COUNT(*) FROM triagem WHERE decisao<>'pendente') AS artigos_triados,
              (SELECT COUNT(*) FROM execucoes WHERE status<>'concluida') AS execucoes_nao_concluidas""")
        d.update(self.funil())
        return d

    def contagem_revisao(self):
        return self._um("""
            SELECT COUNT(*) AS total, COALESCE(SUM(verificado), 0) AS verificados,
                   COALESCE(SUM(CASE WHEN verificado=1 AND COALESCE(status_final,'')<>'descartado' THEN 1 ELSE 0 END), 0) AS confirmados,
                   COALESCE(SUM(CASE WHEN verificado=1 AND status_final='descartado' THEN 1 ELSE 0 END), 0) AS descartados,
                   COALESCE(SUM(CASE WHEN verificado=0 AND COALESCE(evidencia_confere,0)=0 THEN 1 ELSE 0 END), 0) AS pendentes_sem_evidencia
            FROM v_achados_revisao""")

    def execucoes_recentes(self, n=5):
        return self._consulta("""
            SELECT e.run_id, e.comando, e.status, e.iniciado_em, e.finalizado_em, e.no_relatorio,
                   (SELECT COALESCE(SUM(custo_usd), 0) FROM chamadas c WHERE c.run_id=e.run_id) AS custo_usd
            FROM execucoes e ORDER BY e.iniciado_em DESC, e.rowid DESC LIMIT ?""", (min(max(int(n), 1), 50),))

    def ultima_coleta_concluida(self) -> str | None:
        """Devolve o maior finalizado_em das execuções concluídas e no relatório."""
        linha = self._um(
            "SELECT MAX(finalizado_em) AS fim FROM execucoes WHERE status = 'concluida' AND no_relatorio = 1"
        )
        return linha["fim"] if linha else None

    def cidades(self):
        """Cidades que tem achado (so secretarias municipais), para o filtro."""
        return [l["cidade"] for l in self._consulta(
            "SELECT DISTINCT cidade FROM v_achados_revisao WHERE cidade IS NOT NULL ORDER BY cidade")]

    def resumo_ufs(self):
        return self._consulta("SELECT * FROM v_resumo_uf ORDER BY uf")

    # ---------- execucoes e chamadas ----------
    def execucoes(self):
        linhas = self._consulta("""
            SELECT e.run_id, e.comando, e.status, e.iniciado_em, e.finalizado_em, e.run_origem, e.config_hash, e.commit_git,
                   e.no_relatorio, e.motivo_exclusao,
                   (SELECT COUNT(*) FROM chamadas c WHERE c.run_id=e.run_id) AS n_chamadas,
                   (SELECT COUNT(*) FROM chamadas c WHERE c.run_id=e.run_id AND c.sucesso=0) AS n_falhas,
                   (SELECT COALESCE(SUM(custo_usd), 0) FROM chamadas c WHERE c.run_id=e.run_id) AS custo_usd
            FROM execucoes e ORDER BY e.iniciado_em DESC, e.rowid DESC""")
        for l in linhas:
            l["runs_origem"] = separar_runs(l["run_origem"])        # `run_origem` guarda varias, separadas por virgula
        return linhas

    def execucoes_de_entrada(self, comandos) -> list[dict]:
        """Execuções concluídas cujo comando é exatamente um de `comandos` (as simuladas ficam de fora), da mais nova para a
        mais velha, no máximo `MAX_EXECUCOES_DE_ENTRADA`. Sem a tabela de execuções, nenhuma."""
        marcas = ", ".join("?" for _ in comandos)
        try:
            return self._consulta(
                "SELECT run_id, comando, finalizado_em FROM execucoes "
                f"WHERE status = ? AND comando IN ({marcas}) "
                "ORDER BY finalizado_em DESC, run_id DESC LIMIT ?",
                ("concluida", *comandos, MAX_EXECUCOES_DE_ENTRADA),
            )
        except sqlite3.OperationalError:
            return []

    def situacao_execucoes(self, escopos) -> dict:
        """Execuções em andamento e a última concluída, dos escopos informados (ver `escopo_execucao`)."""
        try:
            linhas = self._consulta(
                "SELECT run_id, comando, status, iniciado_em, finalizado_em FROM execucoes "
                "WHERE status IN ('em_andamento', 'concluida')")
        except sqlite3.OperationalError:
            return {"em_andamento": [], "ultima": None}
        linhas = [l for l in linhas if escopo_execucao.escopo_do_comando(l["comando"]) in escopos]
        em_andamento = sorted((l for l in linhas if l["status"] == "em_andamento"),
                              key=lambda l: l["iniciado_em"] or "", reverse=True)
        concluidas = [l for l in linhas if l["status"] == "concluida"]
        ultima = max(concluidas, key=lambda l: l["finalizado_em"] or "", default=None)
        return {
            "em_andamento": [{k: l[k] for k in ("run_id", "comando", "iniciado_em")} for l in em_andamento],
            "ultima": None if ultima is None else {k: ultima[k] for k in ("run_id", "comando", "iniciado_em", "finalizado_em")},
        }

    def execucao(self, run_id):
        e = self._um("""SELECT run_id, comando, status, iniciado_em, finalizado_em, run_origem, config_hash, config_json,
                               commit_git, metricas_json, ambiente_json, no_relatorio, motivo_exclusao, excluida_em
                        FROM execucoes WHERE run_id=?""", (run_id,))
        if e is None:
            return None
        e["funil"] = self._um("SELECT * FROM v_funil WHERE run_id=?", (run_id,)) or {}
        e["custos"] = self._consulta("SELECT * FROM v_custos WHERE run_id=? ORDER BY etapa, provedor", (run_id,))
        e["falhas"] = self._consulta("SELECT etapa, provedor, erro, n FROM v_falhas WHERE run_id=? ORDER BY n DESC", (run_id,))
        e["descartes"] = self._consulta("SELECT motivo, n FROM v_descartes WHERE run_id=? ORDER BY n DESC", (run_id,))
        e["saldos"] = self._consulta("SELECT * FROM v_saldos WHERE run_id=? ORDER BY provedor, passada", (run_id,))
        e["retomadas"] = self._consulta("SELECT retomado_em, commit_git FROM execucoes_retomadas WHERE run_id=? ORDER BY retomada_id", (run_id,))
        try:
            e["contadores"] = self._consulta("SELECT chave, valor FROM metricas_run WHERE run_id=? ORDER BY chave", (run_id,))
        except sqlite3.OperationalError as exc:
            if "no such table" not in str(exc):
                raise
            e["contadores"] = []
        e["falhas_download"] = self._consulta("""SELECT COALESCE(motivo_falha, 'ok') AS motivo, COUNT(*) AS n FROM paginas
                                                 WHERE run_id=? AND extracao_ok=0 GROUP BY motivo_falha ORDER BY n DESC""", (run_id,))
        e["runs_origem"] = separar_runs(e["run_origem"])
        # `run_origem` guarda varias execucoes separadas por virgula: procura o run_id como um item inteiro da lista
        e["run_destino"] = [l["run_id"] for l in self._consulta(
            "SELECT run_id FROM execucoes WHERE instr(',' || run_origem || ',', ',' || ? || ',') > 0 ORDER BY iniciado_em, rowid", (run_id,))]
        return e

    # ---------- a execução em linguagem simples (UX-57) ----------
    CONTAGENS_RESUMO = (
        ("ufs_com_achados", "SELECT COUNT(DISTINCT a.uf) AS n FROM achados a JOIN classificacoes c ON c.classificacao_id = a.classificacao_id "
                            "WHERE c.run_id = ? AND a.uf IS NOT NULL AND TRIM(a.uf) <> ''"),
        ("artigos_retornados", "SELECT COUNT(*) AS n FROM ocorrencias WHERE run_id = ?"),
        ("artigos_novos", "SELECT COUNT(*) AS n FROM artigos WHERE primeira_vez_run = ?"),
        ("referencias_retornadas", "SELECT COUNT(*) AS n FROM ocorrencias_web WHERE run_id = ?"),
        ("referencias_distintas", "SELECT COUNT(DISTINCT referencia_id) AS n FROM ocorrencias_web WHERE run_id = ?"),
        ("triados", "SELECT COUNT(*) AS n FROM triagem_escopo WHERE run_id = ?"),
        ("elegiveis", "SELECT COUNT(*) AS n FROM triagem_escopo WHERE run_id = ? AND status = 'elegivel'"),
        ("quarentena", "SELECT COUNT(*) AS n FROM triagem_escopo WHERE run_id = ? AND status = 'quarentena'"),
        ("excluidos", "SELECT COUNT(*) AS n FROM triagem_escopo WHERE run_id = ? AND status = 'excluido'"),
        ("documentos", "SELECT COUNT(*) AS n FROM artigo_documentos d JOIN chamadas c ON c.chamada_id = d.chamada_id WHERE c.run_id = ?"),
        ("celulas", "SELECT COUNT(*) AS n FROM matriz_celulas m JOIN chamadas c ON c.chamada_id = m.chamada_id WHERE c.run_id = ?"),
    )
    FAMILIAS_COM_LISTA = ("classificar", "pipeline-uf", "tudo", "academico", "buscar-literatura", "triar-escopo", "matriz-buscar-documentos")

    def resumo_visual(self, run_id):
        """Contagens da página da execução (uma consulta por contagem). Tabela ausente conta zero; outra falha sobe."""
        return {chave: self._contagem_visual(sql, (run_id,)) for chave, sql in self.CONTAGENS_RESUMO}

    def _contagem_visual(self, sql, args):
        try:
            return self._um(sql, args)["n"]
        except sqlite3.OperationalError as exc:
            if "no such table" in str(exc):
                return 0
            raise

    def encontrados(self, run_id, familia, limite=50):
        """O que a execução encontrou: até `limite` itens e o total. None para tipos sem lista; tabela ausente = vazio."""
        if type(limite) is not int or not 0 <= limite <= 50:
            raise ValueError("limite inválido: use um inteiro de 0 a 50")
        if familia not in self.FAMILIAS_COM_LISTA:
            return None
        try:
            return self._lista_visual(run_id, familia, limite)
        except sqlite3.OperationalError as exc:
            if "no such table" in str(exc):
                return {"total": 0, "itens": []}
            raise

    def _lista_visual(self, run_id, familia, limite):
        if familia in ("classificar", "pipeline-uf", "tudo"):
            de = "FROM achados a JOIN classificacoes k ON k.classificacao_id = a.classificacao_id WHERE k.run_id = ?"
            total = self._um("SELECT COUNT(*) AS n " + de, (run_id,))["n"]
            linhas = self._consulta("SELECT a.achado_id, a.uf, k.cidade, a.tecnologia, a.evidencia " + de +
                                    " ORDER BY a.achado_id LIMIT ?", (run_id, limite))
            return {"total": total, "itens": [self._item_achado(l) for l in linhas]}
        if familia == "academico":
            de = "FROM ocorrencias o JOIN artigos a ON a.artigo_id = o.artigo_id WHERE o.run_id = ?"
            total = self._um("SELECT COUNT(DISTINCT o.artigo_id) AS n " + de, (run_id,))["n"]
            linhas = self._consulta("SELECT a.artigo_id, a.titulo, a.ano " + de + " GROUP BY a.artigo_id, a.titulo, a.ano "
                                    "ORDER BY MIN(o.ocorrencia_id) LIMIT ?", (run_id, limite))
            itens = [{"tipo": "artigo", "id": l["artigo_id"], "titulo": l["titulo"],
                      "detalhe": "" if l["ano"] is None else str(l["ano"]), "trecho": None} for l in linhas]
            return {"total": total, "itens": itens}
        if familia == "buscar-literatura":
            de = "FROM ocorrencias_web w JOIN referencias_web r ON r.referencia_id = w.referencia_id WHERE w.run_id = ?"
            total = self._um("SELECT COUNT(DISTINCT w.referencia_id) AS n " + de, (run_id,))["n"]
            linhas = self._consulta("SELECT w.referencia_id, r.dominio, r.url_original " + de + " GROUP BY w.referencia_id, "
                                    "r.dominio, r.url_original ORDER BY MIN(w.ocorrencia_id) LIMIT ?", (run_id, limite))
            titulos = self._titulos_de_referencias([l["referencia_id"] for l in linhas])
            return {"total": total, "itens": [self._item_referencia(l["referencia_id"], l["dominio"], l["url_original"], titulos)
                                              for l in linhas]}
        if familia == "triar-escopo":
            de = self.DE_TRIAGEM_VALIDA + " AND t.status = 'elegivel'"
            total = self._um("SELECT COUNT(*) AS n " + de, (run_id,))["n"]
            linhas = self._consulta("SELECT t.fonte, t.item_id, a.titulo AS titulo_artigo, r.dominio, r.url_original " + de +
                                    " ORDER BY t.id LIMIT ?", (run_id, limite))
            titulos = self._titulos_de_referencias([l["item_id"] for l in linhas if l["fonte"] == "referencia"])
            itens = []
            for l in linhas:
                if l["fonte"] == "artigo":
                    itens.append({"tipo": "artigo", "id": l["item_id"], "titulo": l["titulo_artigo"], "detalhe": "", "trecho": None})
                else:
                    itens.append(self._item_referencia(l["item_id"], l["dominio"], l["url_original"], titulos))
            return {"total": total, "itens": itens}
        de = ("FROM artigo_documentos d JOIN chamadas c ON c.chamada_id = d.chamada_id "
              "JOIN artigos a ON a.artigo_id = d.artigo_id WHERE c.run_id = ?")
        total = self._um("SELECT COUNT(*) AS n " + de, (run_id,))["n"]
        linhas = self._consulta("SELECT d.artigo_id, d.formato, d.n_paginas, a.titulo AS titulo_artigo " + de +
                                " ORDER BY d.documento_id LIMIT ?", (run_id, limite))
        return {"total": total, "itens": [{"tipo": "artigo", "id": l["artigo_id"], "titulo": l["titulo_artigo"],
                                           "detalhe": self._detalhe_documento(l["formato"], l["n_paginas"]), "trecho": None}
                                          for l in linhas]}

    # As linhas da triagem que contam: o item ainda existe na fonte (artigo ou referência). Sem filtro de status.
    DE_TRIAGEM_VALIDA = ("FROM triagem_escopo t LEFT JOIN artigos a ON t.fonte = 'artigo' AND a.artigo_id = t.item_id "
                         "LEFT JOIN referencias_web r ON t.fonte = 'referencia' AND r.referencia_id = t.item_id "
                         "WHERE t.run_id = ? AND ((t.fonte = 'artigo' AND a.artigo_id IS NOT NULL) "
                         "OR (t.fonte = 'referencia' AND r.referencia_id IS NOT NULL))")

    # (tabela de ocorrências, coluna do item, coluna do termo, tabela do item, fonte na triagem) por família de busca (UX-57e)
    FAMILIAS_BUSCA = {
        "academico": ("ocorrencias", "artigo_id", "termo_id", "artigos", "artigo"),
        "buscar-literatura": ("ocorrencias_web", "referencia_id", "consulta_id", "referencias_web", "referencia"),
    }

    @staticmethod
    def _busca_vazia():
        return {"termos": [], "distintas": 0, "novas": 0, "ja_vistas": 0, "sem_triagem": 0}

    def resumo_busca(self, run_id, familia) -> dict:
        """Resumo de uma busca: obras por termo, obras distintas, novas nesta execução, já vistas e as que aguardam a
        triagem do modelo. Tabela de ocorrências ou de itens ausente = vazio; sem a triagem, tudo aguarda. Outra falha sobe."""
        if type(familia) is not str or familia not in self.FAMILIAS_BUSCA:
            raise ValueError(f"família sem resumo de busca: {familia}")
        occ, item, termo, tab_item, fonte = self.FAMILIAS_BUSCA[familia]
        try:
            termos = self._consulta(
                f"SELECT {termo} AS codigo, COUNT(DISTINCT {item}) AS n FROM {occ} WHERE run_id = ? "
                f"GROUP BY {termo} ORDER BY n DESC, codigo ASC", (run_id,))
            if not termos:
                return self._busca_vazia()
            tot = self._consulta(
                f"SELECT COUNT(DISTINCT o.{item}) AS distintas, "
                f"COUNT(DISTINCT CASE WHEN i.primeira_vez_run = ? THEN o.{item} END) AS novas "
                f"FROM {occ} o LEFT JOIN {tab_item} i ON i.{item} = o.{item} WHERE o.run_id = ?", (run_id, run_id))[0]
        except sqlite3.OperationalError as exc:
            if "no such table" in str(exc):
                return self._busca_vazia()
            raise
        try:
            sem = self._consulta(
                f"SELECT COUNT(DISTINCT o.{item}) AS n FROM {occ} o WHERE o.run_id = ? AND NOT EXISTS ("
                f"SELECT 1 FROM triagem_escopo t WHERE t.fonte = ? AND t.item_id = o.{item} AND t.uf = '' AND t.valido = 1)",
                (run_id, fonte))[0]["n"]
        except sqlite3.OperationalError as exc:
            if "no such table" not in str(exc):
                raise
            sem = tot["distintas"]
        distintas, novas = tot["distintas"], tot["novas"]
        return {"termos": [{"codigo": t["codigo"], "n": t["n"]} for t in termos], "distintas": distintas, "novas": novas,
                "ja_vistas": distintas - novas, "sem_triagem": sem}

    def textos_dos_termos(self, codigos) -> dict[str, str]:
        """`{codigo: texto}` dos códigos dados, do cadastro ou das consultas livres; o cadastro vence. Tabela ausente = nada dela."""
        codigos = tuple(codigos)
        if not codigos:
            return {}
        marcas = ", ".join("?" * len(codigos))
        resultado = {}
        for tabela in ("termos_temporarios", "termos_cadastro"):
            try:
                linhas = self._consulta(f"SELECT codigo, texto FROM {tabela} WHERE codigo IN ({marcas})", codigos)
            except sqlite3.OperationalError as exc:
                if "no such table" in str(exc):
                    continue
                raise
            resultado.update({r["codigo"]: r["texto"] for r in linhas})
        return resultado

    def resumo_triagem(self, run_id, por_destino=5):
        """Resumo da triagem para a página simples: destinos, motivos, temas e exemplos, em 7 consultas fixas.
        Tabela ausente = o resumo vazio; outra falha sobe."""
        if type(por_destino) is not int or not 0 <= por_destino <= 20:
            raise ValueError("por_destino inválido: use um inteiro de 0 a 20")
        try:
            return self._resumo_triagem(run_id, por_destino)
        except sqlite3.OperationalError as exc:
            if "no such table" in str(exc):
                return {"destinos": {"elegivel": 0, "quarentena": 0, "excluido": 0}, "nao_conferidas": 0, "motivos": [],
                        "eixos": [], "recortes": [], "escopos": [], "exemplos": {"elegivel": [], "quarentena": [], "excluido": []}}
            raise

    def _resumo_triagem(self, run_id, por_destino):
        destinos = {"elegivel": 0, "quarentena": 0, "excluido": 0}
        nao_conferidas = 0
        for l in self._consulta("SELECT t.status AS status, COUNT(*) AS n, "
                                "SUM(CASE WHEN t.valido = 0 THEN 1 ELSE 0 END) AS nao " + self.DE_TRIAGEM_VALIDA +
                                " GROUP BY t.status", (run_id,)):
            if l["status"] in destinos:
                destinos[l["status"]] = l["n"]
            nao_conferidas += l["nao"] or 0
        motivos = self._agrupar_triagem("SELECT t.categoria_motivo AS chave, COUNT(*) AS n " + self.DE_TRIAGEM_VALIDA +
                                        " AND t.status = 'excluido' GROUP BY t.categoria_motivo", run_id, sem_chave=True)
        eixos = self._agrupar_triagem("SELECT t.eixo AS chave, COUNT(*) AS n " + self.DE_TRIAGEM_VALIDA +
                                      " AND t.status = 'elegivel' GROUP BY t.eixo", run_id)
        recortes = self._agrupar_triagem("SELECT t.recorte AS chave, COUNT(*) AS n " + self.DE_TRIAGEM_VALIDA +
                                         " AND t.status = 'elegivel' GROUP BY t.recorte", run_id)
        escopos = self._agrupar_triagem("SELECT t.escopo_geografico AS chave, COUNT(*) AS n " + self.DE_TRIAGEM_VALIDA +
                                        " AND t.status = 'elegivel' GROUP BY t.escopo_geografico", run_id)
        linhas = self._consulta(
            "SELECT * FROM (SELECT t.status AS status, t.id AS id, t.fonte AS fonte, t.item_id AS item_id, "
            "t.justificativa AS justificativa, t.confianca AS confianca, t.categoria_motivo AS motivo, "
            "a.titulo AS titulo_artigo, r.dominio AS dominio, r.url_original AS url_original, "
            "ROW_NUMBER() OVER (PARTITION BY t.status ORDER BY t.id) AS posicao " + self.DE_TRIAGEM_VALIDA +
            ") AS ranking WHERE ranking.posicao <= ? AND ranking.status IN ('elegivel', 'quarentena', 'excluido') "
            "ORDER BY ranking.status, ranking.posicao", (run_id, por_destino))
        titulos = self._titulos_de_referencias([l["item_id"] for l in linhas if l["fonte"] == "referencia"])
        exemplos = {"elegivel": [], "quarentena": [], "excluido": []}
        for l in linhas:
            if l["fonte"] == "artigo":
                titulo = l["titulo_artigo"]
            else:
                titulo = self._item_referencia(l["item_id"], l["dominio"], l["url_original"], titulos)["titulo"]
            exemplos[l["status"]].append({"tipo": l["fonte"], "id": l["item_id"], "titulo": titulo,
                                          "justificativa": l["justificativa"], "confianca": l["confianca"],
                                          "motivo": l["motivo"] or None})
        return {"destinos": destinos, "nao_conferidas": nao_conferidas, "motivos": motivos, "eixos": eixos,
                "recortes": recortes, "escopos": escopos, "exemplos": exemplos}

    def _agrupar_triagem(self, sql, run_id, sem_chave=False):
        """Contagens por chave exatamente como guardada (sem aparar nem juntar). Nula ou só espaços é "em branco": some,
        a não ser com sem_chave (vira "")."""
        soma = {}
        for l in self._consulta(sql, (run_id,)):
            chave = l["chave"] if isinstance(l["chave"], str) and l["chave"].strip() else ""
            if chave or sem_chave:
                soma[chave] = soma.get(chave, 0) + l["n"]
        return [{"chave": k, "n": n} for k, n in sorted(soma.items(), key=lambda kv: (-kv[1], kv[0]))]

    # ---------- a leitura das páginas pelo modelo (UX-57d) ----------
    @staticmethod
    def _leitura_vazia():
        return {"n": 0, "evidencia_ok": 0, "verificados": 0, "confirmados": 0, "ufs_lidas": [], "por_uf": [],
                "tecnologias": [], "exemplos": {}}

    def resumo_leitura(self, run_id, por_uf=3):
        """Resumo da leitura da execução para a página simples: totais, UFs lidas, achados por UF, tecnologias e exemplos por
        UF, em 5 consultas fixas. "Confirmado" é verificado e não descartado. Tabela ausente = o resumo vazio; outra falha sobe."""
        if type(por_uf) is not int or not 0 <= por_uf <= 10:
            raise ValueError("por_uf inválido: use um inteiro de 0 a 10")
        try:
            return self._resumo_leitura(run_id, por_uf)
        except sqlite3.OperationalError as exc:
            if "no such table" in str(exc):
                return self._leitura_vazia()
            raise

    def _resumo_leitura(self, run_id, por_uf):
        de = ("FROM achados a JOIN classificacoes k ON k.classificacao_id = a.classificacao_id "
              "JOIN urls u ON u.url_id = k.url_id WHERE k.run_id = ?")
        confirmado = "a.verificado = 1 AND COALESCE(a.status_final, '') <> 'descartado'"
        total = self._um("SELECT COUNT(*) AS n, SUM(CASE WHEN a.evidencia_confere = 1 THEN 1 ELSE 0 END) AS evidencia_ok, "
                         "SUM(CASE WHEN a.verificado = 1 THEN 1 ELSE 0 END) AS verificados, "
                         f"SUM(CASE WHEN {confirmado} THEN 1 ELSE 0 END) AS confirmados {de}", (run_id,))
        lidas = [l["uf"] for l in self._consulta(
            "SELECT DISTINCT uf FROM classificacoes WHERE run_id = ? AND uf IS NOT NULL ORDER BY uf", (run_id,))]
        por = [{"uf": l["uf"], "n": l["n"], "verificados": l["verificados"] or 0, "confirmados": l["confirmados"] or 0}
               for l in self._consulta(
                   "SELECT a.uf AS uf, COUNT(*) AS n, SUM(CASE WHEN a.verificado = 1 THEN 1 ELSE 0 END) AS verificados, "
                   f"SUM(CASE WHEN {confirmado} THEN 1 ELSE 0 END) AS confirmados {de} AND a.uf IS NOT NULL "
                   "GROUP BY a.uf ORDER BY a.uf", (run_id,))]
        tecnologias = [{"chave": l["chave"], "n": l["n"]} for l in self._consulta(
            f"SELECT a.tecnologia AS chave, COUNT(*) AS n {de} AND a.tecnologia IS NOT NULL "
            "GROUP BY a.tecnologia ORDER BY n DESC, a.tecnologia", (run_id,))]
        linhas = self._consulta(
            "SELECT * FROM (SELECT a.achado_id AS id, a.uf AS uf, a.tecnologia AS tecnologia, a.evidencia AS trecho, "
            "u.url_original AS url, u.fonte_oficial AS oficial, k.cidade AS cidade, "
            f"ROW_NUMBER() OVER (PARTITION BY a.uf ORDER BY a.achado_id) AS posicao {de}) AS ranking "
            "WHERE ranking.posicao <= ? AND ranking.uf IS NOT NULL ORDER BY ranking.uf, ranking.posicao", (run_id, por_uf))
        exemplos = {p["uf"]: [] for p in por}
        for l in linhas:
            exemplos.setdefault(l["uf"], []).append({"id": l["id"], "tecnologia": l["tecnologia"], "trecho": l["trecho"],
                                                     "url": l["url"], "oficial": bool(l["oficial"]), "cidade": l["cidade"]})
        return {"n": total["n"] or 0, "evidencia_ok": total["evidencia_ok"] or 0, "verificados": total["verificados"] or 0,
                "confirmados": total["confirmados"] or 0, "ufs_lidas": lidas, "por_uf": por, "tecnologias": tecnologias,
                "exemplos": exemplos}

    @staticmethod
    def _item_achado(l):
        cidade = l["cidade"]
        cidade = cidade.strip() if isinstance(cidade, str) else ""
        return {"tipo": "achado", "id": l["achado_id"], "titulo": f"{l['uf']}" + (f" · {cidade}" if cidade else ""),
                "detalhe": l["tecnologia"], "trecho": l["evidencia"]}

    @staticmethod
    def _item_referencia(referencia_id, dominio, url_original, titulos):
        return {"tipo": "referencia", "id": referencia_id, "titulo": titulos.get(referencia_id, url_original),
                "detalhe": dominio, "trecho": None}

    @staticmethod
    def _detalhe_documento(formato, n_paginas):
        if formato == "pdf":
            rotulo, unidade = "PDF", ("página", "páginas")
        elif formato == "html":
            rotulo, unidade = "HTML", ("seção", "seções")
        else:
            return str(formato)
        if type(n_paginas) is int and n_paginas >= 1:
            return f"{rotulo}, {n_paginas} {unidade[0] if n_paginas == 1 else unidade[1]}"
        return rotulo

    def _titulos_de_referencias(self, ids):
        """Título de cada referência: o primeiro não vazio (depois de strip, em Python) entre as suas ocorrências, na ordem delas."""
        marcas = ",".join("?" * len(ids)) or "NULL"
        titulos = {}
        for l in self._consulta(f"SELECT referencia_id, titulo FROM ocorrencias_web WHERE referencia_id IN ({marcas}) "
                                "ORDER BY ocorrencia_id", tuple(ids)):
            if l["referencia_id"] not in titulos and isinstance(l["titulo"], str) and l["titulo"].strip():
                titulos[l["referencia_id"]] = l["titulo"].strip()
        return titulos

    def opcoes_chamadas(self):
        return {"etapas": [l["etapa"] for l in self._consulta("SELECT DISTINCT etapa FROM chamadas ORDER BY etapa")],
                "provedores": [l["provedor"] for l in self._consulta("SELECT DISTINCT provedor FROM chamadas ORDER BY provedor")],
                "runs": [l["run_id"] for l in self._consulta("SELECT run_id FROM execucoes ORDER BY iniciado_em DESC, rowid DESC")]}

    def chamadas(self, filtros, pagina=1, por_pagina=50):
        por_pagina = min(max(int(por_pagina), 1), LIMITE_POR_PAGINA)
        cond, args = [], []
        for chave, coluna in (("run", "run_id"), ("etapa", "etapa"), ("provedor", "provedor"), ("uf", "uf")):
            if filtros.get(chave) not in (None, ""):
                cond.append(f"{coluna} = ?")
                args.append(filtros[chave])
        if filtros.get("resultado") in ("ok", "falha"):
            cond.append("sucesso = ?")
            args.append(1 if filtros["resultado"] == "ok" else 0)
        # bloqueios pelo robots.txt: o motivo e o comeco do texto de erro (com ou sem `_apos_redirecionamento`), como na view v_resultado_download
        motivo = {"robots_proibido": "bloqueado_por_robots", "robots_inacessivel": "robots_inacessivel"}.get(filtros.get("resultado"))
        if motivo:
            cond.append("sucesso = 0 AND erro LIKE ?")
            args.append(motivo + "%")
        q = (filtros.get("q") or "").strip()
        if q:
            cond.append("(erro LIKE ? ESCAPE '\\' OR alvo_id LIKE ? ESCAPE '\\')")
            args += ["%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"] * 2
        onde = (" WHERE " + " AND ".join(cond)) if cond else ""
        total = self._um(f"SELECT COUNT(*) AS n FROM chamadas{onde}", args)["n"]
        itens = self._consulta(
            f"""SELECT chamada_id, run_id, etapa, provedor, operacao, alvo_tipo, alvo_id, uf, sucesso, http_status, tentativas,
                       latencia_ms, custo_usd, tokens_entrada, tokens_saida, erro, requisitado_em
                FROM chamadas{onde} ORDER BY requisitado_em DESC, chamada_id DESC LIMIT ? OFFSET ?""", args + [por_pagina, (pagina - 1) * por_pagina])
        return {"total": total, "pagina": pagina, "por_pagina": por_pagina, "itens": itens}

    def chamada(self, chamada_id):
        c = self._um("SELECT * FROM chamadas WHERE chamada_id=?", (chamada_id,))
        if c is None:
            return None
        c["classificacao"] = self._um("""SELECT classificacao_id, uf, cidade, origem_texto, texto_truncado, n_chars_enviados, relevante,
                                                json_valido, n_achados, n_achados_invalidos, resposta_texto, prompt_versao
                                         FROM classificacoes WHERE chamada_id=?""", (chamada_id,))
        solucao = "a.nome_solucao, " if self._tem_coluna("achados", "nome_solucao") else ""
        c["achados"] = self._consulta(f"""SELECT {solucao}a.achado_id, a.tecnologia, a.status_reportado, a.confianca, a.evidencia_confere
                                         FROM achados a JOIN classificacoes k ON k.classificacao_id=a.classificacao_id
                                         WHERE k.chamada_id=? ORDER BY a.achado_id""", (chamada_id,)) if c["classificacao"] else []
        c["pagina_baixada"] = self._um("""SELECT pagina_id, url_final, http_status, content_type, n_bytes, truncado, texto_path, n_chars,
                                         extrator, extracao_ok, motivo_falha FROM paginas WHERE chamada_id=?""", (chamada_id,))
        return c

    # ---------- literatura ----------
    _ORDEM_ARTIGOS = "(n_termos + n_bases_manuais) DESC, COALESCE(citacoes, 0) DESC, artigo_id"
    @property
    def _BASE_ARTIGOS(self):
        """Artigos com a triagem humana e, quando existe, o veredito atual da triagem de escopo por LLM (`llm_*`)."""
        juncao, colunas = self.juncao_triagem_escopo_artigos()
        return f"""
        SELECT a.artigo_id, a.titulo, a.ano, a.citacoes, a.link, a.autores_publicacao, a.snippet,
               (SELECT COUNT(DISTINCT o.termo_id) FROM r_ocorrencias o WHERE o.artigo_id=a.artigo_id) AS n_termos,
               (SELECT COUNT(DISTINCT m.base) FROM ocorrencias_manuais m WHERE m.artigo_id=a.artigo_id) AS n_bases_manuais,
               COALESCE(t.decisao, 'pendente') AS decisao, t.motivo, t.revisor, t.revisado_em,
               COALESCE(t.decisao_texto_completo, 'pendente') AS decisao_texto_completo, t.motivo_texto_completo,
               t.confirmado_em_base, t.link_confirmado, {colunas}
        FROM r_artigos a LEFT JOIN triagem t ON t.artigo_id=a.artigo_id {juncao}"""

    @staticmethod
    def _onde_artigos(filtros):
        cond, args = [], []
        if filtros.get("decisao") in ("pendente", "incluir", "excluir"):
            cond.append("decisao = ?")
            args.append(filtros["decisao"])
        llm = filtros.get("llm")
        if llm == "sem_avaliacao":
            cond.append("llm_status IS NULL")
        elif llm in ("elegivel", "quarentena", "excluido"):
            cond.append("llm_status = ?")
            args.append(llm)
        elif llm == "oculto":
            cond.append("llm_oculto = 1")
        elif llm != "todos":                       # padrao: some o que o modelo excluiu, salvo decisao humana (nunca apaga)
            cond.append("llm_oculto = 0")
        if filtros.get("multi") == "1":
            cond.append("(n_termos + n_bases_manuais) >= 2")
        if filtros.get("termo"):
            cond.append("artigo_id IN (SELECT artigo_id FROM r_ocorrencias WHERE termo_id = ?)")
            args.append(filtros["termo"])
        if filtros.get("base"):
            cond.append("artigo_id IN (SELECT artigo_id FROM ocorrencias_manuais WHERE base = ?)")
            args.append(filtros["base"])
        for chave, op in (("ano_de", ">="), ("ano_ate", "<=")):
            if str(filtros.get(chave, "")).isdigit():
                cond.append(f"ano {op} ?")
                args.append(int(filtros[chave]))
        q = (filtros.get("q") or "").strip()
        if q:
            cond.append("(titulo LIKE ? ESCAPE '\\' OR snippet LIKE ? ESCAPE '\\' OR autores_publicacao LIKE ? ESCAPE '\\')")
            args += ["%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"] * 3
        return (" WHERE " + " AND ".join(cond)) if cond else "", args

    @staticmethod
    def _pontuar(item):
        item["relevancia"] = pontuar_relevancia(item.get("titulo"), item.get("snippet"), item.get("autores_publicacao"), item.get("link"))
        return item

    def _artigos_em_memoria(self, filtros, onde, args):
        """Todos os artigos dos filtros SQL, na ordem da triagem, ja com a relevancia, filtrados por `rel` e, se pedido,
        reordenados por relevancia (ordenacao estavel: empates mantem a ordem da triagem). A relevancia e calculada em Python,
        por isso este caminho le tudo e pagina na memoria; o acervo e de alguns milhares de artigos."""
        linhas = self._consulta(f"SELECT * FROM ({self._BASE_ARTIGOS}){onde} ORDER BY {self._ORDEM_ARTIGOS}", args)
        itens = [self._pontuar(l) for l in linhas]
        if filtros.get("rel") in NIVEIS:
            itens = [i for i in itens if i["relevancia"]["nivel"] == filtros["rel"]]
        if filtros.get("brasil") in FILTRO_BRASIL:
            itens = [i for i in itens if self.relacao_com_o_brasil(i)[filtros["brasil"]]]
        if filtros.get("ordem") == "relevancia":
            itens.sort(key=lambda i: -i["relevancia"]["pontos"])
        return itens

    @staticmethod
    def relacao_com_o_brasil(item):
        """Dois indicios independentes de que o artigo tem a ver com o Brasil: o TEXTO cita o Brasil (marcadores no titulo, resumo,
        autores ou link: `dominio/relevancia.py`) e a IA (veredito atual da triagem de escopo, so se valido) avaliou
        `escopo_geografico = brasil`. As categorias abaixo NAO se sobrepoem, exceto `sim` (a uniao de `certo` e `talvez`):
        certo = os dois indicios; talvez = so um; fora = a IA diz internacional e o texto nao cita o Brasil;
        sem = nenhum indicio e a IA nao disse internacional (indeterminado ou sem avaliacao).
        Devolve o valor de cada opcao do filtro `brasil` para este item."""
        texto = bool(item["relevancia"]["brasil"])
        ia = item.get("llm_escopo") == "brasil"
        fora = item.get("llm_escopo") == "internacional" and not texto
        return {"sim": texto or ia, "certo": texto and ia, "talvez": texto != ia, "fora": fora, "sem": not texto and not ia and not fora}

    @staticmethod
    def _precisa_de_pontuacao(filtros):
        return filtros.get("rel") in NIVEIS or filtros.get("brasil") in FILTRO_BRASIL or filtros.get("ordem") == "relevancia"

    def artigos(self, filtros, pagina=1, por_pagina=50):
        por_pagina = min(max(int(por_pagina), 1), LIMITE_POR_PAGINA)
        onde, args = self._onde_artigos(filtros)
        if self._precisa_de_pontuacao(filtros):
            todos = self._artigos_em_memoria(filtros, onde, args)
            inicio = (pagina - 1) * por_pagina
            return {"total": len(todos), "pagina": pagina, "por_pagina": por_pagina, "itens": todos[inicio:inicio + por_pagina],
                    "ocultos_llm": self._n_ocultos_llm(filtros)}
        base = f"SELECT * FROM ({self._BASE_ARTIGOS}){onde}"
        total = self._um(f"SELECT COUNT(*) AS n FROM ({base})", args)["n"]
        itens = self._consulta(f"{base} ORDER BY {self._ORDEM_ARTIGOS} LIMIT ? OFFSET ?", args + [por_pagina, (pagina - 1) * por_pagina])
        return {"total": total, "pagina": pagina, "por_pagina": por_pagina, "itens": [self._pontuar(i) for i in itens],
                "ocultos_llm": self._n_ocultos_llm(filtros)}

    def _n_ocultos_llm(self, filtros):
        """Quantos artigos os mesmos filtros mostrariam a mais se os excluidos pelo modelo aparecessem (0 se o filtro ja os mostra)."""
        if filtros.get("llm") in ("todos", "sem_avaliacao", "elegivel", "quarentena", "excluido", "oculto"):
            return 0
        f = {**filtros, "llm": "oculto"}
        onde, args = self._onde_artigos(f)
        if self._precisa_de_pontuacao(f):
            return len(self._artigos_em_memoria(f, onde, args))
        return self._um(f"SELECT COUNT(*) AS n FROM (SELECT * FROM ({self._BASE_ARTIGOS}){onde})", args)["n"]

    def ids_fila_triagem(self, filtros):
        onde, args = self._onde_artigos({**filtros, "decisao": "pendente"})
        if self._precisa_de_pontuacao(filtros):
            return [i["artigo_id"] for i in self._artigos_em_memoria(filtros, onde, args)]
        return [l["artigo_id"] for l in self._consulta(
            f"SELECT artigo_id FROM (SELECT * FROM ({self._BASE_ARTIGOS}){onde}) ORDER BY {self._ORDEM_ARTIGOS}", args)]

    def contagem_relevancia(self):
        """Quantos artigos do relatorio caem em cada nivel de relevancia (alta, media, baixa), sem os ocultos pelo modelo."""
        contagem = {n: 0 for n in NIVEIS}
        for l in self._consulta(f"SELECT titulo, snippet, autores_publicacao, link FROM ({self._BASE_ARTIGOS}) WHERE llm_oculto = 0"):
            contagem[pontuar_relevancia(l["titulo"], l["snippet"], l["autores_publicacao"], l["link"])["nivel"]] += 1
        return contagem

    def artigo(self, artigo_id):
        a = self._um(f"SELECT * FROM ({self._BASE_ARTIGOS}) WHERE artigo_id=?", (artigo_id,))
        if a is None:
            return None
        self._pontuar(a)
        a["llm"] = self.veredito_artigo(artigo_id)
        a["ocorrencias"] = self._consulta("""SELECT o.termo_id, o.run_id, o.posicao, o.citacoes_no_momento, c.pagina
                                             FROM r_ocorrencias o LEFT JOIN chamadas c ON c.chamada_id=o.chamada_id
                                             WHERE o.artigo_id=? ORDER BY o.termo_id, o.ocorrencia_id""", (artigo_id,))
        a["manuais"] = self._consulta("""SELECT base, termo_id, data_busca, posicao FROM ocorrencias_manuais
                                         WHERE artigo_id=? ORDER BY base, termo_id""", (artigo_id,))
        # a revisao independente (cega, so para o kappa) nao aparece aqui: um revisor nao ve a decisao do outro antes do consenso
        a["historico"] = self._consulta("""SELECT revisor, decisao, motivo, decisao_texto_completo, motivo_texto_completo, importado_em,
                                                  independente FROM triagem_revisoes WHERE artigo_id=? AND independente=0 ORDER BY revisao_id DESC""", (artigo_id,))
        return a

    def resumo_literatura(self) -> dict:
        """Contagens de literatura e triagem humana numa única consulta sobre os artigos."""
        d = self._um(
            f"""SELECT
                    COALESCE(SUM(llm_oculto = 0), 0) AS n_artigos,
                    COALESCE(SUM(llm_oculto = 0 AND (n_termos + n_bases_manuais) >= 2), 0) AS n_multi,
                    COALESCE(SUM(llm_oculto), 0) AS n_ocultos_llm,
                    COALESCE(SUM(llm_oculto = 0 AND decisao = 'incluir'), 0) AS incluidos,
                    COALESCE(SUM(llm_oculto = 0 AND decisao = 'excluir'), 0) AS excluidos,
                    COALESCE(SUM(llm_oculto = 0 AND decisao = 'pendente'), 0) AS pendentes
                FROM ({self._BASE_ARTIGOS})"""
        )
        return {k: int(d[k]) for k in ("n_artigos", "n_multi", "n_ocultos_llm", "incluidos", "excluidos", "pendentes")}

    def contagem_triagem(self):
        """Triagem humana dos artigos que aparecem por padrao; `ocultos_llm` = excluidos pelo modelo e ainda sem decisao humana."""
        r = self.resumo_literatura()
        return {
            "total": r["n_artigos"],
            "incluidos": r["incluidos"],
            "excluidos": r["excluidos"],
            "pendentes": r["pendentes"],
            "ocultos_llm": r["n_ocultos_llm"],
        }

    def referencia_web(self, referencia_id):
        """Uma referencia da busca de literatura na web, com as ocorrencias (da mais recente para a mais antiga), ou None."""
        r = self._um("SELECT referencia_id, url_original, url_normalizada, dominio, primeira_vez_run, primeira_vez_em "
                     "FROM referencias_web WHERE referencia_id = ?", (referencia_id,))
        if r is None:
            return None
        r = dict(r)
        r["ocorrencias"] = self._consulta(
            "SELECT o.run_id, o.conjunto, o.consulta_id, o.posicao, o.titulo, o.snippet, o.data_pub, c.requisitado_em "
            "FROM ocorrencias_web o JOIN chamadas c ON c.chamada_id = o.chamada_id WHERE o.referencia_id = ? "
            "ORDER BY c.requisitado_em DESC, o.ocorrencia_id DESC", (referencia_id,))
        return r

    def linhas_referencias_web(self):
        """As referencias da busca de literatura na web, com titulo e data da ocorrencia mais recente (D101) e as
        consultas e conjuntos que as acharam."""
        return self._consulta(SQL_REFERENCIAS_WEB)

    def linhas_validacao_vies(self):
        """A amostra da validacao da triagem do `vies` (RB34), na ordem de conferencia, com o que a pessoa le de cada item:
        titulo e trecho (da ocorrencia mais recente, para a referencia da web; D101), endereco e origem. Sem a tabela
        (banco aberto so para leitura antes de ganhar a tabela): lista vazia."""
        if self._um("SELECT 1 AS x FROM sqlite_master WHERE type='table' AND name='validacao_vies'") is None:
            return []
        return self._consulta(f"""
            SELECT v.*,
                   CASE v.fonte WHEN 'artigo' THEN a.titulo ELSE ({_OCORRENCIA_RECENTE.format(c="titulo")}) END AS titulo,
                   CASE v.fonte WHEN 'artigo' THEN a.snippet ELSE ({_OCORRENCIA_RECENTE.format(c="snippet")}) END AS trecho,
                   CASE v.fonte WHEN 'artigo' THEN a.link ELSE r.url_original END AS url,
                   CASE v.fonte WHEN 'artigo' THEN a.autores_publicacao ELSE r.dominio END AS origem
            FROM validacao_vies v
            LEFT JOIN artigos a ON v.fonte = 'artigo' AND a.artigo_id = v.item_id
            LEFT JOIN referencias_web r ON v.fonte = 'referencia' AND r.referencia_id = v.item_id
            ORDER BY v.ordem""")

    def linhas_artigos_das_consultas(self, consultas):
        """Os artigos que alguma das `consultas` (ids de termo) achou, com as consultas que os acharam."""
        if not consultas:
            return []
        marcas = ", ".join("?" for _ in consultas)
        linhas = self._consulta(SQL_ARTIGOS_DAS_CONSULTAS.format(marcas=marcas), tuple(consultas))
        por_linha = [{int(c) for c in str(l.pop("chamadas") or "").split(",") if c.strip()} for l in linhas]
        ids = sorted(set().union(*por_linha)) if por_linha else []
        chave = {}
        for i in range(0, len(ids), 500):                  # em lotes: o limite de parametros do SQLite
            lote = ids[i:i + 500]
            chave.update((r["chamada_id"], _idioma_da_chamada(r["parametros_json"])) for r in self._consulta(
                f"SELECT chamada_id, parametros_json FROM chamadas WHERE chamada_id IN ({', '.join('?' for _ in lote)})", tuple(lote)))
        for l, chamadas in zip(linhas, por_linha):
            l["idiomas"] = ",".join(sorted({chave.get(c, "outro") for c in chamadas}))
        return linhas

    def parametros_buscas_vies(self):
        """Parâmetros das chamadas das buscas web e Scholar nas execuções do relatório."""
        sql = """
            SELECT chamada_id, etapa, run_id, alvo_id, pagina, sucesso, parametros_json, n_retornados
            FROM r_chamadas
            WHERE etapa IN ('busca_literatura', 'busca_academica')
            ORDER BY chamada_id"""
        try:
            linhas = self._consulta(sql)
        except sqlite3.OperationalError:
            return {"web": [], "scholar": []}
        web = []
        scholar = []
        for l in linhas:
            param_raw = l.get("parametros_json")
            p = {}
            if param_raw:
                try:
                    dec = json.loads(param_raw)
                    if isinstance(dec, dict):
                        p = dec
                except (TypeError, ValueError):
                    pass
            etapa = l.get("etapa")
            if etapa == "busca_literatura":
                web.append({
                    "consulta_id": l.get("alvo_id"),
                    "run_id": l.get("run_id"),
                    "sucesso": l.get("sucesso"),
                    "max_resultados": p.get("max_results"),
                    "idiomas": p.get("search_language_filter"),
                    "pais": p.get("country"),
                    "n_retornados": l.get("n_retornados"),
                })
            elif etapa == "busca_academica":
                scholar.append({
                    "consulta_id": l.get("alvo_id"),
                    "run_id": l.get("run_id"),
                    "sucesso": l.get("sucesso"),
                    "interface": p.get("hl"),
                    "filtro_idioma": _idioma_da_chamada(param_raw),
                    "por_pagina": p.get("num"),
                    "pagina": l.get("pagina"),
                    "n_retornados": l.get("n_retornados"),
                })
        return {"web": web, "scholar": scholar}

    def triagem_vies_por_execucao(self):
        """Retorna as linhas distintas de triagem_escopo com prompt_versao e provedor da chamada para execuções no relatório."""
        sql = """
            SELECT DISTINCT t.run_id, t.prompt_versao AS versao, c.provedor
            FROM triagem_escopo t
            JOIN execucoes e ON e.run_id = t.run_id
            LEFT JOIN chamadas c ON c.chamada_id = t.chamada_id
            WHERE e.no_relatorio = 1"""
        try:
            return self._consulta(sql)
        except sqlite3.OperationalError:
            return []

    def ocorrencias_scholar_por_chamada(self):
        """Retorna ocorrências do Scholar nas execuções do relatório com metadados da chamada."""
        sql = """
            SELECT o.artigo_id, o.chamada_id, o.termo_id, c.parametros_json, c.pagina
            FROM r_ocorrencias o
            JOIN chamadas c ON c.chamada_id = o.chamada_id
            ORDER BY o.ocorrencia_id"""
        try:
            linhas = self._consulta(sql)
        except sqlite3.OperationalError:
            return []
        return [
            {
                "artigo_id": l.get("artigo_id"),
                "chamada_id": l.get("chamada_id"),
                "consulta_id": l.get("termo_id"),
                "filtro_idioma": _idioma_da_chamada(l.get("parametros_json")),
                "pagina": l.get("pagina"),
            }
            for l in linhas
        ]

    def linhas_casos_estaduais(self):
        """Os achados das execucoes do relatorio, com a pagina (titulo e data do resultado mais recente da mesma URL e UF,
        D101) e a fonte efetiva, para a planilha no modelo "Casos Estaduais" (D112)."""
        return self._consulta(SQL_CASOS_ESTADUAIS)

    def linhas_catalogo(self):
        """Linhas do catalogo de referencias, a mesma consulta do comando exportar-referencias."""
        return self._consulta(SQL_CATALOGO)

    def literatura(self):
        try:
            r = self.resumo_literatura()
            return {
                "por_ano": self._consulta("SELECT ano, n_artigos FROM v_artigos_por_ano WHERE ano IS NOT NULL ORDER BY ano"),
                "sem_ano": (self._um("SELECT COALESCE(SUM(n_artigos), 0) AS n FROM v_artigos_por_ano WHERE ano IS NULL") or {}).get("n", 0),
                "por_termo": self._consulta("""SELECT termo_id, COUNT(DISTINCT artigo_id) AS n_artigos FROM r_ocorrencias
                                               GROUP BY termo_id ORDER BY termo_id"""),
                "sobreposicao": self._consulta("SELECT termo_a, termo_b, n_em_comum FROM v_sobreposicao_termos"),
                "mais_citados": self._consulta(f"""SELECT artigo_id, titulo, ano, citacoes FROM ({self._BASE_ARTIGOS})
                                                  WHERE llm_oculto = 0 AND citacoes IS NOT NULL
                                                  ORDER BY citacoes DESC, artigo_id LIMIT 10"""),
                "manuais": self._consulta("SELECT * FROM v_manuais_resumo ORDER BY base"),
                "n_artigos": r["n_artigos"],
                # mesma regra do filtro `multi=1` da lista: termos distintos do Scholar + bases manuais distintas >= 2
                "n_multi": r["n_multi"],
                "n_ocultos_llm": r["n_ocultos_llm"],
                "com_citacoes": self._um(f"SELECT COUNT(*) AS n FROM ({self._BASE_ARTIGOS}) WHERE llm_oculto = 0 AND citacoes IS NOT NULL")["n"],
                "sem_citacoes": self._um(f"SELECT COUNT(*) AS n FROM ({self._BASE_ARTIGOS}) WHERE llm_oculto = 0 AND citacoes IS NULL")["n"],
            }
        except sqlite3.OperationalError:
            return {
                "por_ano": [],
                "sem_ano": 0,
                "por_termo": [],
                "sobreposicao": [],
                "mais_citados": [],
                "manuais": [],
                "n_artigos": 0,
                "n_multi": 0,
                "n_ocultos_llm": 0,
                "com_citacoes": 0,
                "sem_citacoes": 0,
            }

    def prisma(self):
        return {"caixas": self._consulta("SELECT ordem, fase, metrica, valor FROM v_prisma ORDER BY ordem"),
                "motivos": self._consulta("SELECT etapa, motivo, n FROM v_motivos_exclusao"),
                "n_buscas_manuais": self._um("SELECT COUNT(*) AS n FROM buscas_manuais")["n"],
                "n_buscas_scholar": self._um("SELECT COUNT(*) AS n FROM r_chamadas WHERE etapa='busca_academica'")["n"]}

    def historico_triagem_existe(self, artigo_id):
        return self._um("SELECT 1 AS x FROM triagem_revisoes WHERE artigo_id=? LIMIT 1", (artigo_id,)) is not None

    # ---------- achados ----------
    def _tem_solucao_na_fila(self):
        """O banco aberto ja tem `nome_solucao` na view da fila? (banco anterior ao prompt v4: a busca ignora o campo.)"""
        return any(l["name"] == "nome_solucao" for l in self._consulta("PRAGMA table_info(v_achados_revisao)"))

    @staticmethod
    def _onde(filtros, com_solucao=False):
        cond, args = [], []

        def simples(chave, coluna):
            if filtros.get(chave) not in (None, ""):
                cond.append(f"{coluna} = ?")
                args.append(filtros[chave])

        simples("uf", "uf")
        simples("tecnologia", "tecnologia")
        simples("status", "status_reportado")
        simples("confianca", "confianca")
        simples("origem", "origem_texto")
        simples("cidade", "cidade")
        if filtros.get("esfera") == "estadual":
            cond.append("cidade IS NULL")
        elif filtros.get("esfera") == "municipal":
            cond.append("cidade IS NOT NULL")
        if filtros.get("evidencia") in ("0", "1"):
            cond.append("COALESCE(evidencia_confere, 0) = ?")
            args.append(int(filtros["evidencia"]))
        if filtros.get("oficial") in ("0", "1"):
            cond.append("COALESCE(fonte_oficial_final, fonte_oficial, 0) = ?")
            args.append(int(filtros["oficial"]))
        if filtros.get("solucao") == "nomeada":                 # so achados em que o modelo citou o nome proprio da solucao
            cond.append("(nome_solucao IS NOT NULL AND TRIM(nome_solucao) <> '')" if com_solucao else "0")   # banco antigo: nenhuma tem nome
        pares = filtros.get("solucao_pares")                    # entidade (RC23): todas as grafias brutas (nome, uf) reunidas sob um nome canonico
        if pares is not None:
            if com_solucao and pares:
                cond.append("(" + " OR ".join("(nome_solucao = ? AND uf = ?)" for _ in pares) + ")")
                args += [x for par in pares for x in par]
            else:
                cond.append("0")                                # nome desconhecido, ou banco antigo sem a coluna: nenhum achado
        v = filtros.get("verificacao")
        if v == "pendente":
            cond.append("verificado = 0")
        elif v == "confirmado":
            cond.append("verificado = 1 AND COALESCE(status_final,'') <> 'descartado'")
        elif v == "descartado":
            cond.append("verificado = 1 AND status_final = 'descartado'")
        q = (filtros.get("q") or "").strip()
        if q:
            campos = ["evidencia", "fornecedor", "url"] + (["nome_solucao"] if com_solucao else [])
            cond.append("(" + " OR ".join(f"{c} LIKE ? ESCAPE '\\'" for c in campos) + ")")
            padrao = "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
            args += [padrao] * len(campos)
        return (" WHERE " + " AND ".join(cond)) if cond else "", args

    def achados(self, filtros, pagina=1, por_pagina=50):
        por_pagina = min(max(int(por_pagina), 1), LIMITE_POR_PAGINA)
        pagina = max(int(pagina), 1)
        onde, args = self._onde(filtros, self._tem_solucao_na_fila())
        total = self._um(f"SELECT COUNT(*) AS n FROM v_achados_revisao{onde}", args)["n"]
        itens = self._consulta(
            f"SELECT * FROM v_achados_revisao{onde} ORDER BY {ORDEM_FILA} LIMIT ? OFFSET ?",
            args + [por_pagina, (pagina - 1) * por_pagina])
        return {"total": total, "pagina": pagina, "por_pagina": por_pagina, "itens": itens}

    def ids_fila_revisao(self, filtros):
        onde, args = self._onde({**filtros, "verificacao": "pendente"}, self._tem_solucao_na_fila())
        return [l["achado_id"] for l in self._consulta(
            f"SELECT achado_id FROM v_achados_revisao{onde} ORDER BY {ORDEM_FILA}", args)]

    def achado(self, achado_id):
        solucao = "a.nome_solucao, " if self._tem_coluna("achados", "nome_solucao") else ""
        a = self._um(f"""
            SELECT {solucao}a.achado_id, a.uf, a.tecnologia, a.status_reportado, a.fornecedor, a.menciona_lgpd, a.evidencia,
                   a.evidencia_confere, a.confianca, a.confianca_original, a.evidencia_cita_tecnologia,
                   a.evidencia_cita_lgpd, a.verificado, a.status_final, a.verificado_por, a.verificado_em, a.observacao,
                   k.classificacao_id, k.run_id, k.url_id, k.pagina_id, k.origem_texto, k.texto_truncado,
                   k.n_chars_enviados, k.classificador, k.prompt_versao, k.cidade, k.relevante, k.n_achados,
                   u.url_original AS url, u.dominio, u.fonte_oficial,
                   p.url_final, p.texto_path, p.extracao_ok, p.dominio_final, p.fonte_oficial_final, p.http_status,
                   e.no_relatorio, e.config_hash
            FROM achados a
            JOIN classificacoes k ON k.classificacao_id=a.classificacao_id
            JOIN urls u ON u.url_id=k.url_id
            LEFT JOIN paginas p ON p.pagina_id=k.pagina_id
            JOIN execucoes e ON e.run_id=k.run_id
            WHERE a.achado_id=?""", (achado_id,))
        if a is None:
            return None
        origem = self._um("""SELECT r.titulo, r.snippet FROM resultados_web r JOIN chamadas c ON c.chamada_id = r.chamada_id
                             WHERE r.url_id=? AND r.uf=? ORDER BY c.requisitado_em DESC, r.resultado_id DESC LIMIT 1""",
                          (a["url_id"], a["uf"])) or {}
        a["titulo"], a["snippet"] = origem.get("titulo"), origem.get("snippet")
        a.setdefault("nome_solucao", None)
        # classificacao vigente do par (url, uf): se nao e a deste achado, ele foi substituido por uma classificacao mais recente
        # (ou melhor: ver r_classificacoes no schema). Continua abrindo, com aviso.
        vigente = self._um("SELECT classificacao_id, run_id, prompt_versao, origem_texto FROM r_classificacoes WHERE url_id=? AND uf=?",
                           (a["url_id"], a["uf"]))
        a["substituido_por"] = None
        if vigente and a["no_relatorio"] == 1 and vigente["classificacao_id"] != a["classificacao_id"]:
            vigente["achados"] = self._consulta(
                "SELECT achado_id, tecnologia, status_reportado, verificado, status_final FROM achados WHERE classificacao_id=? ORDER BY achado_id",
                (vigente["classificacao_id"],))
            a["substituido_por"] = vigente
        a["outros_achados_da_pagina"] = self._consulta(
            """SELECT achado_id, tecnologia, status_reportado, verificado, status_final FROM achados
               WHERE classificacao_id=? AND achado_id<>? ORDER BY achado_id""", (a["classificacao_id"], achado_id))
        return a

    def historico_achado(self, achado_id):
        # a revisao independente (cega, so para o kappa) nao aparece aqui: um revisor nao ve a decisao do outro antes do consenso
        sql = """SELECT verificado_por, status_final, observacao, importado_em, desfeita
                 FROM achados_revisoes WHERE achado_id=? {} ORDER BY revisao_id DESC"""
        try:
            return self._consulta(sql.format("AND independente=0"), (achado_id,))
        except sqlite3.OperationalError:          # banco ainda sem a coluna `independente` (aberto so para leitura, antes da migracao)
            return self._consulta(sql.format(""), (achado_id,))

    def tem_dados_estaduais(self) -> bool:
        """Indica se o banco possui ao menos um resultado da busca estadual na web."""
        if not self.existe():
            return False
        try:
            return self._um("SELECT 1 AS um FROM resultados_web LIMIT 1") is not None
        except sqlite3.OperationalError:
            return False

    def tem_decisao_para_desfazer(self, achado_id):
        """Ha uma decisao do painel nao desfeita E o achado ainda esta como ela o deixou (senao o desfazer seria recusado)."""
        l = self._um("""SELECT posterior_json FROM achados_revisoes WHERE achado_id=? AND anterior_json IS NOT NULL
                        AND posterior_json IS NOT NULL AND desfeita=0 ORDER BY revisao_id DESC LIMIT 1""", (achado_id,))
        atual = self._um("""SELECT verificado, status_final, verificado_por, verificado_em, observacao FROM achados
                            WHERE achado_id=?""", (achado_id,))
        return l is not None and atual is not None and json.loads(l["posterior_json"]) == atual

    def atividade_por_revisor(self) -> list[dict]:
        """Contabiliza eventos de decisão em achados e triagem agrupados por revisor e dia."""
        sql = """
            SELECT revisor, dia, SUM(achados) AS achados, SUM(artigos) AS artigos FROM (
              SELECT TRIM(verificado_por) AS revisor, substr(importado_em, 1, 10) AS dia, COUNT(*) AS achados, 0 AS artigos
              FROM achados_revisoes WHERE desfeita = 0 AND TRIM(COALESCE(verificado_por, '')) <> '' GROUP BY 1, 2
              UNION ALL
              SELECT TRIM(revisor), substr(importado_em, 1, 10), 0, COUNT(*)
              FROM triagem_revisoes WHERE TRIM(COALESCE(revisor, '')) <> '' GROUP BY 1, 2)
            GROUP BY revisor, dia ORDER BY dia DESC, revisor
        """
        return self._consulta(sql)

    def titulos_artigos(self, ids):
        """Titulo de cada artigo da lista (janela da fila lateral)."""
        if not ids:
            return {}
        marcas = ",".join("?" * len(ids))
        return {l["artigo_id"]: l["titulo"] for l in self._consulta(
            f"SELECT artigo_id, titulo FROM r_artigos WHERE artigo_id IN ({marcas})", tuple(ids))}

    def resumo_achados(self, ids):
        """Tecnologia, UF e cidade de cada achado da lista (janela da fila lateral)."""
        if not ids:
            return {}
        marcas = ",".join("?" * len(ids))
        return {l["achado_id"]: l for l in self._consulta(
            f"SELECT achado_id, tecnologia, uf, cidade FROM v_achados_revisao WHERE achado_id IN ({marcas})", tuple(ids))}

    @staticmethod
    def _formatar_celula_matriz(row):
        d = dict(row)
        pj = d.pop("problemas_json", None)
        d["problemas"] = json.loads(pj) if pj else []
        d["evidencia_confere"] = None if d["evidencia_confere"] is None else bool(d["evidencia_confere"])
        d["valido"] = None if d["valido"] is None else bool(d["valido"])
        return d

    @contextlib.contextmanager
    def _conexao_somente_leitura(self):
        """Abre uma única conexão SQLite somente leitura com transação iniciada e fecha ao sair."""
        conn = sqlite3.connect(f"file:{self._caminho.as_posix()}?mode=ro", uri=True)
        try:
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA busy_timeout = 5000")
            conn.execute("BEGIN")
            yield conn
        finally:
            conn.close()

    def matriz_literatura(self):
        """Colunas ativas, artigos admitidos com documento e células da matriz numa única conexão de leitura."""
        if not self.existe():
            return {"colunas": [], "linhas": [], "n_fora": 0, "n_sem_tipo": 0}
        with self._conexao_somente_leitura() as conn:
            q = lambda sql, args=(): [dict(linha) for linha in conn.execute(sql, args).fetchall()]
            try:
                colunas = q(
                    "SELECT coluna_id, rotulo, instrucao, fixa, ordem FROM matriz_colunas "
                    "WHERE ativa = 1 ORDER BY ordem, coluna_id")
                docs = q(
                    "SELECT d.documento_id, d.artigo_id, d.formato, d.n_paginas, d.origem, d.extrator, "
                    "d.enviado_por, d.criado_em, a.titulo, a.ano "
                    "FROM artigo_documentos d "
                    "JOIN artigos a ON a.artigo_id = d.artigo_id "
                    "ORDER BY d.artigo_id, d.documento_id DESC")
                paginas = q(
                    "SELECT p.documento_id, p.numero, p.texto "
                    "FROM documento_paginas p "
                    "JOIN (SELECT MAX(documento_id) AS documento_id FROM artigo_documentos GROUP BY artigo_id) atu "
                    "  ON atu.documento_id = p.documento_id "
                    "WHERE p.numero <= 3") if docs else []
                contagem_paginas = q(
                    "SELECT p.documento_id, COUNT(*) AS n "
                    "FROM documento_paginas p "
                    "JOIN (SELECT MAX(documento_id) AS documento_id FROM artigo_documentos GROUP BY artigo_id) atu "
                    "  ON atu.documento_id = p.documento_id "
                    "WHERE TRIM(COALESCE(p.texto, '')) <> '' "
                    "GROUP BY p.documento_id") if docs else []
                celulas = q(
                    "SELECT celula_id, artigo_id, coluna_id, documento_id, valor, evidencia, pagina, "
                    "evidencia_confere, valido, problemas_json, estado, chamada_id, prompt_versao, revisor, atualizado_em "
                    "FROM matriz_celulas") if docs else []
            except sqlite3.OperationalError:
                return {"colunas": [], "linhas": [], "n_fora": 0, "n_sem_tipo": 0}

            for c in colunas:
                c["fixa"] = bool(c["fixa"])

            com_texto = {r["documento_id"]: r["n"] for r in contagem_paginas}
            paginas_doc = {}
            for p in paginas:
                paginas_doc.setdefault(p["documento_id"], []).append((p["numero"], p["texto"]))

            por_artigo = {}
            for d in docs:
                aid = d["artigo_id"]
                if aid not in por_artigo:
                    did = d["documento_id"]
                    por_artigo[aid] = {
                        "artigo_id": aid,
                        "titulo": d["titulo"],
                        "ano": d["ano"],
                        "documento": {
                            "documento_id": did,
                            "formato": d["formato"],
                            "n_paginas": d["n_paginas"],
                            "paginas_com_texto": com_texto.get(did, 0),
                            "origem": d["origem"],
                            "extrator": d["extrator"],
                            "enviado_por": d["enviado_por"],
                            "criado_em": d["criado_em"],
                            "resumo": documentos.extrair_resumo_literal(paginas_doc.get(did, [])),
                        },
                        "celulas": {},
                    }

            for row in celulas:
                cel = self._formatar_celula_matriz(row)
                linha = por_artigo.get(cel["artigo_id"])
                if linha is not None:
                    linha["celulas"][cel["coluna_id"]] = cel

            if not por_artigo:
                return {"colunas": colunas, "linhas": [], "n_fora": 0, "n_sem_tipo": 0}

            ids_docs = list(por_artigo)
            situacoes = repositorio_sqlite.situacao_na_matriz_em(conn, ids_docs)
            triagens = repositorio_sqlite._ULTIMA_TRIAGEM.pop(id(conn), {})
            decisoes = {}
            for i in range(0, len(ids_docs), 500):
                lote = ids_docs[i:i + 500]
                marcas = ", ".join("?" for _ in lote)
                for r in q(f"SELECT artigo_id, decisao, revisor FROM triagem WHERE artigo_id IN ({marcas})", tuple(lote)):
                    decisoes[r["artigo_id"]] = (r["decisao"], r["revisor"])

        linhas = []
        n_fora = n_sem_tipo = 0
        for aid, linha in por_artigo.items():
            tipo = (triagens.get(aid) or {}).get("tipo_fonte")
            sit = situacoes[aid]
            tem_resumo = linha["documento"]["resumo"] is not None
            if sit is None or (sit == "excluido_por_pessoa" and matriz.admitido_na_matriz(tipo, tem_resumo)):
                dec, rev = decisoes.get(aid, (None, None))
                linha["tipo_fonte"] = tipo
                linha["decisao_humana"] = dec if dec in ("incluir", "excluir") else None
                linha["revisor_triagem"] = rev if dec in ("incluir", "excluir") else None
                linhas.append(linha)
            else:
                n_fora += 1
                if tipo is None:
                    n_sem_tipo += 1

        return {"colunas": colunas, "linhas": linhas, "n_fora": n_fora, "n_sem_tipo": n_sem_tipo}

    def celula_matriz(self, celula_id):
        """Dados completos de uma célula da matriz, texto da página citada e histórico."""
        try:
            row = self._um(
                "SELECT m.celula_id, m.artigo_id, m.coluna_id, m.documento_id, m.valor, m.evidencia, m.pagina, "
                "m.evidencia_confere, m.valido, m.problemas_json, m.estado, m.chamada_id, m.prompt_versao, "
                "m.revisor, m.atualizado_em, a.titulo, c.rotulo, c.instrucao "
                "FROM matriz_celulas m "
                "JOIN artigos a ON a.artigo_id = m.artigo_id "
                "JOIN matriz_colunas c ON c.coluna_id = m.coluna_id "
                "WHERE m.celula_id = ?", (celula_id,))
            if row is None:
                return None
            cel = self._formatar_celula_matriz(row)
            texto_pagina = None
            if cel["documento_id"] is not None and cel["pagina"] is not None:
                pag = self._um(
                    "SELECT texto FROM documento_paginas WHERE documento_id = ? AND numero = ?",
                    (cel["documento_id"], cel["pagina"]))
                if pag is not None:
                    texto_pagina = pag["texto"]
            revs = self._consulta(
                "SELECT revisao_id, acao, revisor, anterior_json, posterior_json, criado_em "
                "FROM matriz_revisoes WHERE celula_id = ? ORDER BY revisao_id", (celula_id,))
            with self._conexao_somente_leitura() as conn:
                fora = repositorio_sqlite.situacao_na_matriz_em(conn, [cel["artigo_id"]]).get(cel["artigo_id"])
        except sqlite3.OperationalError:
            return None

        cel["texto_pagina"] = texto_pagina
        cel["fora_da_matriz"] = fora
        cel["historico"] = [
            {
                "revisao_id": r["revisao_id"],
                "acao": r["acao"],
                "revisor": r["revisor"],
                "anterior": json.loads(r["anterior_json"]),
                "posterior": json.loads(r["posterior_json"]),
                "criado_em": r["criado_em"],
            }
            for r in revs
        ]
        return cel

    def doi_informado(self, artigo_id):
        """DOI informado pelo pesquisador para o artigo, com quem e quando; `None` sem o DOI ou sem a tabela."""
        try:
            linha = self._um(
                "SELECT doi, informado_por, informado_em FROM artigo_doi_informado WHERE artigo_id = ?", (artigo_id,))
        except sqlite3.OperationalError as exc:
            if "no such table" in str(exc):
                return None
            raise
        return None if linha is None else {"doi": linha["doi"], "informado_por": linha["informado_por"],
                                           "informado_em": linha["informado_em"]}

    def pdf_do_artigo(self, artigo_id):
        """Caminho guardado do documento mais recente do artigo, quando ele é um PDF; None sem documento, com HTML ou sem a tabela."""
        try:
            linha = self._um(
                "SELECT formato, raw_path FROM artigo_documentos WHERE artigo_id = ? ORDER BY documento_id DESC LIMIT 1",
                (artigo_id,))
        except sqlite3.OperationalError as exc:
            if "no such table" in str(exc):
                return None
            raise
        if linha is None or linha["formato"] != "pdf":
            return None
        return linha["raw_path"]

    def matriz_do_artigo(self, artigo_id):
        """Documento mais recente, colunas ativas e células de um artigo."""
        try:
            colunas = self._consulta(
                "SELECT coluna_id, rotulo, instrucao, fixa, ordem FROM matriz_colunas "
                "WHERE ativa = 1 ORDER BY ordem, coluna_id")
            for c in colunas:
                c["fixa"] = bool(c["fixa"])
            doc_row = self._um(
                "SELECT documento_id, formato, n_paginas, origem, extrator, enviado_por, criado_em "
                "FROM artigo_documentos WHERE artigo_id = ? ORDER BY documento_id DESC LIMIT 1", (artigo_id,))
            documento = None
            if doc_row is not None:
                pags = self._consulta(
                    "SELECT texto FROM documento_paginas WHERE documento_id = ?", (doc_row["documento_id"],))
                documento = {
                    **doc_row,
                    "paginas_com_texto": sum(1 for p in pags if (p.get("texto") or "").strip()),
                }
            cel_rows = self._consulta(
                "SELECT celula_id, artigo_id, coluna_id, documento_id, valor, evidencia, pagina, "
                "evidencia_confere, valido, problemas_json, estado, chamada_id, prompt_versao, revisor, atualizado_em "
                "FROM matriz_celulas WHERE artigo_id = ?", (artigo_id,))
            with self._conexao_somente_leitura() as conn:
                fora = repositorio_sqlite.situacao_na_matriz_em(conn, [artigo_id]).get(artigo_id)
        except sqlite3.OperationalError:
            return {"documento": None, "colunas": [], "celulas": {}, "fora_da_matriz": None}

        celulas = {}
        for row in cel_rows:
            cel = self._formatar_celula_matriz(row)
            celulas[cel["coluna_id"]] = cel
        return {"documento": documento, "colunas": colunas, "celulas": celulas, "fora_da_matriz": fora}

    def obras_busca_literatura(self):
        """Obras visíveis na literatura e o documento mais recente de cada uma."""
        if not self.existe():
            return {"obras": [], "documentos": []}
        with self._conexao_somente_leitura() as conn:
            obras = [
                dict(linha)
                for linha in conn.execute(
                    f"SELECT artigo_id, titulo, ano, autores_publicacao, snippet "
                    f"FROM ({self._BASE_ARTIGOS}) b WHERE llm_oculto = 0 ORDER BY artigo_id"
                ).fetchall()
            ]
            documentos = [
                dict(linha)
                for linha in conn.execute(
                    f"SELECT d.artigo_id, MAX(d.documento_id) AS documento_id "
                    f"FROM artigo_documentos d "
                    f"JOIN ({self._BASE_ARTIGOS}) v ON v.artigo_id = d.artigo_id "
                    f"WHERE v.llm_oculto = 0 "
                    f"GROUP BY d.artigo_id "
                    f"ORDER BY d.artigo_id"
                ).fetchall()
            ]
        return {"obras": obras, "documentos": documentos}

    def paginas_busca_literatura(self, documento_ids):
        """Páginas não vazias dos documentos informados, ordenadas por documento e número."""
        ids = list(documento_ids)
        if not ids or not self.existe():
            return []
        paginas = []
        with self._conexao_somente_leitura() as conn:
            for i in range(0, len(ids), 500):
                lote = ids[i:i + 500]
                marcadores = ", ".join("?" for _ in lote)
                paginas.extend(
                    dict(linha)
                    for linha in conn.execute(
                        f"SELECT documento_id, numero, texto FROM documento_paginas "
                        f"WHERE documento_id IN ({marcadores}) AND TRIM(COALESCE(texto, '')) <> ''",
                        lote,
                    ).fetchall()
                )
        paginas.sort(key=lambda p: (p["documento_id"], p["numero"]))
        return paginas

    def andamento_da_execucao(self, run_id) -> dict:
        """Agregado leve das chamadas de uma execução para a página de andamento."""
        if not run_id:
            return {"chamadas": 0, "com_erro": 0, "custo_usd": 0.0, "ultima_chamada_em": None}
        linha = self._um(
            "SELECT COUNT(*) AS chamadas, "
            "SUM(CASE WHEN sucesso = 0 THEN 1 ELSE 0 END) AS com_erro, "
            "SUM(custo_usd) AS custo_usd, "
            "MAX(requisitado_em) AS ultima_chamada_em "
            "FROM chamadas WHERE run_id = ?",
            (run_id,),
        )
        if not linha:
            return {"chamadas": 0, "com_erro": 0, "custo_usd": 0.0, "ultima_chamada_em": None}
        return {
            "chamadas": int(linha["chamadas"] or 0),
            "com_erro": int(linha["com_erro"] or 0),
            "custo_usd": round(float(linha["custo_usd"] or 0), 6),
            "ultima_chamada_em": linha["ultima_chamada_em"],
        }

    def obras_parecidas(self, artigo_id, modelo, dimensao, k):
        """Devolve até `k` artigos (`k` None: todos) mais semelhantes a `artigo_id`, pelo vetor representativo de cada um."""
        if k is not None and (isinstance(k, bool) or not isinstance(k, int) or k < 1):
            raise ValueError("k inválido")
        if isinstance(artigo_id, bool) or not isinstance(artigo_id, int) or not (1 <= artigo_id <= 9223372036854775807):
            return None
        if not E.modelo_embedding_valido(modelo):
            return None
        if isinstance(dimensao, bool) or not isinstance(dimensao, int) or not (1 <= dimensao <= 8192):
            return None

        por_artigo = self._vetores_por_campo(modelo, dimensao)
        centro = self._centro_dos_textos(por_artigo)
        alvo = None
        candidatos = []
        for aid, campos in por_artigo.items():
            vetor = E.vetor_representativo(campos)
            if vetor is None:
                continue
            if aid == artigo_id:
                alvo = vetor
            else:
                candidatos.append((aid, vetor))
        if alvo is None:
            return None

        pares = E.vizinhos(artigo_id, alvo, candidatos, k, centro=centro)
        if not pares:
            return []
        return self._obras_de_pares(pares)

    def obras_por_vetor(self, vetor, modelo, dimensao, k):
        """Devolve os artigos mais semelhantes a um vetor dado (a busca por frase; `k` None: todos), cada um pelo melhor dos seus campos."""
        if k is not None and (isinstance(k, bool) or not isinstance(k, int) or k < 1):
            raise ValueError("k inválido")
        if not E.modelo_embedding_valido(modelo):
            return None
        if isinstance(dimensao, bool) or not isinstance(dimensao, int) or not (1 <= dimensao <= 8192):
            return None
        if not isinstance(vetor, (list, tuple)):
            return None
        try:
            alvo = E.floats_do_vetor(vetor, dimensao, "vetor inválido")
        except ValueError:
            return None
        if all(v == 0 for v in alvo):
            return None
        try:
            por_artigo = self._vetores_por_campo(modelo, dimensao)
        except sqlite3.OperationalError as exc:
            if "no such table" in str(exc):
                return []
            raise
        candidatos = [(aid, campos) for aid, campos in por_artigo.items() if campos]
        pares = E.vizinhos_por_campo(alvo, candidatos, k, centro=self._centro_dos_textos(por_artigo))
        if not pares:
            return []
        titulos = self._titulos([aid for aid, *_ in pares])
        return [
            {"artigo_id": aid, "titulo": titulos.get(aid, ""), "similaridade": nota, "campo": campo, "notas": notas}
            for aid, nota, campo, notas in pares
        ]

    def tem_indice_semantico(self, modelo, dimensao) -> bool:
        """Indica se há algum vetor gravado para `modelo` e `dimensao`; banco sem a tabela `embeddings` responde `False`."""
        try:
            return bool(self._consulta("SELECT 1 FROM embeddings WHERE modelo = ? AND dimensao = ? LIMIT 1", (modelo, dimensao)))
        except sqlite3.OperationalError as exc:
            if "no such table" in str(exc):
                return False
            raise

    def _vetores_por_campo(self, modelo, dimensao):
        """Dict `{artigo_id: {campo: vetor}}` com o vetor mais recente de cada campo; vetor que `vetor_gravado` recusa fica de fora, sem voltar a um anterior."""
        rows = self._consulta(
            "SELECT artigo_id, campo, vetor FROM embeddings "
            "WHERE embedding_id IN ("
            "  SELECT MAX(embedding_id) FROM embeddings WHERE modelo = ? AND dimensao = ? GROUP BY artigo_id, campo"
            ")",
            (modelo, dimensao),
        )
        saida = {}
        for row in rows:
            campos = saida.setdefault(row["artigo_id"], {})
            try:
                campos[row["campo"]] = E.vetor_gravado(row["vetor"], dimensao)
            except ValueError:
                pass
        return saida

    def detalhes_das_obras(self, ids):
        """Autores, ano, trecho e resumo de cada obra de `ids`, em duas consultas; id que não está em `artigos` fica de fora."""
        ids = list(dict.fromkeys(ids))
        if not ids:
            return {}
        marcas = ", ".join("?" for _ in ids)
        artigos = self._consulta(
            f"SELECT artigo_id, autores_publicacao, ano, snippet, primeira_vez_em, citacoes FROM artigos "
            f"WHERE artigo_id IN ({marcas})",
            tuple(ids),
        )
        try:
            meta = self._consulta(
                f"SELECT artigo_id, fonte, resumo FROM artigo_metadados WHERE artigo_id IN ({marcas})", tuple(ids)
            )
            resumos = repositorio_sqlite.resumo_por_artigo((r["artigo_id"], r["fonte"], r["resumo"]) for r in meta)
        except sqlite3.OperationalError as exc:
            if "no such table" not in str(exc):
                raise
            resumos = {}
        return {
            a["artigo_id"]: {
                "autores": a["autores_publicacao"],
                "ano": a["ano"],
                "trecho": a["snippet"],
                "resumo": resumos.get(a["artigo_id"]),
                "encontrada_em": a["primeira_vez_em"],
                "citacoes": a["citacoes"],
            }
            for a in artigos
        }

    def _centro_dos_textos(self, por_artigo):
        """Centro (vetor médio) de todos os textos com vetor, ou None abaixo de `E.MIN_TEXTOS_CENTRO` textos."""
        todos = [v for campos in por_artigo.values() for v in campos.values()]
        return E.centro(todos) if len(todos) >= E.MIN_TEXTOS_CENTRO else None

    def _titulos(self, ids):
        """Títulos dos `ids` numa só consulta: `{artigo_id: titulo}`."""
        marcas = ", ".join("?" for _ in ids)
        return {
            r["artigo_id"]: r["titulo"]
            for r in self._consulta(f"SELECT artigo_id, titulo FROM artigos WHERE artigo_id IN ({marcas})", tuple(ids))
        }

    def _obras_de_pares(self, pares):
        """Transforma `[(artigo_id, similaridade)]` em dicts com o título, numa só consulta."""
        titulos = self._titulos([aid for aid, _ in pares])
        return [
            {"artigo_id": aid, "titulo": titulos.get(aid, ""), "similaridade": sim}
            for aid, sim in pares
        ]

    def artigos_para_buscar_documento(self, limite=None, ids=None, repetir=False):
        """Artigos admitidos na matriz sem documento gravado (leitura do painel)."""
        repositorio_sqlite.validar_limite_positivo(limite)
        if not self.existe():
            return []
        with self._conexao_somente_leitura() as conn:
            try:
                return repositorio_sqlite.artigos_para_buscar_documento_em(
                    conn, limite=limite, ids=ids, repetir=repetir
                )
            except sqlite3.OperationalError:
                return []

    def ultima_tentativa_documento(self, ids):
        """Última tentativa registrada em `chamadas` (`matriz_documento`) para cada artigo de `ids`."""
        ids_validos = repositorio_sqlite.validar_ids_artigos(ids)
        if not self.existe():
            return {}
        with self._conexao_somente_leitura() as conn:
            try:
                return repositorio_sqlite.ultima_tentativa_documento_em(conn, ids_validos)
            except sqlite3.OperationalError:
                return {}

    def cadastro_termos(self):
        """Retorna os termos e conjuntos do cadastro, ou `([], [])` se as tabelas não existirem."""
        try:
            linhas_conjuntos = self._consulta("SELECT nome, descricao, arquivado FROM conjuntos_termos ORDER BY nome")
            linhas_termos = self._consulta(
                "SELECT codigo, texto, idioma, grupo, conjunto, pai, variante, arquivado FROM termos_cadastro"
            )
        except sqlite3.OperationalError:
            return [], []
        return cadastro_termos.cadastro_de_linhas(linhas_termos, linhas_conjuntos)

    def termos_temporarios(self) -> dict[str, str]:
        """Retorna `{codigo: texto}` das consultas livres ativas (não promovidas) em ordem numérica de `LX`."""
        try:
            linhas = self._consulta("SELECT codigo, texto FROM termos_temporarios WHERE promovido_para IS NULL")
        except sqlite3.OperationalError:
            return {}

        def _chave_lx(linha):
            codigo = linha["codigo"]
            if re.fullmatch(r"LX[1-9][0-9]*", codigo):
                return (0, int(codigo[2:]))
            return (1, codigo)

        return {r["codigo"]: r["texto"] for r in sorted(linhas, key=_chave_lx)}

    def consultas_dispensadas(self) -> dict[str, str]:
        """Retorna `{codigo: dispensado_em}` das consultas livres dispensadas e ainda não promovidas (D220)."""
        try:
            linhas = self._consulta(
                "SELECT codigo, dispensado_em FROM termos_temporarios "
                "WHERE dispensado_em IS NOT NULL AND promovido_para IS NULL"
            )
        except sqlite3.OperationalError:
            return {}
        return {r["codigo"]: r["dispensado_em"] for r in linhas}

    def promovido_de(self, codigo: str) -> str | None:
        """Retorna o código padrão para o qual `codigo` foi promovido, ou `None`."""
        try:
            linhas = self._consulta(
                "SELECT promovido_para FROM termos_temporarios WHERE codigo = ?",
                (codigo,),
            )
        except sqlite3.OperationalError:
            return None
        if not linhas:
            return None
        return linhas[0]["promovido_para"]

    def consulta_de_origem(self, codigo: str) -> str | None:
        """Retorna o código `LX` que originou `codigo` por promoção, ou `None`."""
        try:
            linhas = self._consulta(
                "SELECT codigo FROM termos_temporarios WHERE promovido_para = ? LIMIT 1",
                (codigo,),
            )
        except sqlite3.OperationalError:
            return None
        if not linhas:
            return None
        return linhas[0]["codigo"]

    def historico_cadastro(self, alvo: str, codigo: str) -> list[dict]:
        """Retorna o histórico cronológico de `codigo` para `alvo` (`termo` ou `conjunto`)."""
        try:
            return self._consulta(
                "SELECT acao, texto_antes, texto_depois, usuario, em "
                "FROM historico_termos WHERE alvo = ? AND codigo = ? ORDER BY historico_id",
                (alvo, codigo),
            )
        except sqlite3.OperationalError:
            return []

    def _contar_com_fallback(self, sql_com_join: str, sql_sem_join: str) -> dict[str, int]:
        try:
            linhas = self._consulta(sql_com_join)
        except sqlite3.OperationalError:
            try:
                linhas = self._consulta(sql_sem_join)
            except sqlite3.OperationalError:
                return {}
        return {r["cod"]: int(r["n"]) for r in linhas if r["cod"] is not None}

    def contagens_por_termo(self) -> dict[str, tuple[int, int]]:
        """Retorna `{codigo: (artigos, referencias)}` por dois agregados distintos."""
        artigos = self._contar_com_fallback(
            "SELECT COALESCE(t.promovido_para, o.termo_id) AS cod, COUNT(DISTINCT o.artigo_id) AS n "
            "FROM ocorrencias o LEFT JOIN termos_temporarios t ON t.codigo = o.termo_id "
            "GROUP BY COALESCE(t.promovido_para, o.termo_id)",
            "SELECT termo_id AS cod, COUNT(DISTINCT artigo_id) AS n FROM ocorrencias GROUP BY termo_id",
        )
        referencias = self._contar_com_fallback(
            "SELECT COALESCE(t.promovido_para, ow.consulta_id) AS cod, COUNT(DISTINCT ow.referencia_id) AS n "
            "FROM ocorrencias_web ow LEFT JOIN termos_temporarios t ON t.codigo = ow.consulta_id "
            "GROUP BY COALESCE(t.promovido_para, ow.consulta_id)",
            "SELECT consulta_id AS cod, COUNT(DISTINCT referencia_id) AS n FROM ocorrencias_web GROUP BY consulta_id",
        )
        codigos = set(artigos) | set(referencias)
        return {cod: (artigos.get(cod, 0), referencias.get(cod, 0)) for cod in codigos}

    def totais_por_conjunto(self) -> dict[str, tuple[int, int]]:
        """Retorna `{conjunto: (obras distintas, referências distintas)}` pelos códigos de cada conjunto no cadastro; um termo
        promovido conta para o código para o qual foi promovido, e a mesma obra achada por dois termos conta uma vez."""
        artigos = self._contar_com_fallback(
            "SELECT tc.conjunto AS cod, COUNT(DISTINCT o.artigo_id) AS n "
            "FROM ocorrencias o LEFT JOIN termos_temporarios t ON t.codigo = o.termo_id "
            "JOIN termos_cadastro tc ON tc.codigo = COALESCE(t.promovido_para, o.termo_id) GROUP BY tc.conjunto",
            "SELECT tc.conjunto AS cod, COUNT(DISTINCT o.artigo_id) AS n "
            "FROM ocorrencias o JOIN termos_cadastro tc ON tc.codigo = o.termo_id GROUP BY tc.conjunto",
        )
        referencias = self._contar_com_fallback(
            "SELECT tc.conjunto AS cod, COUNT(DISTINCT ow.referencia_id) AS n "
            "FROM ocorrencias_web ow LEFT JOIN termos_temporarios t ON t.codigo = ow.consulta_id "
            "JOIN termos_cadastro tc ON tc.codigo = COALESCE(t.promovido_para, ow.consulta_id) GROUP BY tc.conjunto",
            "SELECT tc.conjunto AS cod, COUNT(DISTINCT ow.referencia_id) AS n "
            "FROM ocorrencias_web ow JOIN termos_cadastro tc ON tc.codigo = ow.consulta_id GROUP BY tc.conjunto",
        )
        try:
            conjuntos = {l["conjunto"] for l in self._consulta("SELECT DISTINCT conjunto FROM termos_cadastro")
                         if l["conjunto"] is not None}
        except sqlite3.OperationalError:
            return {}
        return {cj: (artigos.get(cj, 0), referencias.get(cj, 0)) for cj in conjuntos}

    def _consultar_com_fallback(self, sql_com_join: str, sql_sem_join: str, codigo: str) -> list[dict]:
        try:
            return self._consulta(sql_com_join, (codigo,))
        except sqlite3.OperationalError:
            try:
                return self._consulta(sql_sem_join, (codigo,))
            except sqlite3.OperationalError:
                return []

    def resultados_do_termo(self, codigo: str) -> dict:
        """Retorna os artigos e referências distintos associados a `codigo` (ou promovidos para ele)."""
        artigos = self._consultar_com_fallback(
            "SELECT DISTINCT a.artigo_id, a.titulo, a.ano "
            "FROM ocorrencias o "
            "JOIN artigos a ON a.artigo_id = o.artigo_id "
            "LEFT JOIN termos_temporarios t ON t.codigo = o.termo_id "
            "WHERE COALESCE(t.promovido_para, o.termo_id) = ? "
            "ORDER BY a.artigo_id",
            "SELECT DISTINCT a.artigo_id, a.titulo, a.ano "
            "FROM ocorrencias o "
            "JOIN artigos a ON a.artigo_id = o.artigo_id "
            "WHERE o.termo_id = ? "
            "ORDER BY a.artigo_id",
            codigo,
        )
        referencias = self._consultar_com_fallback(
            "SELECT DISTINCT r.referencia_id, r.url_original, r.dominio "
            "FROM ocorrencias_web ow "
            "JOIN referencias_web r ON r.referencia_id = ow.referencia_id "
            "LEFT JOIN termos_temporarios t ON t.codigo = ow.consulta_id "
            "WHERE COALESCE(t.promovido_para, ow.consulta_id) = ? "
            "ORDER BY r.referencia_id",
            "SELECT DISTINCT r.referencia_id, r.url_original, r.dominio "
            "FROM ocorrencias_web ow "
            "JOIN referencias_web r ON r.referencia_id = ow.referencia_id "
            "WHERE ow.consulta_id = ? "
            "ORDER BY r.referencia_id",
            codigo,
        )
        return {"artigos": artigos, "referencias": referencias}

