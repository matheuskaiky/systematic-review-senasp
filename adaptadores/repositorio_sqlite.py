import hashlib
import json
import logging
import math
import re
import sqlite3
import uuid
from contextlib import contextmanager
from urllib.parse import urlsplit
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import pandas as pd
from dominio.modelos import CandidatoDownload, ItemClassificacao
from dominio.servicos import (normalizar_url, dominio_de, eh_oficial, chave_dedup_titulo, palavras_chave_tecnologia,
                              evidencia_cita_termo, evidencia_cita_lgpd, normalizar_status_final)
from dominio.casos_estaduais import ano_da_data
from dominio.entrada import separar_runs, juntar_runs
from dominio import autenticacao, cadastro_termos, documentos as DD, embeddings as DE, execucao_paga, matriz as DM
from dominio import prompt_execucao as PE
from infra.sqlite_wal import ligar_wal
from infra.util import agora
from adaptadores import pacote_coleta
from adaptadores.consultas_exportacao import CONSULTAS_EXPORTACAO
from dominio.sugestoes import CAMPOS_ACHADO, CAMPOS_ARTIGO, chave_autor, ficha_da_decisao


_ULTIMA_TRIAGEM = {}
_ID_BANCO_MAX = 9223372036854775807

_PRISOES_ARTIGO = (
    ("outra_busca", (
        ("ocorrencias_manuais", "artigo_id", None),
    )),
    ("decisao_humana", (
        ("triagem", "artigo_id", None),
        ("triagem_revisoes", "artigo_id", None),
        ("leitura_referencias", "artigo_id", None),
        ("matriz_celulas", "artigo_id", None),
        ("validacao_vies", "item_id", "fonte = 'artigo'"),
        ("sugestoes", "alvo_id", "alvo_tipo = 'artigo'"),
    )),
    ("dado_pago", (
        ("embeddings", "artigo_id", None),
        ("artigo_metadados", "artigo_id", None),
        ("artigo_documentos", "artigo_id", None),
        ("triagem_escopo", "item_id", "fonte = 'artigo'"),
    )),
)

_PRISOES_REFERENCIA = (
    ("outra_busca", ()),
    ("decisao_humana", (
        ("validacao_vies", "item_id", "fonte = 'referencia'"),
    )),
    ("dado_pago", (
        ("triagem_escopo", "item_id", "fonte = 'referencia'"),
    )),
)


def _id_inteiro_valido(valor) -> bool:
    return not isinstance(valor, bool) and isinstance(valor, int) and 1 <= valor <= _ID_BANCO_MAX


def _texto_sql_valido(valor) -> bool:
    if not isinstance(valor, str) or valor.strip() == "" or "\x00" in valor:
        return False
    try:
        valor.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def _somar_custos_banco(valores) -> Decimal:
    total = Decimal("0")
    for v in valores:
        if not execucao_paga.valor_usd_valido(v):
            raise ValueError("valor de custo inválido no banco")
        total += Decimal(str(v))
    if total > execucao_paga.MAX_VALOR_USD:
        raise ValueError("valor de custo inválido no banco")
    return total


def _validar_banco_e_agora_instante(banco, agora):
    if banco != "vies":
        raise ValueError(execucao_paga.M_BANCO)
    dt_agora = autenticacao.ler_instante(agora)
    if dt_agora is None:
        raise ValueError("agora precisa ter fuso horário")
    return dt_agora


def validar_limite_positivo(limite):
    """Confere que `limite` é `None` ou inteiro positivo (não booleano)."""
    if limite is not None and (isinstance(limite, bool) or not isinstance(limite, int) or limite < 1):
        raise ValueError("O limite deve ser um inteiro positivo.")


def validar_ids_artigos(ids) -> list[int]:
    """Valida e deduplica `ids` na ordem recebida, recusando fora de 1..9223372036854775807."""
    ids_unicos = []
    vistos = set()
    for x in ids:
        if isinstance(x, bool) or not isinstance(x, int) or x < 1:
            raise ValueError(f"ID de artigo inválido: {x!r}")
        if x > _ID_BANCO_MAX:
            raise ValueError(f"ID de artigo inválido: acima de {_ID_BANCO_MAX}")
        if x not in vistos:
            vistos.add(x)
            ids_unicos.append(x)
    return ids_unicos


def triagem_da_matriz_em(conn, ids):
    """Tipo de fonte e exclusão pelo modelo da última triagem válida com tipo para cada artigo."""
    ids_unicos = list(dict.fromkeys(ids))
    if not ids_unicos:
        return {}
    saida = {
        aid: {"tipo_fonte": None, "excluido_pelo_modelo": False, "excluido_por_pessoa": False}
        for aid in ids_unicos
    }
    for i in range(0, len(ids_unicos), 500):
        lote = ids_unicos[i:i + 500]
        marcas = ", ".join("?" for _ in lote)
        sql = (
            "SELECT te.item_id, te.tipo_fonte, te.status, t.decisao "
            "FROM ("
            "    SELECT item_id, tipo_fonte, status, "
            "           ROW_NUMBER() OVER (PARTITION BY item_id ORDER BY criado_em DESC, id DESC) AS pos "
            "    FROM triagem_escopo "
            f"   WHERE fonte = 'artigo' AND uf = '' AND valido = 1 AND tipo_fonte IS NOT NULL AND item_id IN ({marcas})"
            ") te "
            "LEFT JOIN triagem t ON t.artigo_id = te.item_id "
            "WHERE te.pos = 1"
        )
        try:
            rows = conn.execute(sql, tuple(lote)).fetchall()
        except sqlite3.OperationalError:
            return saida
        for row in rows:
            tipo = row["tipo_fonte"] if isinstance(row["tipo_fonte"], str) else None
            excluido = row["status"] == "excluido" and row["decisao"] in (None, "pendente")
            saida[row["item_id"]] = {
                "tipo_fonte": tipo,
                "excluido_pelo_modelo": excluido,
                "excluido_por_pessoa": row["decisao"] == "excluir",
            }
    if len(_ULTIMA_TRIAGEM) > 64:
        _ULTIMA_TRIAGEM.clear()
    _ULTIMA_TRIAGEM[id(conn)] = saida
    return saida


def artigos_para_buscar_documento_em(conn, limite=None, ids=None, repetir=False):
    """Artigos admitidos na matriz sem documento gravado, ordenados por `artigo_id`."""
    validar_limite_positivo(limite)
    params = ()
    if ids is not None:
        ids_unicos = list(dict.fromkeys(ids))
        if not ids_unicos:
            return []
        marcas = ", ".join("?" for _ in ids_unicos)
        sql = (
            f"SELECT a.artigo_id, a.titulo, a.link FROM artigos a "
            f"WHERE a.artigo_id IN ({marcas}) AND NOT EXISTS "
            f"(SELECT 1 FROM artigo_documentos d WHERE d.artigo_id = a.artigo_id) ORDER BY a.artigo_id"
        )
        params = tuple(ids_unicos)
    else:
        sql = (
            "SELECT a.artigo_id, a.titulo, a.link FROM artigos a "
            "WHERE NOT EXISTS (SELECT 1 FROM artigo_documentos d WHERE d.artigo_id = a.artigo_id) "
            "ORDER BY a.artigo_id"
        )
    candidatos = [dict(r) for r in conn.execute(sql, params).fetchall()]
    if not candidatos:
        return []
    triagens = triagem_da_matriz_em(conn, [a["artigo_id"] for a in candidatos])
    selecionados = [
        a for a in candidatos
        if triagens[a["artigo_id"]]["tipo_fonte"] is not None
        and not triagens[a["artigo_id"]]["excluido_pelo_modelo"]
        and not triagens[a["artigo_id"]]["excluido_por_pessoa"]
    ]
    if not repetir and selecionados:
        tentados = set()
        ids_sel = [str(a["artigo_id"]) for a in selecionados]
        for i in range(0, len(ids_sel), 500):
            lote = ids_sel[i:i + 500]
            marcas = ", ".join("?" for _ in lote)
            for r in conn.execute(
                f"SELECT DISTINCT alvo_id FROM chamadas WHERE etapa = 'matriz_documento' "
                f"AND alvo_tipo = 'artigo' AND alvo_id IN ({marcas})",
                tuple(lote),
            ).fetchall():
                tentados.add(r["alvo_id"])
        selecionados = [a for a in selecionados if str(a["artigo_id"]) not in tentados]
    return selecionados[:limite] if limite is not None else selecionados


def ultima_tentativa_documento_em(conn, ids):
    """Última tentativa registrada em `chamadas` (`matriz_documento`) para cada artigo de `ids`."""
    ids_unicos = validar_ids_artigos(ids)
    if not ids_unicos:
        return {}
    saida = {}
    for i in range(0, len(ids_unicos), 500):
        lote = [str(aid) for aid in ids_unicos[i:i + 500]]
        marcas = ", ".join("?" for _ in lote)
        sql = (
            "SELECT alvo_id, requisitado_em, http_status, erro "
            "FROM ("
            "    SELECT alvo_id, requisitado_em, http_status, erro, "
            "           ROW_NUMBER() OVER (PARTITION BY alvo_id ORDER BY chamada_id DESC) AS pos "
            "    FROM chamadas "
            "    WHERE etapa = 'matriz_documento' AND alvo_tipo = 'artigo' "
            f"     AND alvo_id IN ({marcas})"
            ") c "
            "WHERE c.pos = 1"
        )
        for r in conn.execute(sql, tuple(lote)).fetchall():
            saida[int(r["alvo_id"])] = {
                "requisitado_em": r["requisitado_em"],
                "http_status": r["http_status"],
                "erro": r["erro"],
            }
    return saida


def situacao_na_matriz_em(conn, ids):
    """Motivo pelo qual cada artigo fica fora da matriz (`None` quando entra), por precedência."""
    ids_unicos = list(dict.fromkeys(ids))
    if not ids_unicos:
        return {}
    triagens = triagem_da_matriz_em(conn, ids_unicos)
    saida = {}
    precisam_resumo = []
    for aid in ids_unicos:
        info = triagens[aid]
        if info["excluido_por_pessoa"]:
            saida[aid] = "excluido_por_pessoa"
        elif info["excluido_pelo_modelo"]:
            saida[aid] = "excluido_pelo_modelo"
        else:
            tipo = info["tipo_fonte"]
            base = DM.tipo_base(tipo)
            if base is not None and base not in DM.TIPOS_ADMITIDOS_MATRIZ:
                precisam_resumo.append(aid)
            else:
                saida[aid] = None if DM.admitido_na_matriz(tipo, False) else "regra"

    if precisam_resumo:
        docs_atuais = {}
        paginas_por_artigo = {}
        for i in range(0, len(precisam_resumo), 500):
            lote = precisam_resumo[i:i + 500]
            marcas = ", ".join("?" for _ in lote)
            sql = (
                "SELECT d.artigo_id, p.numero, p.texto "
                "FROM ("
                "    SELECT artigo_id, MAX(documento_id) AS documento_id "
                "    FROM artigo_documentos "
                f"   WHERE artigo_id IN ({marcas}) "
                "    GROUP BY artigo_id"
                ") d "
                "LEFT JOIN documento_paginas p "
                "  ON p.documento_id = d.documento_id AND p.numero <= 3 "
                "ORDER BY d.artigo_id, p.numero"
            )
            for row in conn.execute(sql, tuple(lote)).fetchall():
                aid = row["artigo_id"]
                docs_atuais[aid] = True
                if row["numero"] is not None:
                    paginas_por_artigo.setdefault(aid, []).append((row["numero"], row["texto"]))
        for aid in precisam_resumo:
            if aid not in docs_atuais:
                saida[aid] = None
            else:
                tem_resumo = DD.extrair_resumo_literal(paginas_por_artigo.get(aid, [])) is not None
                saida[aid] = None if DM.admitido_na_matriz(triagens[aid]["tipo_fonte"], tem_resumo) else "regra"
    return saida


def _v(x):
    return None if pd.isna(x) else x


def _int(x):
    return None if pd.isna(x) else int(x)


NAO_TRIADO = "nao-triado"              # valor de `versao` de um artigo sem decisao na triagem
NAO_VERIFICADO = "nao-verificado"      # valor de `versao` de um achado ainda sem verificacao


# colunas acrescentadas depois da primeira versao do schema: bancos antigos as recebem ao abrir
_COLUNAS_NOVAS = {
    "execucoes": {"ambiente_json": "TEXT", "no_relatorio": "INTEGER NOT NULL DEFAULT 1", "motivo_exclusao": "TEXT",
                  "excluida_em": "TEXT"},
    "paginas": {"dominio_final": "TEXT", "fonte_oficial_final": "INTEGER"},
    "selecao_download": {"auditoria": "INTEGER NOT NULL DEFAULT 0"},
    "achados": {"confianca_original": "TEXT", "evidencia_cita_tecnologia": "INTEGER", "evidencia_cita_lgpd": "INTEGER",
                "nome_solucao": "TEXT"},
    "triagem": {"decisao_texto_completo": "TEXT", "motivo_texto_completo": "TEXT"},
    "triagem_revisoes": {"independente": "INTEGER NOT NULL DEFAULT 0"},
    "achados_revisoes": {"anterior_json": "TEXT", "posterior_json": "TEXT", "desfeita": "INTEGER NOT NULL DEFAULT 0",
                         "independente": "INTEGER NOT NULL DEFAULT 0"},
    "resultados_web": {"cidade": "TEXT"},
    "classificacoes": {"cidade": "TEXT"},
    "triagem_escopo": {"tipo_fonte": "TEXT", "pais_escopo": "TEXT", "topicos": "TEXT", "eixo": "TEXT", "recorte": "TEXT"},
    "termos_temporarios": {"promovido_para": "TEXT", "dispensado_em": "TEXT", "dispensado_por": "TEXT"},
    "pedidos_execucao_paga": {"versao_cadastro": "TEXT"},
    "embeddings": {"campo": "TEXT NOT NULL DEFAULT 'ficha' CHECK (campo IN ('ficha', 'titulo', 'resumo', 'trecho'))"},
}


# Linhas do catalogo de referencias (exportar-referencias e o download pelo painel leem a mesma consulta)
SQL_CATALOGO = """
        WITH ult_triagem AS (
            SELECT item_id AS artigo_id, status AS status_escopo, tipo_documento, escopo_geografico, dominio_tematico
            FROM triagem_escopo
            WHERE fonte = 'artigo' AND uf = '' AND valido = 1
              AND id IN (
                  SELECT id FROM (
                      SELECT id, ROW_NUMBER() OVER (PARTITION BY item_id ORDER BY criado_em DESC, id DESC) AS pos
                      FROM triagem_escopo
                      WHERE fonte = 'artigo' AND uf = '' AND valido = 1
                  ) ult WHERE pos = 1
              )
        ),
        art_consultas AS (
            SELECT artigo_id, GROUP_CONCAT(query, '; ') AS consultas
            FROM (
                SELECT DISTINCT ro.artigo_id, vt.query
                FROM r_ocorrencias ro
                JOIN v_termos vt ON vt.termo_id = ro.termo_id
                ORDER BY vt.query
            )
            GROUP BY artigo_id
        ),
        art_termos AS (
            SELECT artigo_id, GROUP_CONCAT(termo_id, ', ') AS termos
            FROM (
                SELECT DISTINCT artigo_id, termo_id
                FROM r_ocorrencias
                ORDER BY termo_id
            )
            GROUP BY artigo_id
        )
        SELECT a.artigo_id, a.titulo, a.ano, a.link, a.autores_publicacao, a.citacoes,
               ut.status_escopo, ut.tipo_documento, ut.escopo_geografico, ut.dominio_tematico,
               ac.consultas, at.termos,
               COALESCE(tr.decisao, 'pendente') AS decisao,
               lr.categoria, lr.eixo, lr.prioridade, lr.status_leitura, lr.notas
        FROM r_artigos a
        LEFT JOIN ult_triagem ut ON ut.artigo_id = a.artigo_id
        LEFT JOIN triagem tr ON tr.artigo_id = a.artigo_id
        LEFT JOIN art_consultas ac ON ac.artigo_id = a.artigo_id
        LEFT JOIN art_termos at ON at.artigo_id = a.artigo_id
        LEFT JOIN leitura_referencias lr ON lr.artigo_id = a.artigo_id
        WHERE (ut.status_escopo IS NULL OR ut.status_escopo <> 'excluido')
          AND COALESCE(tr.decisao, 'pendente') <> 'excluir'
        ORDER BY a.artigo_id
        """


def resumo_por_artigo(linhas) -> dict[int, str]:
    """Primeiro resumo com texto de cada artigo, pela ordem das fontes: crossref, openalex e as demais em ordem alfabética.

    `linhas` é qualquer iterável de `(artigo_id, fonte, resumo)`, lido uma vez. O texto volta como foi gravado.
    """
    escolhidos = {}
    for aid, fonte, resumo in linhas:
        if not isinstance(resumo, str) or resumo.strip() == "":
            continue
        ordem = (0 if fonte == "crossref" else 1 if fonte == "openalex" else 2, str(fonte))
        if aid not in escolhidos or ordem < escolhidos[aid][0]:
            escolhidos[aid] = (ordem, resumo)
    return {aid: resumo for aid, (_, resumo) in escolhidos.items()}


class RepositorioSQLite:
    def __init__(self, caminho):
        caminho = Path(caminho)
        caminho.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(caminho)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")
        # Quem GRAVA espera ate 60 s por um bloqueio de leitura (o painel aberto pode estar lendo, e em /mnt/c uma leitura
        # lenta segura o banco). Com 5 s, uma classificacao longa morria com "database is locked" (16/10/2026).
        self.conn.execute("PRAGMA busy_timeout = 60000")
        # WAL: quem le nao espera quem grava (um escritor por vez continua valendo). O modo fica gravado no arquivo, entao so se
        # troca uma vez (a troca precisa do banco sem outra conexao aberta). synchronous=FULL vale por conexao e prioriza a
        # durabilidade das decisoes humanas confirmadas.
        ligar_wal(self.conn, caminho)
        self.conn.execute("PRAGMA synchronous = FULL")
        self._preparar_esquema()
        self._garantir_colunas()

    @staticmethod
    def _assinatura_do_esquema():
        texto = (Path(__file__).parent / "schema.sql").read_text(encoding="utf-8")
        return texto, hashlib.sha256((texto + json.dumps(_COLUNAS_NOVAS, sort_keys=True)).encode()).hexdigest()

    @classmethod
    def esquema_atualizado(cls, caminho):
        """So le (modo somente leitura): o esquema gravado no banco tem a mesma assinatura do codigo atual? Banco que nao
        existe conta como atualizado (quem o cria aplica o esquema). Serve ao painel, que abre o banco so para leitura."""
        caminho = Path(caminho)
        if not caminho.exists():
            return True
        conn = sqlite3.connect(f"file:{caminho.as_posix()}?mode=ro", uri=True)
        try:
            guardada = conn.execute("SELECT valor FROM meta_schema WHERE chave='assinatura'").fetchone()
        except sqlite3.Error:
            return False
        finally:
            conn.close()
        return bool(guardada) and guardada[0] == cls._assinatura_do_esquema()[1]

    def _preparar_esquema(self):
        """Cria ou atualiza o esquema SO quando ele mudou. Antes, cada processo que abria o banco derrubava e recriava as
        ~60 views, uma gravacao longa em /mnt/c que bloqueava quem ja estava gravando ("database is locked", 16/10/2026).
        A assinatura (hash do `schema.sql` e das colunas novas) fica em `meta_schema`; igual = nenhuma gravacao ao abrir."""
        texto, assinatura = self._assinatura_do_esquema()
        if self.conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='meta_schema'").fetchone():
            guardada = self.conn.execute("SELECT valor FROM meta_schema WHERE chave='assinatura'").fetchone()
            if guardada and guardada[0] == assinatura:
                return
        self.conn.executescript(texto)
        self._garantir_colunas()
        self.conn.execute("CREATE TABLE IF NOT EXISTS meta_schema (chave TEXT PRIMARY KEY, valor TEXT)")
        self.conn.execute("INSERT OR REPLACE INTO meta_schema (chave, valor) VALUES ('assinatura', ?)", (assinatura,))
        self.conn.commit()

    def _garantir_colunas(self):
        for tabela, colunas in _COLUNAS_NOVAS.items():
            existentes = {l["name"] for l in self.conn.execute(f"PRAGMA table_info({tabela})")}
            for coluna, tipo in colunas.items():
                if coluna not in existentes:
                    self.conn.execute(f"ALTER TABLE {tabela} ADD COLUMN {coluna} {tipo}")
        # paginas gravadas antes de existir o dominio final: preenche a partir de url_final
        for linha in self.conn.execute("SELECT pagina_id, url_final FROM paginas WHERE dominio_final IS NULL AND url_final IS NOT NULL").fetchall():
            dom = dominio_de(linha["url_final"])
            self.conn.execute("UPDATE paginas SET dominio_final=?, fonte_oficial_final=? WHERE pagina_id=?",
                              (dom, int(eh_oficial(dom)), linha["pagina_id"]))
        self._preencher_checagens_de_evidencia()
        self.conn.commit()

    def _preencher_checagens_de_evidencia(self):
        """Achados gravados antes das checagens de evidencia: calcula a partir da evidencia guardada e do vocabulario
        da propria execucao (config_json). Determinístico, sem LLM."""
        configs = {}
        for l in self.conn.execute(
                """SELECT a.achado_id, a.tecnologia, a.evidencia, k.run_id FROM achados a
                   JOIN classificacoes k ON k.classificacao_id=a.classificacao_id
                   WHERE a.evidencia_cita_tecnologia IS NULL OR a.evidencia_cita_lgpd IS NULL""").fetchall():
            if l["run_id"] not in configs:
                bruto = self.conn.execute("SELECT config_json FROM execucoes WHERE run_id=?", (l["run_id"],)).fetchone()
                try:
                    configs[l["run_id"]] = json.loads(bruto[0]).get("tecnologias") or {}
                except (TypeError, ValueError):
                    configs[l["run_id"]] = {}
            rotulo = configs[l["run_id"]].get(l["tecnologia"])
            cita = int(evidencia_cita_termo(l["evidencia"], palavras_chave_tecnologia(rotulo))) if rotulo else None
            self.conn.execute("UPDATE achados SET evidencia_cita_tecnologia=?, evidencia_cita_lgpd=? WHERE achado_id=?",
                              (cita, int(evidencia_cita_lgpd(l["evidencia"])), l["achado_id"]))

    def contar_falhas(self, run_id, chave):
        """Quantas chamadas com essa chave de idempotencia falharam nesta execucao."""
        return self.conn.execute("SELECT COUNT(*) FROM chamadas WHERE run_id=? AND chave_idempotencia=? AND sucesso=0",
                                 (run_id, chave)).fetchone()[0]

    def definir_no_relatorio(self, run_id, no_relatorio, motivo=None):
        """Marca uma execucao como dentro (1) ou fora (0) das views agregadas do relatorio. Nada e apagado."""
        if not self.conn.execute("SELECT 1 FROM execucoes WHERE run_id=?", (run_id,)).fetchone():
            raise SystemExit(f"Execução não encontrada: {run_id}")
        self.conn.execute("UPDATE execucoes SET no_relatorio=?, motivo_exclusao=?, excluida_em=? WHERE run_id=?",
                          (int(bool(no_relatorio)), None if no_relatorio else motivo, None if no_relatorio else agora(), run_id))
        self.conn.commit()

    # ---------- utilities ----------
    @contextmanager
    def trava_de_coleta(self):
        """Local: um usuario so, nada a travar."""
        yield

    def _inserir(self, tabela, **c):
        cols = ", ".join(c)
        marcas = ", ".join("?" for _ in c)
        return self.conn.execute(f"INSERT INTO {tabela} ({cols}) VALUES ({marcas})", tuple(c.values())).lastrowid

    def pacote_da_execucao(self, run_id):
        """O pacote (dados da coleta, sem brutos nem decisoes humanas) da execucao para enviar a nuvem (D99)."""
        return pacote_coleta.montar(self.conn, run_id)

    def juntar_pacote(self, pacote, usuario_id, agora):
        """Junta na base o pacote de uma execucao enviada (D100); devolve as contagens por tabela."""
        return pacote_coleta.juntar(self.conn, pacote, usuario_id, agora)

    def confirmar(self):
        self.conn.commit()

    def desfazer(self):
        self.conn.rollback()

    def pendente(self):
        """Ha gravacao ainda nao confirmada na transacao aberta."""
        return self.conn.in_transaction

    # ---------- run ----------
    def validar_runs_origem(self, runs):
        """Cada execucao de origem (--de) precisa existir; encerra com mensagem para a primeira que faltar."""
        for run in separar_runs(runs):
            if not self.conn.execute("SELECT 1 FROM execucoes WHERE run_id=?", (run,)).fetchone():
                raise SystemExit(f"Execução indicada em --de não encontrada: {run}")

    def iniciar_execucao(self, comando, config_hash, config_json, commit_git, retomar=None, run_origem=None,
                         ambiente_json=None):
        """`run_origem`: um run_id, ou varios (lista, ou texto separado por virgulas). A coluna `execucoes.run_origem`
        continua TEXT unica e guarda os run_id separados por virgula, na ordem dada (`dominio.entrada.separar_runs`
        os separa de novo)."""
        # C5: toda execucao indicada em --de precisa existir
        self.validar_runs_origem(run_origem)
        run_origem = juntar_runs(run_origem)
        if retomar:
            linha = self.conn.execute("SELECT config_hash FROM execucoes WHERE run_id=?", (retomar,)).fetchone()
            if not linha:
                raise SystemExit(f"run_id not found: {retomar}")
            if linha["config_hash"] != config_hash:
                raise SystemExit("The configuration has changed since that run. Start a new one (use --de to reuse data).")
            self.conn.execute("UPDATE execucoes SET status='em_andamento' WHERE run_id=?", (retomar,))
            if run_origem:                    # sem --de na retomada, preserva o valor guardado
                self.conn.execute("UPDATE execucoes SET run_origem=? WHERE run_id=?", (run_origem, retomar))
            # o codigo e o ambiente da retomada podem ser outros: ficam registrados, sem apagar os da execucao original
            self._inserir("execucoes_retomadas", run_id=retomar, retomado_em=agora(), commit_git=commit_git,
                          ambiente_json=ambiente_json)
            self.conn.commit()
            return retomar
        run_id = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S") + "_" + uuid.uuid4().hex[:6]     # UTC, como `agora()`
        self._inserir("execucoes", run_id=run_id, iniciado_em=agora(), comando=comando,
                      config_hash=config_hash, config_json=config_json, commit_git=commit_git,
                      run_origem=run_origem, ambiente_json=ambiente_json)
        self.conn.commit()
        return run_id

    def argumentos_da_execucao(self, run_id):
        """Argumentos da linha de comando com que a execucao foi criada (execucoes.ambiente_json): {} se nao houver registro
        (execucao inexistente ou coluna NULL), None se o registro estiver ilegivel (texto vazio, JSON invalido ou sem o formato
        esperado)."""
        linha = self.conn.execute("SELECT ambiente_json FROM execucoes WHERE run_id=?", (run_id,)).fetchone()
        if not linha or linha["ambiente_json"] is None:
            return {}
        try:
            ambiente = json.loads(linha["ambiente_json"])
        except ValueError:
            return None
        argumentos = ambiente.get("argumentos", {}) if isinstance(ambiente, dict) else None
        return argumentos if isinstance(argumentos, dict) else None

    def obter_run_origem(self, run_id):
        """C5: run_origem guardado para a execucao (None se nao houver). Com varias origens e o texto como foi gravado,
        separado por virgulas; use `dominio.entrada.separar_runs` para obter a lista."""
        linha = self.conn.execute("SELECT run_origem FROM execucoes WHERE run_id=?", (run_id,)).fetchone()
        return linha["run_origem"] if linha else None

    def _resumo(self, run_id):
        def q(sql):
            return self.conn.execute(sql, (run_id,)).fetchone()[0]
        return {
            "chamadas": q("SELECT COUNT(*) FROM chamadas WHERE run_id=?"),
            "sucesso": q("SELECT COALESCE(SUM(sucesso),0) FROM chamadas WHERE run_id=?"),
            "falhas": q("SELECT COUNT(*)-COALESCE(SUM(sucesso),0) FROM chamadas WHERE run_id=?"),
            "tokens_entrada": q("SELECT COALESCE(SUM(tokens_entrada),0) FROM chamadas WHERE run_id=?"),
            "tokens_saida": q("SELECT COALESCE(SUM(tokens_saida),0) FROM chamadas WHERE run_id=?"),
            "custo_usd": q("SELECT COALESCE(SUM(custo_usd),0) FROM chamadas WHERE run_id=?"),
            "latencia_media_ms": q("SELECT ROUND(AVG(latencia_ms)) FROM chamadas WHERE run_id=?"),
        }

    def finalizar_execucao(self, run_id, status):
        self.conn.execute("UPDATE execucoes SET finalizado_em=?, status=?, metricas_json=? WHERE run_id=?",
                          (agora(), status, json.dumps(self._resumo(run_id)), run_id))
        self.conn.commit()

    def registrar_saldo(self, run_id, provedor, momento, valor):
        self._inserir("saldos", run_id=run_id, provedor=provedor, momento=momento, valor=valor, registrado_em=agora())
        self.conn.commit()

    def registrar_metrica(self, run_id, chave, valor):
        self.conn.execute(
            "INSERT INTO metricas_run (run_id, chave, valor) VALUES (?,?,?) "
            "ON CONFLICT(run_id, chave) DO UPDATE SET valor=excluded.valor",
            (run_id, chave, valor),
        )

    # ---------- calls ----------
    def ja_feito(self, run_id, chave):
        return self.conn.execute("SELECT 1 FROM chamadas WHERE run_id=? AND chave_idempotencia=? AND sucesso=1",
                                 (run_id, chave)).fetchone() is not None

    def chaves_com_chamada(self, run_id, etapa):
        """Chaves dos itens que ja tiveram ao menos uma chamada (com sucesso ou nao) nesta execucao e etapa: o --limite conta estes."""
        return {l[0] for l in self.conn.execute("SELECT DISTINCT chave_idempotencia FROM chamadas WHERE run_id=? AND etapa=?",
                                                (run_id, etapa))}

    def resultado_chamada(self, run_id, chave):
        """C8: resultado guardado de uma chamada ja concluida (sucesso, n_retornados); None se ela nao foi concluida."""
        linha = self.conn.execute(
            "SELECT sucesso, n_retornados FROM chamadas WHERE run_id=? AND chave_idempotencia=? AND sucesso=1",
            (run_id, chave)).fetchone()
        return None if linha is None else (linha["sucesso"], linha["n_retornados"])

    def salvar_chamada(self, run_id, etapa, alvo_tipo, alvo_id, chave, registro, raw_path, raw_sha256,
                       uf=None, pagina=None):
        return self._inserir(
            "chamadas", run_id=run_id, etapa=etapa, provedor=registro.provedor, operacao=registro.operacao,
            alvo_tipo=alvo_tipo, alvo_id=alvo_id, uf=uf, pagina=pagina,
            parametros_json=json.dumps(registro.parametros, ensure_ascii=False, sort_keys=True, default=str),
            chave_idempotencia=chave, requisitado_em=registro.requisitado_em, http_status=registro.http_status,
            sucesso=int(registro.sucesso), tentativas=registro.tentativas, latencia_ms=registro.latencia_ms,
            id_externo=registro.id_externo, tokens_entrada=registro.tokens_entrada,
            tokens_saida=registro.tokens_saida, custo_usd=registro.custo_usd, erro=registro.erro,
            raw_path=raw_path, raw_sha256=raw_sha256,
            extras_json=json.dumps(registro.extras, ensure_ascii=False, default=str))

    def atualizar_chamada(self, chamada_id, **campos):
        permitidos = {"total_reportado", "n_retornados", "n_novos"}
        assert set(campos) <= permitidos
        sets = ", ".join(f"{k}=?" for k in campos)
        self.conn.execute(f"UPDATE chamadas SET {sets} WHERE chamada_id=?", (*campos.values(), chamada_id))

    # ---------- literature ----------
    def salvar_artigos(self, chamada_id, run_id, termo_id, artigos):
        novos = 0
        for a in artigos:
            chave = chave_dedup_titulo(a.titulo)
            linha = self.conn.execute("SELECT artigo_id FROM artigos WHERE chave_dedup=?", (chave,)).fetchone()
            if linha:
                artigo_id = linha["artigo_id"]
                self.conn.execute("UPDATE artigos SET citacoes=COALESCE(?, citacoes) WHERE artigo_id=?",
                                  (a.citacoes, artigo_id))
            else:
                artigo_id = self._inserir("artigos", chave_dedup=chave, titulo=a.titulo, link=a.link,
                                          autores_publicacao=a.autores_publicacao, ano=a.ano, snippet=a.snippet,
                                          citacoes=a.citacoes, primeira_vez_run=run_id, primeira_vez_em=agora())
                novos += 1
            self._inserir("ocorrencias", chamada_id=chamada_id, artigo_id=artigo_id, termo_id=termo_id,
                          run_id=run_id, posicao=a.posicao, citacoes_no_momento=a.citacoes)
        return novos

    # ---------- web ----------
    def salvar_resultados_web(self, chamada_id, run_id, consulta, resultados):
        novas = 0
        for r in resultados:
            norm = normalizar_url(r.url)
            linha = self.conn.execute("SELECT url_id FROM urls WHERE url_normalizada=?", (norm,)).fetchone()
            if linha:
                url_id = linha["url_id"]
            else:
                dom = dominio_de(norm)
                url_id = self._inserir("urls", url_normalizada=norm, url_original=r.url, dominio=dom,
                                       fonte_oficial=int(eh_oficial(dom)), primeira_vez_run=run_id,
                                       primeira_vez_em=agora())
                novas += 1
            self._inserir("resultados_web", chamada_id=chamada_id, run_id=run_id, consulta_id=consulta.id,
                          uf=consulta.uf, tecnologia=consulta.tecnologia, perfil=consulta.perfil, url_id=url_id,
                          posicao=r.posicao, titulo=r.titulo, snippet=r.snippet, data_pub=r.data,
                          cidade=consulta.cidade or None)
        return novas

    def salvar_referencias_web(self, chamada_id, run_id, conjunto, consulta_id, resultados):
        """Resultados de uma consulta da busca de literatura: a referencia (uma por URL normalizada, a primeira URL achada
        fica como original) e uma ocorrencia por resultado, na ordem da resposta. Devolve quantas referencias sao novas.
        Uma so leitura para as URLs ja gravadas; a URL repetida na mesma resposta vira uma referencia e duas ocorrencias."""
        normas = [normalizar_url(r.url) for r in resultados]
        unicas = list(dict.fromkeys(normas))
        ids = {}
        if unicas:
            ids = {l["url_normalizada"]: l["referencia_id"] for l in self.conn.execute(
                f"SELECT referencia_id, url_normalizada FROM referencias_web WHERE url_normalizada IN ({','.join('?' for _ in unicas)})",
                unicas)}
        novas, quando = 0, agora()
        for r, norm in zip(resultados, normas):
            if norm not in ids:
                ids[norm] = self._inserir("referencias_web", url_normalizada=norm, url_original=r.url,
                                          dominio=dominio_de(norm), primeira_vez_run=run_id, primeira_vez_em=quando)
                novas += 1
        self.conn.executemany(
            "INSERT INTO ocorrencias_web (chamada_id, run_id, conjunto, consulta_id, referencia_id, posicao, titulo, snippet, "
            "data_pub) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [(chamada_id, run_id, conjunto, consulta_id, ids[norm], r.posicao, r.titulo, r.snippet, r.data)
             for r, norm in zip(resultados, normas)])
        return novas

    def candidatos_download(self, run_origens):
        """Candidatos a download de UMA ou MAIS execucoes de busca (`run_origens`: texto ou lista), sem repeticao por
        (url_id, uf). Do resultado mais recente (maior `requisitado_em` da chamada, empate pelo maior `resultado_id`) vem o titulo, o snippet e a cidade; a posicao e
        a menor de todas e `n_ocorrencias` soma as ocorrencias de todas as execucoes. Ordem deterministica: (uf, url_id)."""
        runs = separar_runs(run_origens)
        if not runs:
            return []
        linhas = self.conn.execute(f"""
            SELECT r.resultado_id, r.url_id, u.url_original AS url, r.uf, u.dominio, u.fonte_oficial,
                   r.titulo, r.snippet, r.posicao, r.cidade
            FROM resultados_web r JOIN urls u ON u.url_id=r.url_id
            WHERE r.run_id IN ({",".join("?" for _ in runs)})
            ORDER BY (SELECT c.requisitado_em FROM chamadas c WHERE c.chamada_id = r.chamada_id), r.resultado_id""", runs).fetchall()
        por_par = {}
        for l in linhas:
            chave = (l["url_id"], l["uf"])
            d = por_par.setdefault(chave, {"n": 0, "pos": None, "cidade": None})
            d["n"] += 1
            d["linha"] = l                                  # a ultima (mais recente) sobrescreve
            if l["posicao"] is not None and (d["pos"] is None or l["posicao"] < d["pos"]):
                d["pos"] = l["posicao"]
            if l["cidade"]:
                d["cidade"] = l["cidade"]
        return [CandidatoDownload(l["url_id"], l["url"], l["uf"], l["dominio"], l["titulo"] or "", l["snippet"] or "",
                                  d["pos"], d["n"], bool(l["fonte_oficial"]), d["cidade"] or "")
                for _, d in sorted(por_par.items()) for l in (d["linha"],)]

    def urls_com_pagina_ok(self, excluir_run=None):
        """url_id com ao menos uma pagina de texto extraido (`extracao_ok = 1`) em QUALQUER execucao, dentro ou fora do
        relatorio. `excluir_run` ignora as paginas dessa execucao (uma retomada nao muda o que a execucao ja selecionou)."""
        return {l[0] for l in self.conn.execute(
            "SELECT DISTINCT url_id FROM paginas WHERE extracao_ok=1 AND run_id <> ?", (excluir_run or "",))}

    def ultimas_tentativas_download(self, excluir_run=None):
        """{url_id: (resultado, motivo)} da tentativa de download MAIS RECENTE de cada url, em qualquer execucao
        (`v_resultado_download`: `resultado` ok, falha_download ou falha_extracao; `motivo` como na view). Urls nunca
        tentadas nao aparecem. `excluir_run` ignora as tentativas dessa execucao."""
        saida = {}
        for l in self.conn.execute("""
                SELECT v.url_id, v.resultado, v.motivo FROM v_resultado_download v JOIN chamadas c ON c.chamada_id = v.chamada_id
                WHERE v.chamada_id IS NOT NULL AND v.run_id <> ? ORDER BY c.requisitado_em, v.chamada_id""", (excluir_run or "",)):
            saida[l["url_id"]] = (l["resultado"], l["motivo"])
        return saida

    def classificados_validos(self, prompt_versao, classificador, excluir_run=None):
        """{(url_id, uf)} com classificacao valida (`json_valido = 1`) feita com este prompt e este classificador em
        alguma execucao DENTRO do relatorio (`no_relatorio = 1`). `excluir_run` ignora as classificacoes dessa execucao."""
        return {(l[0], l[1]) for l in self.conn.execute(
            """SELECT DISTINCT k.url_id, k.uf FROM classificacoes k JOIN execucoes e ON e.run_id=k.run_id
               WHERE k.json_valido=1 AND k.prompt_versao=? AND k.classificador=? AND e.no_relatorio=1 AND k.run_id <> ?""",
            (prompt_versao, classificador, excluir_run or ""))}

    def salvar_selecao(self, run_id, linhas):
        # cada linha: (url_id, uf, selecionada, motivo) ou (url_id, uf, selecionada, motivo, auditoria)
        self.conn.executemany(
            "INSERT INTO selecao_download (run_id, url_id, uf, selecionada, motivo, auditoria) "
            "VALUES (?,?,?,?,?,?) "
            "ON CONFLICT(run_id, url_id, uf) DO UPDATE SET "
            "selecionada=excluded.selecionada, motivo=excluded.motivo, auditoria=excluded.auditoria",
            [(run_id, *l, *(0,) * (5 - len(l))) for l in linhas],
        )

    def urls_selecionadas(self, run_id):
        return [(l["url_id"], l["url"]) for l in self.conn.execute(
            """SELECT DISTINCT s.url_id, u.url_original AS url FROM selecao_download s
               JOIN urls u ON u.url_id=s.url_id WHERE s.run_id=? AND (s.selecionada=1 OR s.auditoria=1) ORDER BY s.url_id""",
            (run_id,)).fetchall()]

    def salvar_pagina(self, run_id, url_id, chamada_id, arquivo, texto, texto_path):
        return self._inserir(
            "paginas", run_id=run_id, url_id=url_id, chamada_id=chamada_id, url_final=arquivo.url_final,
            dominio_final=dominio_de(arquivo.url_final), fonte_oficial_final=int(eh_oficial(dominio_de(arquivo.url_final))),
            http_status=arquivo.http_status, content_type=arquivo.content_type, n_bytes=len(arquivo.conteudo),
            truncado=int(arquivo.truncado), texto_path=texto_path, n_chars=len(texto.texto) if texto else 0,
            extrator=texto.extrator if texto else None, extracao_ok=int(bool(texto and texto.ok)),
            motivo_falha=texto.motivo_falha if texto else None)

    def itens_para_classificar(self, run_origens):
        """Itens (url_id, uf) selecionados para download em UMA ou MAIS execucoes de download (`run_origens`: texto ou
        lista), sem repeticao. A pagina de cada item e a MAIS RECENTE com texto extraido entre essas execucoes (se nenhuma
        tiver texto, a mais recente, sem texto). Titulo, snippet e cidade vem do resultado de busca mais recente.
        Ordem deterministica: (uf, url_id)."""
        runs = separar_runs(run_origens)
        if not runs:
            return []
        marcas = ",".join("?" for _ in runs)
        linhas = self.conn.execute(f"""
            SELECT s.url_id, s.uf, u.url_original AS url,
                   (SELECT titulo  FROM resultados_web r WHERE r.url_id=s.url_id AND r.uf=s.uf
                    ORDER BY (SELECT c.requisitado_em FROM chamadas c WHERE c.chamada_id = r.chamada_id) DESC, r.resultado_id DESC LIMIT 1) AS titulo,
                   (SELECT snippet FROM resultados_web r WHERE r.url_id=s.url_id AND r.uf=s.uf
                    ORDER BY (SELECT c.requisitado_em FROM chamadas c WHERE c.chamada_id = r.chamada_id) DESC, r.resultado_id DESC LIMIT 1) AS snippet,
                   p.pagina_id, CASE WHEN p.extracao_ok=1 THEN p.texto_path END AS texto_path,
                   (SELECT cidade FROM resultados_web r WHERE r.url_id=s.url_id AND r.uf=s.uf
                    AND r.cidade IS NOT NULL ORDER BY (SELECT c.requisitado_em FROM chamadas c WHERE c.chamada_id = r.chamada_id) DESC, r.resultado_id DESC LIMIT 1) AS cidade
            FROM (SELECT DISTINCT url_id, uf FROM selecao_download
                  WHERE run_id IN ({marcas}) AND (selecionada=1 OR auditoria=1)) s
            JOIN urls u ON u.url_id=s.url_id
            LEFT JOIN paginas p ON p.pagina_id=COALESCE(
                (SELECT q.pagina_id FROM paginas q JOIN chamadas c ON c.chamada_id = q.chamada_id
                 WHERE q.url_id=s.url_id AND q.run_id IN ({marcas}) AND q.extracao_ok=1
                 ORDER BY c.requisitado_em DESC, q.pagina_id DESC LIMIT 1),
                (SELECT q.pagina_id FROM paginas q JOIN chamadas c ON c.chamada_id = q.chamada_id
                 WHERE q.url_id=s.url_id AND q.run_id IN ({marcas}) ORDER BY c.requisitado_em DESC, q.pagina_id DESC LIMIT 1))
            ORDER BY s.uf, s.url_id""", runs * 3).fetchall()
        return [ItemClassificacao(l["url_id"], l["uf"], l["url"], l["titulo"], l["snippet"],
                                  l["pagina_id"], l["texto_path"], l["cidade"] or "") for l in linhas]

    def salvar_classificacao(self, chamada_id, run_id, item, entrada, classificador, prompt_versao,
                             resultado, achados, n_invalidos):
        cid = self._inserir(
            "classificacoes", chamada_id=chamada_id, run_id=run_id, url_id=item.url_id, pagina_id=item.pagina_id,
            uf=item.uf, origem_texto=entrada.origem, texto_truncado=int(entrada.truncado),
            n_chars_enviados=len(entrada.texto), classificador=classificador, cidade=item.cidade or None, prompt_versao=prompt_versao,
            relevante=int(resultado.relevante), json_valido=int(resultado.json_valido),
            n_achados=len(achados), n_achados_invalidos=n_invalidos, resposta_texto=resultado.texto_resposta)
        for a in achados:
            self._inserir("achados", classificacao_id=cid, uf=item.uf, tecnologia=a.tecnologia,
                          status_reportado=a.status, fornecedor=a.fornecedor or None,
                          menciona_lgpd=int(a.menciona_lgpd), evidencia=a.evidencia,
                          evidencia_confere=None if a.evidencia_confere is None else int(a.evidencia_confere),
                          confianca=a.confianca, confianca_original=a.confianca_original,
                          evidencia_cita_tecnologia=None if a.evidencia_cita_tecnologia is None else int(a.evidencia_cita_tecnologia),
                          evidencia_cita_lgpd=None if a.evidencia_cita_lgpd is None else int(a.evidencia_cita_lgpd),
                          nome_solucao=a.nome_solucao or None)
        return cid

    def salvar_achados_descartados(self, classificacao_id, descartados):
        """descartados: [(Achado, motivo)] devolvidos pelo modelo fora do vocabulario controlado."""
        uf = self.conn.execute("SELECT uf FROM classificacoes WHERE classificacao_id=?", (classificacao_id,)).fetchone()[0]
        for a, motivo in descartados:
            self._inserir("achados_descartados", classificacao_id=classificacao_id, uf=uf, tecnologia=a.tecnologia,
                          status=a.status, fornecedor=a.fornecedor or None, menciona_lgpd=int(a.menciona_lgpd),
                          evidencia=a.evidencia, confianca=a.confianca, motivo=motivo)

    # ---------- triagem de escopo por LLM ----------
    def itens_para_triagem_escopo(self, fonte):
        """Itens a triar, como dicionarios simples, em ordem estavel (so execucoes dentro do relatorio).

        `artigo`: um por artigo de `r_artigos`, com os ids dos termos que o acharam (Scholar primeiro, na ordem em que
        apareceram; depois as buscas manuais) e as bases manuais de origem. `web`: um por (url_id, uf) de
        `r_resultados_web`, com titulo e snippet da ocorrencia de snippet mais longo (empate: a mais recente), as
        tecnologias e os modelos de consulta que a acharam, o provedor da ocorrencia mais recente e a decisao de download
        (`selecionado`: True se alguma execucao a selecionou; `motivo_descarte`: o ultimo motivo, se nunca foi selecionada).
        Os TEXTOS dos termos nao estao no banco: quem chama os resolve (`dominio.triagem_escopo.montar_termos`)."""
        if fonte == "artigo":
            return self._itens_artigo()
        if fonte == "web":
            return self._itens_web()
        if fonte == "referencia":
            return self._itens_referencia()
        raise ValueError(f"fonte deve ser 'artigo', 'web' ou 'referencia', nao {fonte!r}")

    def _itens_artigo(self):
        termos, origens = {}, {}
        for l in self.conn.execute("SELECT o.artigo_id, o.termo_id FROM r_ocorrencias o "
                                   "ORDER BY (SELECT c.requisitado_em FROM chamadas c WHERE c.chamada_id = o.chamada_id), o.ocorrencia_id"):
            termos.setdefault(l["artigo_id"], []).append(l["termo_id"])
        com_scholar = set(termos)
        for l in self.conn.execute("SELECT artigo_id, termo_id, base FROM ocorrencias_manuais ORDER BY id"):
            termos.setdefault(l["artigo_id"], []).append(l["termo_id"])
            origens.setdefault(l["artigo_id"], []).append(l["base"])
        saida = []
        for a in self.conn.execute("SELECT * FROM r_artigos ORDER BY artigo_id").fetchall():
            link = a["link"]
            try:
                host = urlsplit(link).hostname or "" if link else ""
            except ValueError:
                host = ""
            i = a["artigo_id"]
            saida.append({"item_id": i, "fonte": "artigo", "uf": "",
                          "provedor": "serpapi_scholar" if i in com_scholar else "manual",
                          "titulo": a["titulo"], "resumo": a["snippet"] or "",
                          "autores_publicacao": a["autores_publicacao"] or "", "ano": a["ano"], "link": link, "host": host,
                          "termos_ids": list(dict.fromkeys(termos.get(i, []))),
                          "origens_manuais": list(dict.fromkeys(origens.get(i, [])))})
        return saida

    def _itens_referencia(self):
        """Uma por referencia da busca de literatura na web achada por execucoes do relatorio: titulo, trecho e data da
        ocorrencia mais recente (a mesma regra da tela Referencias, D101) e as consultas que a acharam, na ordem em que
        apareceram. Referencia sem ocorrencia no relatorio fica de fora (nao ha texto para o modelo julgar)."""
        por_ref = {}
        for o in self.conn.execute(
                "SELECT o.referencia_id, o.consulta_id, o.titulo, o.snippet, o.data_pub FROM ocorrencias_web o "
                "JOIN r_chamadas c ON c.chamada_id = o.chamada_id ORDER BY c.requisitado_em, o.ocorrencia_id"):
            d = por_ref.setdefault(o["referencia_id"], {"termos_ids": []})
            d["termos_ids"].append(o["consulta_id"])
            d.update(titulo=o["titulo"], resumo=o["snippet"] or "", data_pub=o["data_pub"])      # a mais recente vence
        saida = []
        for r in self.conn.execute("SELECT referencia_id, url_original, dominio FROM referencias_web ORDER BY referencia_id"):
            d = por_ref.get(r["referencia_id"])
            if d is None:
                continue
            saida.append({"item_id": r["referencia_id"], "fonte": "referencia", "uf": "", "provedor": None,
                          "titulo": d["titulo"], "resumo": d["resumo"], "autores_publicacao": "",
                          "ano": ano_da_data(d["data_pub"]), "link": r["url_original"], "host": r["dominio"],
                          "termos_ids": list(dict.fromkeys(d["termos_ids"]))})
        return saida

    def _itens_web(self):
        decisao = {}
        for l in self.conn.execute("SELECT url_id, uf, selecionada, motivo FROM r_selecao_download ORDER BY run_id"):
            d = decisao.setdefault((l["url_id"], l["uf"]), {"selecionado": False, "motivo": None})
            if l["selecionada"]:
                d["selecionado"], d["motivo"] = True, None
            elif not d["selecionado"]:
                d["motivo"] = l["motivo"]
        grupos = {}
        for l in self.conn.execute(
                """SELECT r.resultado_id, r.url_id, r.uf, r.tecnologia, r.consulta_id, r.titulo, r.snippet, r.cidade,
                          u.url_original, u.dominio, c.provedor, c.requisitado_em
                   FROM r_resultados_web r JOIN urls u ON u.url_id = r.url_id
                   LEFT JOIN chamadas c ON c.chamada_id = r.chamada_id ORDER BY c.requisitado_em, r.resultado_id"""):
            g = grupos.setdefault((l["url_id"], l["uf"]), {"linhas": []})
            g["linhas"].append(l)
        saida = []
        for (url_id, uf), g in sorted(grupos.items()):
            linhas = g["linhas"]
            melhor = max(linhas, key=lambda l: (len(l["snippet"] or ""), l["requisitado_em"] or "", l["resultado_id"]))
            d = decisao.get((url_id, uf), {"selecionado": None, "motivo": None})
            tecnologias = list(dict.fromkeys(l["tecnologia"] for l in linhas if l["tecnologia"]))
            saida.append({"item_id": url_id, "fonte": "web", "uf": uf, "provedor": linhas[-1]["provedor"],
                          "titulo": melhor["titulo"] or "", "resumo": melhor["snippet"] or "",
                          "url": melhor["url_original"], "host": melhor["dominio"] or "",
                          "tecnologia": tecnologias[0] if tecnologias else "", "tecnologias": tecnologias,
                          "modelos_ids": list(dict.fromkeys(l["consulta_id"].split("-")[0] for l in linhas)),
                          "cidade": next((l["cidade"] for l in linhas if l["cidade"]), ""),
                          "selecionado": d["selecionado"], "motivo_descarte": d["motivo"]})
        return saida

    def salvar_triagem_escopo(self, run_id, chamada_id, prompt_versao, linhas):
        """Grava as linhas validadas de um lote. Idempotente por (run_id, fonte, item_id, uf): repetir substitui."""
        for l in linhas:
            self.conn.execute(
                """INSERT INTO triagem_escopo (run_id, chamada_id, fonte, item_id, uf, provedor, termos_consulta, status,
                       status_bruto, confianca, categoria_motivo, justificativa, termo_gerador, sinal_negativo,
                       dominio_tematico, escopo_geografico, tipo_documento, valido, problemas, prompt_versao, criado_em,
                       tipo_fonte, pais_escopo, topicos, eixo, recorte)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                   ON CONFLICT(run_id, fonte, item_id, uf) DO UPDATE SET
                       chamada_id=excluded.chamada_id, provedor=excluded.provedor, termos_consulta=excluded.termos_consulta,
                       status=excluded.status, status_bruto=excluded.status_bruto, confianca=excluded.confianca,
                       categoria_motivo=excluded.categoria_motivo, justificativa=excluded.justificativa,
                       termo_gerador=excluded.termo_gerador, sinal_negativo=excluded.sinal_negativo,
                       dominio_tematico=excluded.dominio_tematico, escopo_geografico=excluded.escopo_geografico,
                       tipo_documento=excluded.tipo_documento, valido=excluded.valido, problemas=excluded.problemas,
                       prompt_versao=excluded.prompt_versao, criado_em=excluded.criado_em, tipo_fonte=excluded.tipo_fonte,
                       pais_escopo=excluded.pais_escopo, topicos=excluded.topicos, eixo=excluded.eixo,
                       recorte=excluded.recorte""",
                (run_id, chamada_id, l["fonte"], l["item_id"], l["uf"] or "", l.get("provedor"),
                 json.dumps(l.get("termos_consulta") or [], ensure_ascii=False), l["status"], l.get("status_bruto"),
                 l.get("confianca"), l.get("categoria_motivo"), l.get("justificativa"), l.get("termo_gerador"),
                 l.get("sinal_negativo"), l.get("dominio_tematico"), l.get("escopo_geografico"), l.get("tipo_documento"),
                 int(bool(l["valido"])), json.dumps(l.get("problemas") or [], ensure_ascii=False), prompt_versao, agora(),
                 l.get("tipo_fonte"), l.get("pais_escopo"), l.get("topicos"), l.get("eixo"), l.get("recorte")))
        return len(linhas)

    def triagem_escopo_ja_feita(self, run_id, fonte, item_id, uf=""):
        """O item ja tem linha de triagem de escopo nesta execucao?"""
        return self.conn.execute("SELECT 1 FROM triagem_escopo WHERE run_id=? AND fonte=? AND item_id=? AND uf=?",
                                 (run_id, fonte, item_id, uf or "")).fetchone() is not None

    def triagem_escopo_feita_por_versao(self, fonte, prompt_versao):
        """{(item_id, uf)} que o modelo ja respondeu, em qualquer execucao, com esta versao do prompt. Linhas em que o
        modelo nao respondeu (id ausente, JSON invalido: `status_bruto` nulo) nao contam: o item pode ser repetido."""
        return {(l["item_id"], l["uf"]) for l in self.conn.execute(
            "SELECT item_id, uf FROM triagem_escopo WHERE fonte=? AND prompt_versao=? AND status_bruto IS NOT NULL",
            (fonte, prompt_versao))}

    def triagem_escopo_respondida(self, fonte):
        """{(item_id, uf)} que o modelo ja respondeu (`status_bruto` nao nulo), em qualquer execucao e com qualquer versao
        do prompt."""
        return {(l["item_id"], l["uf"]) for l in self.conn.execute(
            "SELECT item_id, uf FROM triagem_escopo WHERE fonte=? AND status_bruto IS NOT NULL", (fonte,))}

    def custo_execucao(self, run_id):
        """Custo (US$) ja gravado em `chamadas` para a execucao."""
        return self.conn.execute("SELECT COALESCE(SUM(custo_usd), 0) FROM chamadas WHERE run_id=?", (run_id,)).fetchone()[0]

    # ---------- export and imports ----------
    def tabelas_para_exportacao(self):
        return {k: pd.read_sql_query(v, self.conn) for k, v in CONSULTAS_EXPORTACAO.items()}

    def importar_buscas_manuais(self, df):
        """C7: reimportar o mesmo arquivo nao duplica nada. Uma busca e identificada por (base, termo_id, data_busca);
        a linha nova substitui a anterior de mesma chave, tudo na mesma transacao."""
        linhas = df[df["n_resultados"].notna()]
        chaves = [(r["base"], r["termo_id"], _v(r["data_busca"])) for _, r in linhas.iterrows()]
        repetidas = sorted({k for k in chaves if chaves.count(k) > 1}, key=str)
        if repetidas:
            raise SystemExit("Mais de uma linha com a mesma chave (base, termo_id, data_busca) no arquivo: "
                             + "; ".join(f"{b}/{t}/{d or 'sem data'}" for b, t, d in repetidas))
        try:
            for (_, r), (base, termo_id, data) in zip(linhas.iterrows(), chaves):
                self.conn.execute("DELETE FROM buscas_manuais WHERE base=? AND termo_id=? AND data_busca IS ?",
                                  (base, termo_id, data))
                self._inserir("buscas_manuais", base=base, termo_id=termo_id, string_base=_v(r["string_base"]),
                              filtros=_v(r["filtros"]), n_resultados=int(r["n_resultados"]),
                              n_apos_filtro=None if pd.isna(r["n_apos_filtro"]) else int(r["n_apos_filtro"]),
                              n_selecionados=None if pd.isna(r["n_selecionados"]) else int(r["n_selecionados"]),
                              data_busca=data, observacao=_v(r["observacao"]))
            self.conn.commit()
        except Exception:
            self.conn.rollback()
            raise
        return len(linhas)

    def _registrar_revisao_triagem(self, artigo_id, revisor, decisao, motivo, tc, motivo_tc, independente):
        """Historico: so grava se algo mudou em relacao a ultima revisao do mesmo revisor, do mesmo tipo
        (independente ou nao), para o artigo."""
        ultima = self.conn.execute(
            """SELECT decisao, motivo, decisao_texto_completo, motivo_texto_completo FROM triagem_revisoes
               WHERE artigo_id=? AND revisor=? AND independente=? ORDER BY revisao_id DESC LIMIT 1""",
            (artigo_id, revisor, independente)).fetchone()
        if ultima is not None and tuple(ultima) == (decisao, motivo, tc, motivo_tc):
            return
        self._inserir("triagem_revisoes", artigo_id=artigo_id, revisor=revisor, decisao=decisao, motivo=motivo,
                      decisao_texto_completo=tc, motivo_texto_completo=motivo_tc, importado_em=agora(),
                      independente=independente)

    @staticmethod
    def _carimbo(valor):
        """Carimbo de tempo de uma celula da planilha como texto ('' se vazia)."""
        v = _v(valor)
        return "" if v is None else str(v).strip()

    def _ids_validos(self, pares, coluna, tabela, chave, rotulo):
        """Confere, antes de gravar qualquer coisa, que todo identificador da planilha e um inteiro que existe.
        `pares` = [(linha da planilha, valor)], com o cabecalho na linha 1. Devolve os inteiros na mesma ordem."""
        ids = []
        for linha, bruto in pares:
            try:
                ids.append(int(float(str(bruto).strip())))
            except (TypeError, ValueError):
                raise SystemExit(f"{coluna} invalido: {bruto!r} (linha {linha})")
        existentes = {r[0] for r in self.conn.execute(
            f"SELECT {chave} FROM {tabela} WHERE {chave} IN ({','.join('?' for _ in ids) or 'NULL'})", ids)}
        for (linha, _), i in zip(pares, ids):
            if i not in existentes:
                raise SystemExit(f"{rotulo} inexistente: {i} (linha {linha})")
        return ids

    def importar_triagem(self, df, so_historico=False):
        """Importa a aba Triagem. Toda decisao entra no historico (`triagem_revisoes`), por revisor.

        Com so_historico=True a decisao NAO altera `triagem` (revisao independente, antes do consenso).
        Tudo e validado antes da primeira gravacao: um erro de digitacao nao deixa o lote pela metade.
        """
        validos = {"pendente", "incluir", "excluir"}
        tem_tc = "decisao_texto_completo" in df.columns
        ids = self._ids_validos([(pos + 2, v) for pos, v in enumerate(df["artigo_id"])], "artigo_id", "artigos", "artigo_id", "Artigo")
        self.conflitos_importacao = []
        confere_versao = "revisado_em" in df.columns and not so_historico
        atuais = {}
        if confere_versao:
            atuais = {r[0]: (r[1] or "") for r in self.conn.execute("SELECT artigo_id, revisado_em FROM triagem")}
        linhas = []
        for pos, (_, r) in enumerate(df.iterrows()):
            dec = str(_v(r["decisao"]) or "pendente").strip().lower()
            if dec not in validos:
                raise SystemExit(f"Invalid decision for article {ids[pos]}: {dec} (linha {pos + 2})")
            tc = motivo_tc = None
            if tem_tc:
                tc = str(_v(r["decisao_texto_completo"]) or "").strip().lower() or None
                if tc is not None and tc not in validos:
                    raise SystemExit(f"Invalid full-text decision for article {ids[pos]}: {tc} (linha {pos + 2})")
                if "motivo_texto_completo" in df.columns:
                    motivo_tc = _v(r["motivo_texto_completo"])
            if confere_versao and self._carimbo(r["revisado_em"]) != atuais.get(ids[pos], ""):
                self.conflitos_importacao.append((ids[pos], pos + 2))        # o banco mudou depois da exportacao
                continue                                                      # (o erro de digitacao acima ja foi pego)
            linhas.append((ids[pos], r, dec, tc, motivo_tc))
        for artigo_id, r, dec, tc, motivo_tc in linhas:
            motivo = _v(r["motivo"])
            revisor = str(_v(r["revisor"]) or "").strip() or "(sem revisor)"
            self._registrar_revisao_triagem(artigo_id, revisor, dec, motivo, tc, motivo_tc, int(bool(so_historico)))
            if so_historico:
                continue
            self.conn.execute(
                """INSERT INTO triagem (artigo_id, decisao, motivo, confirmado_em_base, link_confirmado, revisor, revisado_em)
                   VALUES (?,?,?,?,?,?,?)
                   ON CONFLICT(artigo_id) DO UPDATE SET decisao=excluded.decisao, motivo=excluded.motivo,
                     confirmado_em_base=excluded.confirmado_em_base, link_confirmado=excluded.link_confirmado,
                     revisor=excluded.revisor, revisado_em=excluded.revisado_em""",
                (artigo_id, dec, motivo, _v(r["confirmado_em_base"]), _v(r["link_confirmado"]), _v(r["revisor"]), agora()))
            if tem_tc:
                self.conn.execute("UPDATE triagem SET decisao_texto_completo=?, motivo_texto_completo=? WHERE artigo_id=?",
                                  (tc, motivo_tc, artigo_id))
        self.conn.commit()
        return len(df) - len(self.conflitos_importacao)

    def _estado_achado(self, achado_id):
        l = self.conn.execute("""SELECT verificado, status_final, verificado_por, verificado_em, observacao FROM achados
                                 WHERE achado_id=?""", (achado_id,)).fetchone()
        if l is None:
            raise SystemExit(f"Achado inexistente: {achado_id}")
        return dict(l)

    def _iniciar_escrita(self, achado_id, versao=None):
        """Abre uma transacao que ja trava o banco para escrita (nenhuma outra escrita entra entre a conferencia e a
        gravacao) e confere a versao da pagina: `versao` e o `verificado_em` que o revisor viu (`NAO_VERIFICADO` se nao havia; o
        formulario nao pode mandar texto vazio, que o FastAPI trata como ausente)."""
        if not self.conn.in_transaction:
            self.conn.execute("BEGIN IMMEDIATE")
        estado = self._estado_achado(achado_id)
        if versao is not None and (estado["verificado_em"] or NAO_VERIFICADO) != versao:
            quem = f" (verificado por {estado['verificado_por']})" if estado["verificado"] else ""
            raise SystemExit(f"O achado {achado_id} mudou depois que a página foi aberta{quem}: recarregue a página e decida de novo")
        return estado

    def _gravar_verificacao(self, achado_id, final, por, obs, com_desfazer=False, so_historico=False):
        """`so_historico` (revisao independente): a decisao entra so em `achados_revisoes` (independente = 1) e o achado
        nao muda; a deduplicacao vale por (achado, revisor, tipo), como na triagem."""
        revisor = str(por or "").strip() or "(sem revisor)"
        quando = agora()
        if so_historico:
            ultima = self.conn.execute(
                """SELECT status_final, observacao FROM achados_revisoes WHERE achado_id=? AND verificado_por=? AND independente=1
                   ORDER BY revisao_id DESC LIMIT 1""", (achado_id, revisor)).fetchone()
            if ultima is None or tuple(ultima) != (final, obs):
                self._inserir("achados_revisoes", achado_id=achado_id, verificado_por=revisor, status_final=final,
                              observacao=obs, importado_em=quando, independente=1)
            return
        anterior = json.dumps(self._estado_achado(achado_id), ensure_ascii=False) if com_desfazer else None
        self.conn.execute(
            """UPDATE achados SET verificado=1, status_final=?, verificado_por=?, verificado_em=?,
               observacao=? WHERE achado_id=?""", (final, por, quando, obs, achado_id))
        if com_desfazer:
            # decisao do painel: sempre uma linha, para poder desfazer; guarda tambem o estado que ela produziu
            posterior = json.dumps({"verificado": 1, "status_final": final, "verificado_por": por,
                                    "verificado_em": quando, "observacao": obs}, ensure_ascii=False)
            self._inserir("achados_revisoes", achado_id=achado_id, verificado_por=revisor, status_final=final,
                          observacao=obs, importado_em=quando, anterior_json=anterior, posterior_json=posterior)
            return
        # importacao: so grava se mudou em relacao a ultima verificacao da mesma pessoa
        ultima = self.conn.execute(
            """SELECT status_final, observacao FROM achados_revisoes WHERE achado_id=? AND verificado_por=? AND independente=0
               ORDER BY revisao_id DESC LIMIT 1""", (achado_id, revisor)).fetchone()
        if ultima is None or tuple(ultima) != (final, obs):
            self._inserir("achados_revisoes", achado_id=achado_id, verificado_por=revisor, status_final=final,
                          observacao=obs, importado_em=quando)

    def verificar_achado(self, achado_id, status_final, revisor, observacao=None, status_permitidos=None, versao=None):
        """Decisao humana de um achado (painel). Valida o status com a mesma regra da importacao, exige o revisor e,
        com `versao`, recusa a decisao se o achado mudou desde que a pagina foi aberta."""
        revisor = str(revisor or "").strip()
        if not revisor:
            raise SystemExit("Informe o nome do revisor")
        final = normalizar_status_final(status_final, status_permitidos) if status_permitidos is not None \
            else (str(status_final).strip().lower() or None)
        if final is None:
            raise SystemExit(f"Invalid status_final for finding {achado_id}: {str(status_final).strip()!r}")
        try:
            self._iniciar_escrita(achado_id, versao)
            self._gravar_verificacao(achado_id, final, revisor, (observacao or "").strip() or None, com_desfazer=True)
            self.conn.commit()
        except BaseException:
            self.conn.rollback()
            raise

    def registrar_triagem(self, artigo_id, decisao, revisor, motivo=None, confirmado_em_base=None, link_confirmado=None,
                          etapa="titulo_resumo", versao=None):
        """Decisao humana sobre um artigo (painel), uma por vez. `etapa`: 'titulo_resumo' ou 'texto_completo' (so para
        artigo incluido). Entra no historico (`triagem_revisoes`) e, com `versao`, recusa a decisao se a triagem do artigo
        mudou desde que a pagina foi aberta (`NAO_TRIADO` se nao havia decisao)."""
        validos = {"pendente", "incluir", "excluir"}
        decisao = str(decisao or "").strip().lower()
        revisor = str(revisor or "").strip()
        if decisao not in validos:
            raise SystemExit(f"Invalid decision for article {artigo_id}: {decisao}")
        if not revisor:
            raise SystemExit("Informe o nome do revisor")
        if etapa not in ("titulo_resumo", "texto_completo"):
            raise SystemExit(f"Etapa invalida: {etapa}")
        motivo = (motivo or "").strip() or None
        try:
            if not self.conn.in_transaction:
                self.conn.execute("BEGIN IMMEDIATE")
            if not self.conn.execute("SELECT 1 FROM artigos WHERE artigo_id=?", (artigo_id,)).fetchone():
                raise SystemExit(f"Artigo inexistente: {artigo_id}")
            atual = self.conn.execute("SELECT * FROM triagem WHERE artigo_id=?", (artigo_id,)).fetchone()
            if versao is not None and ((atual["revisado_em"] if atual else None) or NAO_TRIADO) != versao:
                quem = f" (por {atual['revisor']})" if atual and atual["revisor"] else ""
                raise SystemExit(f"A triagem do artigo {artigo_id} mudou depois que a página foi aberta{quem}: "
                                 "recarregue a página e decida de novo")
            quando = agora()
            if etapa == "titulo_resumo":
                tc = atual["decisao_texto_completo"] if atual else None
                motivo_tc = atual["motivo_texto_completo"] if atual else None
                self.conn.execute(
                    """INSERT INTO triagem (artigo_id, decisao, motivo, confirmado_em_base, link_confirmado, revisor, revisado_em)
                       VALUES (?,?,?,?,?,?,?)
                       ON CONFLICT(artigo_id) DO UPDATE SET decisao=excluded.decisao, motivo=excluded.motivo,
                         confirmado_em_base=excluded.confirmado_em_base, link_confirmado=excluded.link_confirmado,
                         revisor=excluded.revisor, revisado_em=excluded.revisado_em""",
                    (artigo_id, decisao, motivo, (confirmado_em_base or "").strip() or None,
                     (link_confirmado or "").strip() or None, revisor, quando))
            else:
                if not atual or atual["decisao"] != "incluir":
                    raise SystemExit(f"O artigo {artigo_id} precisa estar incluído por título e resumo antes da etapa de texto completo")
                tc, motivo_tc = decisao, motivo
                self.conn.execute("""UPDATE triagem SET decisao_texto_completo=?, motivo_texto_completo=?, revisor=?, revisado_em=?
                                     WHERE artigo_id=?""", (tc, motivo_tc, revisor, quando, artigo_id))
                decisao, motivo = atual["decisao"], atual["motivo"]
            self._registrar_revisao_triagem(artigo_id, revisor, decisao, motivo, tc, motivo_tc, 0)
            self.conn.commit()
        except BaseException:
            self.conn.rollback()
            raise

    COLUNAS_VALIDACAO = ("ordem", "fonte", "item_id", "triagem_id", "estrato", "estrato_tamanho", "modelo_relevancia",
                         "modelo_grupo", "modelo_eixo", "modelo_pais")

    def sortear_validacao_vies(self, linhas):
        """Grava a amostra da validacao (RB34) de uma vez; recusa se ja houver amostra (ela nunca e trocada)."""
        try:
            if not self.conn.in_transaction:
                self.conn.execute("BEGIN IMMEDIATE")
            if self.conn.execute("SELECT 1 FROM validacao_vies LIMIT 1").fetchone():
                raise SystemExit("A amostra da validação já foi sorteada.")
            if not linhas:
                raise SystemExit("Nenhum item com triagem válida do modelo para sortear.")
            quando = agora()
            self.conn.executemany(
                f"INSERT INTO validacao_vies ({', '.join(self.COLUNAS_VALIDACAO)}, sorteado_em) "
                f"VALUES ({', '.join('?' for _ in self.COLUNAS_VALIDACAO)}, ?)",
                [tuple(l[c] for c in self.COLUNAS_VALIDACAO) + (quando,) for l in linhas])
            self.conn.commit()
        except BaseException:
            self.conn.rollback()
            raise

    def responder_validacao_vies(self, ordem, resposta, revisor):
        """A resposta da pessoa a um item da amostra (os quatro campos ja conferidos). Uma pessoa so responde a amostra
        (a primeira que respondeu); com tudo respondido, nada muda mais (a concordancia ja esta na tela). A mesma resposta
        nao muda nada (nem o horario)."""
        revisor = str(revisor or "").strip()
        if not revisor:
            raise SystemExit("Informe o nome do revisor")
        try:
            if not self.conn.in_transaction:
                self.conn.execute("BEGIN IMMEDIATE")
            atual = self.conn.execute("SELECT relevancia, grupo, eixo, pais, revisor FROM validacao_vies WHERE ordem=?",
                                      (ordem,)).fetchone()
            if atual is None:
                raise SystemExit(f"Item da validação inexistente: {ordem}")
            if not self.conn.execute("SELECT 1 FROM validacao_vies WHERE relevancia IS NULL LIMIT 1").fetchone():
                raise SystemExit("A validação já foi concluída: as respostas não mudam mais.")
            dono = self.conn.execute("SELECT revisor FROM validacao_vies WHERE revisor IS NOT NULL ORDER BY respondido_em, ordem "
                                     "LIMIT 1").fetchone()
            if dono is not None and dono[0] != revisor:
                raise SystemExit("Esta amostra já está sendo respondida por outra pessoa: só ela responde.")
            novo = (resposta["relevancia"], resposta["grupo"], resposta["eixo"], resposta["pais"], revisor)
            if tuple(atual) != novo:
                self.conn.execute("UPDATE validacao_vies SET relevancia=?, grupo=?, eixo=?, pais=?, revisor=?, respondido_em=? "
                                  "WHERE ordem=?", novo + (agora(), ordem))
            self.conn.commit()
        except BaseException:
            self.conn.rollback()
            raise

    def _decisao_atual(self, alvo_tipo, alvo_id):
        """(decidido, valor, autor, ficha, versao) da decisao de hoje de um achado ou de um artigo (titulo e resumo)."""
        if alvo_tipo == "achado":
            l = self.conn.execute(f"SELECT {', '.join(CAMPOS_ACHADO)} FROM achados WHERE achado_id=?", (alvo_id,)).fetchone()
            if l is None:
                raise SystemExit(f"Achado inexistente: {alvo_id!r}")
            return (bool(l["verificado"]), l["status_final"], l["verificado_por"], ficha_da_decisao(tuple(l)),
                    l["verificado_em"] or NAO_VERIFICADO)
        if not self.conn.execute("SELECT 1 FROM artigos WHERE artigo_id=?", (alvo_id,)).fetchone():
            raise SystemExit(f"Artigo inexistente: {alvo_id!r}")
        t = self.conn.execute(f"SELECT {', '.join(CAMPOS_ARTIGO)} FROM triagem WHERE artigo_id=?", (alvo_id,)).fetchone()
        if t is not None and t["decisao_texto_completo"] is not None:
            raise SystemExit("Este artigo já tem decisão de texto completo: as sugestões valem só para a triagem por título e resumo.")
        valores = tuple(t) if t is not None else (None,) * len(CAMPOS_ARTIGO)
        decidido = t is not None and t["decisao"] in ("incluir", "excluir")
        return (decidido, (t["decisao"] if t else None), (t["revisor"] if t else None), ficha_da_decisao(valores),
                (t["revisado_em"] if t else None) or NAO_TRIADO)

    def criar_sugestao(self, alvo_tipo, alvo_id, valor, motivo, autor, estado):
        """Grava uma sugestao aberta sobre a decisao atual de um achado ou artigo (D78). `estado` e a ficha que a pagina mostrou."""
        try:
            if alvo_tipo not in ("achado", "artigo"):
                raise SystemExit(f"Tipo de item inválido: {alvo_tipo!r}.")
            autor = str(autor or "").strip()
            if not autor:
                raise SystemExit("Informe o nome do revisor")
            if not (type(alvo_id) is int and 1 <= alvo_id <= 9223372036854775807):
                raise SystemExit(f"{'Achado' if alvo_tipo == 'achado' else 'Artigo'} inexistente: {alvo_id!r}")
            if not self.conn.in_transaction:
                self.conn.execute("BEGIN IMMEDIATE")
            decidido, atual_valor, atual_autor, ficha, _ = self._decisao_atual(alvo_tipo, alvo_id)
            if estado != ficha:
                raise SystemExit("A decisão deste item mudou depois que a página foi aberta: recarregue a página antes de sugerir")
            if not decidido:
                raise SystemExit("Só se sugere sobre um item já decidido.")
            chave = chave_autor(autor)
            if chave == chave_autor(atual_autor):
                raise SystemExit("Quem tomou a decisão não sugere: decida de novo.")
            if valor == atual_valor:
                raise SystemExit("O valor sugerido é igual à decisão atual.")
            if self.conn.execute("""SELECT 1 FROM sugestoes WHERE alvo_tipo=? AND alvo_id=? AND autor_chave=? AND valor=?
                                    AND estado_alvo=? AND situacao='aberta'""", (alvo_tipo, alvo_id, chave, valor, ficha)).fetchone():
                raise SystemExit("Você já sugeriu este valor para este item.")
            cur = self.conn.execute("""INSERT INTO sugestoes (alvo_tipo, alvo_id, valor, motivo, autor, autor_chave, estado_alvo, valor_alvo,
                                       criado_em, situacao) VALUES (?,?,?,?,?,?,?,?,?,'aberta')""",
                                    (alvo_tipo, alvo_id, valor, motivo, autor, chave, ficha, atual_valor, agora()))
            self.conn.commit()
            return cur.lastrowid
        except BaseException:
            self.conn.rollback()
            raise

    def _abrir_sugestao(self, sugestao_id, resolvedor):
        resolvedor = str(resolvedor or "").strip()
        if not resolvedor:
            raise SystemExit("Informe o nome do revisor")
        if not (type(sugestao_id) is int and 1 <= sugestao_id <= 9223372036854775807):
            raise SystemExit(f"Sugestão inexistente: {sugestao_id!r}")
        if not self.conn.in_transaction:
            self.conn.execute("BEGIN IMMEDIATE")
        s = self.conn.execute("SELECT * FROM sugestoes WHERE sugestao_id=?", (sugestao_id,)).fetchone()
        if s is None:
            raise SystemExit(f"Sugestão inexistente: {sugestao_id!r}")
        if s["situacao"] != "aberta":
            raise SystemExit("Esta sugestão já foi resolvida.")
        return dict(s), resolvedor

    def aceitar_sugestao(self, sugestao_id, resolvedor, status_permitidos):
        """Aceita: a sugestao vira uma decisao nova de quem aceita, pela gravacao de sempre, na mesma transacao; as outras
        sugestoes abertas do item sao descartadas."""
        try:
            s, resolvedor = self._abrir_sugestao(sugestao_id, resolvedor)
            if chave_autor(resolvedor) == s["autor_chave"]:
                raise SystemExit("Quem sugeriu não aceita a própria sugestão.")
            _, _, _, ficha, versao = self._decisao_atual(s["alvo_tipo"], s["alvo_id"])
            if ficha != s["estado_alvo"]:
                raise SystemExit("Esta sugestão foi feita sobre uma decisão que já mudou: descarte-a ou sugira de novo.")
            quando = agora()
            self.conn.execute("UPDATE sugestoes SET situacao='aceita', resolvido_por=?, resolvido_em=? WHERE sugestao_id=?",
                              (resolvedor, quando, sugestao_id))
            self.conn.execute("""UPDATE sugestoes SET situacao='descartada', resolvido_por=?, resolvido_em=?
                                 WHERE alvo_tipo=? AND alvo_id=? AND situacao='aberta' AND sugestao_id<>?""",
                              (resolvedor, quando, s["alvo_tipo"], s["alvo_id"], sugestao_id))
            if s["alvo_tipo"] == "achado":
                obs = s["motivo"] if s["motivo"].strip() else self._estado_achado(s["alvo_id"])["observacao"]
                self.verificar_achado(s["alvo_id"], s["valor"], resolvedor, obs, status_permitidos, versao)
            else:
                t = self.conn.execute("SELECT confirmado_em_base, link_confirmado FROM triagem WHERE artigo_id=?", (s["alvo_id"],)).fetchone()
                self.registrar_triagem(s["alvo_id"], s["valor"], resolvedor, s["motivo"], t["confirmado_em_base"] if t else None,
                                       t["link_confirmado"] if t else None, "titulo_resumo", versao)
        except BaseException:
            self.conn.rollback()
            raise

    def descartar_sugestao(self, sugestao_id, resolvedor):
        """Descarta: a decisao atual nao muda."""
        try:
            s, resolvedor = self._abrir_sugestao(sugestao_id, resolvedor)
            self.conn.execute("UPDATE sugestoes SET situacao='descartada', resolvido_por=?, resolvido_em=? WHERE sugestao_id=?",
                              (resolvedor, agora(), sugestao_id))
            self.conn.commit()
        except BaseException:
            self.conn.rollback()
            raise

    def desfazer_ultima_decisao(self, achado_id):
        """Volta o achado ao estado anterior a ultima decisao do painel que ainda nao foi desfeita, mas so se o achado
        ainda esta como essa decisao o deixou: se outra pessoa verificou depois (painel ou planilha), recusa."""
        try:
            atual = self._iniciar_escrita(achado_id)
            l = self.conn.execute("""SELECT revisao_id, anterior_json, posterior_json FROM achados_revisoes WHERE achado_id=?
                                     AND anterior_json IS NOT NULL AND posterior_json IS NOT NULL AND desfeita=0
                                     ORDER BY revisao_id DESC LIMIT 1""", (achado_id,)).fetchone()
            if l is None:
                raise SystemExit(f"Nada a desfazer no achado {achado_id}")
            if json.loads(l["posterior_json"]) != atual:
                quem = f" por {atual['verificado_por']}" if atual["verificado"] else ""
                raise SystemExit(f"O achado {achado_id} foi alterado depois desta decisão{quem}: desfazer apagaria esse "
                                 "trabalho. Se a verificação atual estiver errada, use Revogar verificação")
            e = json.loads(l["anterior_json"])
            self.conn.execute("""UPDATE achados SET verificado=?, status_final=?, verificado_por=?, verificado_em=?,
                                 observacao=? WHERE achado_id=?""",
                              (e["verificado"], e["status_final"], e["verificado_por"], e["verificado_em"], e["observacao"], achado_id))
            self.conn.execute("UPDATE achados_revisoes SET desfeita=1 WHERE revisao_id=?", (l["revisao_id"],))
            self.conn.commit()
        except BaseException:
            self.conn.rollback()
            raise

    def desverificar_achado(self, achado_id, revisor, motivo, versao=None):
        """Revoga a verificacao (verificado = 0, sem status final) e registra isso no historico. Diferente de
        `desfazer_ultima_decisao`: nao volta a nenhum estado anterior, tira a verificacao (de qualquer origem)."""
        try:
            estado = self._iniciar_escrita(achado_id, versao)
            if not estado["verificado"]:
                raise SystemExit(f"Achado {achado_id} nao esta verificado")
            self.conn.execute("""UPDATE achados SET verificado=0, status_final=NULL, verificado_por=NULL, verificado_em=NULL
                                 WHERE achado_id=?""", (achado_id,))
            posterior = {"verificado": 0, "status_final": None, "verificado_por": None, "verificado_em": None,
                         "observacao": estado["observacao"]}
            self._inserir("achados_revisoes", achado_id=achado_id, verificado_por=str(revisor or "").strip() or "(sem revisor)",
                          status_final=None, observacao=f"verificacao desfeita: {motivo}".strip(": "), importado_em=agora(),
                          anterior_json=json.dumps(estado, ensure_ascii=False), posterior_json=json.dumps(posterior, ensure_ascii=False))
            self.conn.commit()
        except BaseException:
            self.conn.rollback()
            raise

    def copia_de_seguranca(self, pasta, manter=10, sufixo="painel"):
        """Copia consistente do banco (API de backup do SQLite) em `pasta`, chamada `<banco>_<sufixo>_<data>.db`; mantem as
        `manter` mais recentes com esse sufixo (`manter=None` mantem todas). A data vai ate o microssegundo: duas copias no
        mesmo segundo nao se sobrescrevem, e a ordem dos nomes continua a ordem das copias."""
        pasta = Path(pasta)
        pasta.mkdir(parents=True, exist_ok=True)
        nome = Path(self.conn.execute("PRAGMA database_list").fetchone()["file"]).stem
        destino = pasta / f"{nome}_{sufixo}_{datetime.now():%Y%m%d_%H%M%S_%f}.db"
        copia = sqlite3.connect(destino)
        try:
            self.conn.backup(copia)
        finally:
            copia.close()
        if manter is not None:
            for antiga in sorted(pasta.glob(f"{nome}_{sufixo}_*.db"))[:-manter]:
                antiga.unlink()
        return str(destino)

    def reclassificar_bloqueios_robots(self, aplicar=False, pasta_backup=None):
        """Separa, nas chamadas de download ja gravadas, a proibicao do site da falha de leitura do robots.txt.

        Antes, `bloqueado_por_robots` valia para os dois casos. Cada chamada com `erro LIKE 'bloqueado_por_robots%'` e decidida
        pelo status do robots.txt guardado em `extras_json` (`robots_status`; nas variantes de redirecionamento, o do
        ultimo salto `robots_salto_N` cuja consulta proibiu): 2xx = o robots.txt foi lido e proibe, a chamada fica como esta;
        >= 500 ou sem status (tempo esgotado, rede) = nao foi possivel le-lo, vira `robots_inacessivel` (ou
        `robots_inacessivel_apos_redirecionamento: <url>`); qualquer outro status fica como esta e e contado a parte.

        Sem `aplicar` so conta (nada e gravado). Com `aplicar` faz antes uma copia de seguranca (`pasta_backup`, padrao a pasta
        `backups` ao lado do banco), atualiza `chamadas.erro` e `extras_json` (`robots_inacessivel = true`, `erro_anterior`)
        numa unica transacao e registra os totais no log. Idempotente: as linhas ja migradas nao casam mais com o filtro.
        Nao mexe nos arquivos brutos nem em outra tabela. Devolve {total, mantidas_proibido, para_inacessivel,
        outro_status, atualizadas, backup, por_classe: {...}}."""
        linhas = self.conn.execute("SELECT chamada_id, erro, extras_json FROM chamadas "
                                   "WHERE etapa='download' AND erro LIKE 'bloqueado_por_robots%' ORDER BY chamada_id").fetchall()
        res = {"total": len(linhas), "mantidas_proibido": 0, "para_inacessivel": 0, "outro_status": 0, "atualizadas": 0,
               "backup": None, "por_classe": {"status_2xx": 0, "status_5xx": 0, "sem_status": 0, "outro_status": 0}}
        mudancas = []
        prefixo_salto = "bloqueado_por_robots_apos_redirecionamento"
        for l in linhas:
            try:
                extras = json.loads(l["extras_json"] or "{}")
            except ValueError:
                extras = {}
            erro = l["erro"]
            salto = erro.startswith(prefixo_salto)
            if salto:
                saltos = sorted((int(k[len("robots_salto_"):-len("_permitido")]) for k, v in extras.items()
                                 if k.startswith("robots_salto_") and k.endswith("_permitido") and v is False), reverse=True)
                status = extras.get(f"robots_salto_{saltos[0]}_status") if saltos else None
            else:
                status = extras.get("robots_status")
            if not isinstance(status, int) or isinstance(status, bool):
                status = None
            if status is None:
                classe = "sem_status"
            elif 200 <= status < 300:
                classe = "status_2xx"
            elif status >= 500:
                classe = "status_5xx"
            else:
                classe = "outro_status"
            res["por_classe"][classe] += 1
            if classe == "status_2xx":
                res["mantidas_proibido"] += 1
            elif classe == "outro_status":
                res["outro_status"] += 1
            else:
                res["para_inacessivel"] += 1
                novo_erro = "robots_inacessivel" + erro[len("bloqueado_por_robots"):]
                if salto:
                    novo_erro = "robots_inacessivel_apos_redirecionamento" + erro[len(prefixo_salto):]
                extras["robots_inacessivel"] = True
                extras["erro_anterior"] = erro
                mudancas.append((novo_erro, json.dumps(extras, ensure_ascii=False, default=str), l["chamada_id"]))
        if not aplicar or not mudancas:
            return res
        res["backup"] = self.copia_de_seguranca(pasta_backup or Path(self.conn.execute("PRAGMA database_list").fetchone()["file"]).parent / "backups",
                                                manter=None, sufixo="antes_migrar_robots")
        try:
            self.conn.executemany("UPDATE chamadas SET erro=?, extras_json=? WHERE chamada_id=?", mudancas)
            self.conn.commit()
        except BaseException:
            self.conn.rollback()
            raise
        res["atualizadas"] = len(mudancas)
        logging.info("migrar-robots: %d chamadas de download com bloqueado_por_robots | mantidas como proibicao do site: %d | "
                     "reclassificadas para robots_inacessivel: %d | outro status: %d | copia: %s", res["total"],
                     res["mantidas_proibido"], res["para_inacessivel"], res["outro_status"], res["backup"])
        return res

    def fechar(self):
        self.conn.close()

    def importar_verificacao_achados(self, df, status_permitidos, so_historico=False):
        """Importa a aba Achados. So linhas com verificado = 1 entram; verificado = 0 e ignorado de proposito (uma
        planilha exportada antes do trabalho de outro revisor nao pode apagar o que ele fez): para desfazer uma
        verificacao use `desverificar_achado` (painel). Tudo e validado antes da primeira gravacao.

        Com so_historico=True (revisao independente, `achados-importar --independente`) a decisao NAO altera o achado: entra
        so no historico (`achados_revisoes.independente = 1`) e alimenta o kappa entre revisores; nao ha conferencia de versao,
        porque nada do achado e sobrescrito."""
        selecionadas = []
        for pos, (_, r) in enumerate(df.iterrows()):
            try:
                marcado = not pd.isna(r["verificado"]) and int(float(r["verificado"])) == 1
            except (TypeError, ValueError):
                raise SystemExit(f"verificado invalido: {r['verificado']!r} (linha {pos + 2})")
            if marcado:
                selecionadas.append((pos, r))
        ids = self._ids_validos([(pos + 2, r["achado_id"]) for pos, r in selecionadas], "achado_id", "achados",
                                "achado_id", "Achado")
        self.conflitos_importacao = []
        registros = []
        confere_versao = "verificado_em" in df.columns and not so_historico
        atuais = {r[0]: (r[1] or "") for r in self.conn.execute("SELECT achado_id, verificado_em FROM achados")} if confere_versao else {}
        for (pos, r), achado_id in zip(selecionadas, ids):
            bruto_final = _v(r["status_final"])
            final = normalizar_status_final(bruto_final, status_permitidos)
            if final is None:
                raise SystemExit(f"Invalid status_final for finding {achado_id}: "
                                 f"{None if bruto_final is None else str(bruto_final).strip()!r} (linha {pos + 2})")
            if confere_versao and self._carimbo(r["verificado_em"]) != atuais.get(achado_id, ""):
                self.conflitos_importacao.append((achado_id, pos + 2))       # verificado por outra pessoa depois da exportacao
                continue
            registros.append((achado_id, final, _v(r["verificado_por"]), _v(r["observacao"])))
        if registros and not so_historico:
            marcas = ",".join("?" for _ in registros)
            fora = [r[0] for r in self.conn.execute(
                f"""SELECT a.achado_id FROM achados a JOIN classificacoes k ON k.classificacao_id=a.classificacao_id
                    JOIN execucoes e ON e.run_id=k.run_id WHERE e.no_relatorio=0 AND a.achado_id IN ({marcas})""",
                [x[0] for x in registros])]
            if fora:
                logging.warning("Achados de execucao fora do relatorio (nao entram em Secretarias nem em Resumo_UF): %s",
                                ", ".join(str(i) for i in sorted(fora)))
        for achado_id, final, por, obs in registros:
            self._gravar_verificacao(achado_id, final, por, obs, so_historico=so_historico)
        self.conn.commit()
        return len(registros)

    def candidatos_auditoria_negativos(self):
        """Paginas que o modelo classificou SEM achados e que ainda nao foram conferidas por ninguem (`v_negativos_auditaveis`
        menos as que ja estao em `auditoria_negativos`): classificacao_id, uf, url_id, url, texto_path (arquivo do texto
        extraido, para a pessoa ler), classificador, prompt_versao, run_id. Ja conferidas ficam fora, para uma nova amostra
        continuar o sorteio sem repetir pagina."""
        return [dict(l) for l in self.conn.execute(
            """SELECT n.classificacao_id, n.uf, n.url_id, u.url_original AS url, p.texto_path, n.classificador, n.prompt_versao,
                      n.run_id
               FROM v_negativos_auditaveis n JOIN urls u ON u.url_id = n.url_id LEFT JOIN paginas p ON p.pagina_id = n.pagina_id
               WHERE NOT EXISTS (SELECT 1 FROM auditoria_negativos a WHERE a.classificacao_id = n.classificacao_id)
               ORDER BY n.classificacao_id""")]

    def resumo_auditoria_negativos(self):
        """{n_auditadas, n_perdidas, n_universo} da auditoria dos negativos: paginas conferidas (por classificacao, como
        `v_auditoria_negativos`), quantas tinham aplicacao perdida e o universo auditavel (`v_negativos_auditaveis`)."""
        t = self.conn.execute("SELECT n_auditadas, n_com_aplicacao_perdida FROM v_auditoria_negativos WHERE grupo = 'total'").fetchone()
        universo = self.conn.execute("SELECT COUNT(*) FROM v_negativos_auditaveis").fetchone()[0]
        return {"n_auditadas": int(t[0] or 0) if t else 0, "n_perdidas": int(t[1] or 0) if t else 0, "n_universo": int(universo)}

    def achados_para_rotulagem(self):
        """Todos os achados vigentes (as colunas da aba Achados da exportacao, `v_achados_revisao`) mais `fonte_oficial_efetiva`
        (a mesma que `analises/h2_logistica.py` usa como preditor), como dicionarios, por `achado_id`. Inclui os ja verificados:
        quem chama conta e filtra. So le."""
        return [dict(l) for l in self.conn.execute(
            """SELECT v.*, COALESCE(v.fonte_oficial_final, v.fonte_oficial) AS fonte_oficial_efetiva
               FROM v_achados_revisao v ORDER BY v.achado_id""")]

    def artigos_para_rotulagem(self):
        """Artigos de `r_artigos` com o necessario para montar a aba Triagem da exportacao (mesmas colunas) e para estratificar:
        `titulo`, `snippet` e `autores_publicacao` (relevancia), `status_escopo` e `valido_escopo` (ultimo veredito do modelo,
        None se nao houve) e `decisao` ('pendente' se a pessoa ainda nao decidiu). Por `artigo_id`. So le."""
        return [dict(l) for l in self.conn.execute(
            """SELECT a.artigo_id, a.titulo, a.ano, a.link, a.citacoes, a.autores_publicacao, a.snippet,
                      e.status AS status_escopo, e.valido AS valido_escopo,
                      CASE WHEN e.status IS NULL THEN NULL
                           ELSE e.status || CASE WHEN e.categoria_motivo IS NOT NULL THEN ': ' || e.categoria_motivo ELSE '' END END AS triagem_llm,
                      COALESCE(t.decisao, 'pendente') AS decisao, t.motivo, t.confirmado_em_base, t.link_confirmado, t.revisor,
                      t.revisado_em, t.decisao_texto_completo, t.motivo_texto_completo
               FROM r_artigos a
               LEFT JOIN triagem t ON t.artigo_id = a.artigo_id
               LEFT JOIN triagem_escopo e ON e.id = (SELECT x.id FROM triagem_escopo x
                                                     WHERE x.fonte = 'artigo' AND x.item_id = a.artigo_id AND x.uf = ''
                                                     ORDER BY x.criado_em DESC, x.id DESC LIMIT 1)
               ORDER BY a.artigo_id""")]

    def linhas_catalogo(self):
        """Uma consulta SQL com as linhas do catalogo de referencias a partir de `r_artigos`."""
        return [dict(l) for l in self.conn.execute(SQL_CATALOGO)]

    def salvar_leitura(self, linhas):
        """Salva campos de leitura de referencias preenchidos em planilha."""
        if not linhas:
            return 0
        ids = [int(l["artigo_id"]) for l in linhas]
        ph = ",".join("?" for _ in ids)
        existentes = {r[0] for r in self.conn.execute(f"SELECT artigo_id FROM artigos WHERE artigo_id IN ({ph})", ids)}
        for l in linhas:
            if l["artigo_id"] not in existentes:
                raise ValueError(f"ID {l['artigo_id']}: nao existe no banco")

        atuais = {r["artigo_id"]: dict(r) for r in self.conn.execute(
            f"SELECT artigo_id, categoria, eixo, prioridade, status_leitura, notas FROM leitura_referencias WHERE artigo_id IN ({ph})",
            ids
        )}
        alteradas = 0
        for l in linhas:
            artigo_id = int(l["artigo_id"])
            cat = l["categoria"]
            eixo = l["eixo"]
            prio = l["prioridade"]
            status = l["status_leitura"] or "Nao iniciado"
            notas = l["notas"]
            atual = atuais.get(artigo_id)
            if atual is None:
                if cat is None and eixo is None and prio is None and status == "Nao iniciado" and notas is None:
                    continue
            else:
                if (atual["categoria"] == cat and
                    atual["eixo"] == eixo and
                    atual["prioridade"] == prio and
                    atual["status_leitura"] == status and
                    atual["notas"] == notas):
                    continue
            self.conn.execute(
                """INSERT INTO leitura_referencias (artigo_id, categoria, eixo, prioridade, status_leitura, notas, atualizado_em)
                   VALUES (?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(artigo_id) DO UPDATE SET
                       categoria=excluded.categoria,
                       eixo=excluded.eixo,
                       prioridade=excluded.prioridade,
                       status_leitura=excluded.status_leitura,
                       notas=excluded.notas,
                       atualizado_em=excluded.atualizado_em""",
                (artigo_id, cat, eixo, prio, status, notas, agora())
            )
            atuais[artigo_id] = {
                "artigo_id": artigo_id,
                "categoria": cat,
                "eixo": eixo,
                "prioridade": prio,
                "status_leitura": status,
                "notas": notas,
            }
            alteradas += 1
        self.conn.commit()
        return alteradas

    def importar_auditoria_negativos(self, registros):
        """Grava as respostas da auditoria (saida de `dominio.auditoria_negativos.validar_respostas`). Tudo e conferido antes
        da primeira gravacao: a classificacao precisa existir, nao ter achados e, se a planilha traz `url_id` e `uf`, bater
        com o banco. Idempotente: a mesma resposta do mesmo revisor nao grava de novo; uma resposta DIFERENTE para o mesmo
        (classificacao, revisor) nao sobrescreve nada e e devolvida em `conflitos` [(classificacao_id, revisor, linha)].
        Devolve {novas, iguais, conflitos}."""
        pares = [(r["linha"], r["classificacao_id"]) for r in registros]
        self._ids_validos(pares, "classificacao_id", "classificacoes", "classificacao_id", "Classificação")
        res = {"novas": 0, "iguais": 0, "conflitos": []}
        novas = []
        for r in registros:
            k = self.conn.execute("SELECT url_id, uf FROM classificacoes WHERE classificacao_id=?", (r["classificacao_id"],)).fetchone()
            if self.conn.execute("SELECT 1 FROM achados WHERE classificacao_id=?", (r["classificacao_id"],)).fetchone():
                raise SystemExit(f"A classificação {r['classificacao_id']} tem achados: não é uma página sem achado (linha {r['linha']})")
            if (r["url_id"] and str(r["url_id"]).split(".")[0] != str(k["url_id"])) or (r["uf"] and r["uf"] != k["uf"]):
                raise SystemExit(f"url_id e uf não conferem com a classificação {r['classificacao_id']} (linha {r['linha']})")
            antes = self.conn.execute("SELECT tinha_aplicacao, tecnologia FROM auditoria_negativos WHERE classificacao_id=? AND revisor=?",
                                      (r["classificacao_id"], r["revisor"])).fetchone()
            if antes is None:
                novas.append((r, k))
            elif tuple(antes) == (r["tinha_aplicacao"], r["tecnologia"]):
                res["iguais"] += 1
            else:
                res["conflitos"].append((r["classificacao_id"], r["revisor"], r["linha"]))
        for r, k in novas:
            self._inserir("auditoria_negativos", classificacao_id=r["classificacao_id"], url_id=k["url_id"], uf=k["uf"],
                          revisor=r["revisor"], revisado_em=agora(), tinha_aplicacao=r["tinha_aplicacao"],
                          tecnologia=r["tecnologia"], observacao=r["observacao"])
        self.conn.commit()
        res["novas"] = len(novas)
        return res

    def importar_artigos_manuais(self, df):
        """Artigos informados a mao nas buscas manuais. Entram em `artigos` (deduplicados por titulo) e em
        `ocorrencias_manuais`. Reimportar o mesmo arquivo nao duplica nada. Devolve (ocorrencias novas, artigos novos)."""
        ocorrencias = novos = 0
        for _, r in df.iterrows():
            titulo = str(r["titulo"]).strip()
            chave = chave_dedup_titulo(titulo)
            link = _v(r["link"]) if "link" in df.columns else None
            linha = self.conn.execute("SELECT artigo_id FROM artigos WHERE chave_dedup=?", (chave,)).fetchone()
            if linha:
                artigo_id = linha["artigo_id"]
                if link:
                    self.conn.execute("UPDATE artigos SET link=COALESCE(link, ?) WHERE artigo_id=?", (link, artigo_id))
            else:
                artigo_id = self._inserir(
                    "artigos", chave_dedup=chave, titulo=titulo, link=link,
                    autores_publicacao=_v(r["autores_publicacao"]) if "autores_publicacao" in df.columns else None,
                    ano=_int(r["ano"]) if "ano" in df.columns else None, snippet=None,
                    citacoes=_int(r["citacoes"]) if "citacoes" in df.columns else None,
                    primeira_vez_run=f"manual:{r['base']}", primeira_vez_em=agora())
                novos += 1
            data = str(_v(r["data_busca"]) or "") if "data_busca" in df.columns else ""
            cur = self.conn.execute(
                """INSERT OR IGNORE INTO ocorrencias_manuais (artigo_id, base, termo_id, data_busca, posicao, importado_em)
                   VALUES (?,?,?,?,?,?)""",
                (artigo_id, r["base"], r["termo_id"], data,
                 _int(r["posicao"]) if "posicao" in df.columns else None, agora()))
            ocorrencias += cur.rowcount
        self.conn.commit()
        return ocorrencias, novos

    # ---------- matriz de revisao de literatura (RB44) ----------
    def garantir_colunas_fixas(self, colunas):
        """Insere colunas fixas ausentes na matriz; colunas existentes não são alteradas."""
        quando = agora()
        inseridas = 0
        em_transacao = self.conn.in_transaction
        if not em_transacao:
            self.conn.execute("BEGIN IMMEDIATE")
        try:
            existentes = {r["coluna_id"] for r in self.conn.execute("SELECT coluna_id FROM matriz_colunas")}
            for ordem, c in enumerate(colunas, 1):
                cid = c["id"]
                if cid not in existentes:
                    self._inserir("matriz_colunas", coluna_id=cid, rotulo=c["rotulo"], instrucao=c["instrucao"],
                                  fixa=1, ordem=ordem, ativa=1, criado_por=None, criado_em=quando)
                    existentes.add(cid)
                    inseridas += 1
            if not em_transacao:
                self.conn.commit()
            return inseridas
        except BaseException:
            if not em_transacao:
                self.conn.rollback()
            raise

    def colunas_matriz(self, so_ativas=True):
        """Lista as colunas da matriz ordenadas por `ordem`, depois `coluna_id`."""
        sql = "SELECT coluna_id, rotulo, instrucao, fixa, ordem, ativa, criado_por, criado_em FROM matriz_colunas"
        if so_ativas:
            sql += " WHERE ativa = 1"
        sql += " ORDER BY ordem, coluna_id"
        saida = []
        for r in self.conn.execute(sql).fetchall():
            d = dict(r)
            d["fixa"] = bool(d["fixa"])
            d["ativa"] = bool(d["ativa"])
            saida.append(d)
        return saida

    def criar_coluna_matriz(self, coluna_id, rotulo, instrucao, criado_por):
        """Cria uma coluna personalizada ativa no fim da ordem."""
        em_transacao = self.conn.in_transaction
        if not em_transacao:
            self.conn.execute("BEGIN IMMEDIATE")
        try:
            if self.conn.execute("SELECT 1 FROM matriz_colunas WHERE coluna_id = ?", (coluna_id,)).fetchone():
                raise ValueError("Já existe uma coluna com esse nome.")
            row = self.conn.execute("SELECT COALESCE(MAX(ordem), 0) AS m FROM matriz_colunas").fetchone()
            ordem = int(row["m"]) + 1
            self._inserir("matriz_colunas", coluna_id=coluna_id, rotulo=rotulo, instrucao=instrucao,
                          fixa=0, ordem=ordem, ativa=1, criado_por=criado_por, criado_em=agora())
            if not em_transacao:
                self.conn.commit()
        except BaseException:
            if not em_transacao:
                self.conn.rollback()
            raise

    def desativar_coluna_matriz(self, coluna_id):
        """Desativa uma coluna personalizada; recusa fixas ou desconhecidas."""
        em_transacao = self.conn.in_transaction
        if not em_transacao:
            self.conn.execute("BEGIN IMMEDIATE")
        try:
            row = self.conn.execute("SELECT fixa, ativa FROM matriz_colunas WHERE coluna_id = ?", (coluna_id,)).fetchone()
            if row is None:
                raise ValueError("Coluna inexistente.")
            if row["fixa"]:
                raise ValueError("As colunas fixas não podem ser removidas.")
            if row["ativa"]:
                self.conn.execute("UPDATE matriz_colunas SET ativa = 0 WHERE coluna_id = ?", (coluna_id,))
            if not em_transacao:
                self.conn.commit()
        except BaseException:
            if not em_transacao:
                self.conn.rollback()
            raise

    def salvar_documento_artigo(self, artigo_id, formato, origem, raw_path, raw_sha256, paginas, extrator,
                                enviado_por=None, url=None, doi=None, chamada_id=None):
        """Salva um documento (PDF ou HTML) e suas páginas para um artigo, idempotente por `(artigo_id, raw_sha256)`."""
        em_transacao = self.conn.in_transaction
        if not em_transacao:
            self.conn.execute("BEGIN IMMEDIATE")
        try:
            if self.conn.execute("SELECT 1 FROM artigos WHERE artigo_id = ?", (artigo_id,)).fetchone() is None:
                raise ValueError("Artigo inexistente.")
            if formato not in ("pdf", "html"):
                raise ValueError("Formato do documento inválido.")
            if origem not in ("envio", "download"):
                raise ValueError("Origem do documento inválida.")
            if not isinstance(extrator, str) or not extrator.strip():
                raise ValueError("Informe o extrator do documento.")
            if not isinstance(paginas, list):
                raise ValueError("Páginas inválidas.")
            vistos = set()
            tem_texto = False
            for item in paginas:
                if not isinstance(item, (tuple, list)) or len(item) != 2:
                    raise ValueError("Páginas inválidas.")
                num, txt = item
                if isinstance(num, bool) or not isinstance(num, int) or num < 1 or num in vistos or not isinstance(txt, str):
                    raise ValueError("Páginas inválidas.")
                vistos.add(num)
                if txt.strip():
                    tem_texto = True
            if not tem_texto:
                raise ValueError("O documento não tem texto em nenhuma página.")

            doi_norm = DD.normalizar_doi(doi)
            existente = self.conn.execute(
                "SELECT documento_id, doi FROM artigo_documentos WHERE artigo_id = ? AND raw_sha256 = ?",
                (artigo_id, raw_sha256)).fetchone()
            if existente is not None:
                if existente["doi"] is None and doi_norm is not None:
                    self.conn.execute(
                        "UPDATE artigo_documentos SET doi = ? WHERE documento_id = ?",
                        (doi_norm, existente["documento_id"]))
                if not em_transacao:
                    self.conn.commit()
                return existente["documento_id"], False
            documento_id = self._inserir(
                "artigo_documentos", artigo_id=artigo_id, formato=formato, origem=origem, url=url,
                doi=doi_norm, extrator=extrator.strip(), enviado_por=enviado_por,
                raw_path=raw_path, raw_sha256=raw_sha256, n_paginas=len(paginas),
                chamada_id=chamada_id, criado_em=agora())
            for num, txt in paginas:
                self.conn.execute(
                    "INSERT INTO documento_paginas (documento_id, numero, texto) VALUES (?, ?, ?)",
                    (documento_id, num, txt))
            if not em_transacao:
                self.conn.commit()
            return documento_id, True
        except BaseException:
            if not em_transacao:
                self.conn.rollback()
            raise

    def _montar_documento(self, row):
        if row is None:
            return None
        d = dict(row)
        pags = self.conn.execute(
            "SELECT numero, texto FROM documento_paginas WHERE documento_id = ? ORDER BY numero",
            (d["documento_id"],)).fetchall()
        d["paginas"] = [(r["numero"], r["texto"]) for r in pags]
        return d

    def documento_do_artigo(self, artigo_id):
        """Devolve o documento mais recente do artigo com título e lista ordenada `(numero, texto)` de páginas."""
        row = self.conn.execute(
            """SELECT d.*, a.titulo FROM artigo_documentos d
               JOIN artigos a ON a.artigo_id = d.artigo_id
               WHERE d.artigo_id = ? ORDER BY d.documento_id DESC LIMIT 1""",
            (artigo_id,)).fetchone()
        return self._montar_documento(row)

    def documento_por_conteudo(self, raw_sha256):
        """Devolve o documento mais recente com o mesmo `raw_sha256`, de qualquer artigo."""
        row = self.conn.execute(
            """SELECT d.*, a.titulo FROM artigo_documentos d
               JOIN artigos a ON a.artigo_id = d.artigo_id
               WHERE d.raw_sha256 = ? ORDER BY d.documento_id DESC LIMIT 1""",
            (raw_sha256,)).fetchone()
        return self._montar_documento(row)

    def documento_por_doi(self, doi):
        """Devolve o documento mais recente com o mesmo DOI normalizado, de qualquer artigo."""
        doi_norm = DD.normalizar_doi(doi)
        if doi_norm is None:
            return None
        row = self.conn.execute(
            """SELECT d.*, a.titulo FROM artigo_documentos d
               JOIN artigos a ON a.artigo_id = d.artigo_id
               WHERE d.doi = ? ORDER BY d.documento_id DESC LIMIT 1""",
            (doi_norm,)).fetchone()
        return self._montar_documento(row)

    def salvar_metadados_artigo(self, artigo_id, fonte, doi, resumo, titulo_fonte, ano_fonte, chamada_id, agora):
        """Salva o DOI e o resumo de uma fonte aberta para um artigo, preservando a primeira gravação."""
        max_id = 9223372036854775807
        if isinstance(artigo_id, bool) or not isinstance(artigo_id, int) or not (1 <= artigo_id <= max_id):
            raise ValueError(f"artigo inexistente: {artigo_id!r}")

        em_transacao = self.conn.in_transaction
        try:
            if self.conn.execute("SELECT 1 FROM artigos WHERE artigo_id = ?", (artigo_id,)).fetchone() is None:
                raise ValueError(f"artigo inexistente: {artigo_id!r}")
            if not isinstance(fonte, str) or fonte not in ("crossref", "openalex"):
                raise ValueError(f"fonte inválida: {fonte!r}")
            if not isinstance(doi, str) or "\x00" in doi or DD.normalizar_doi(doi) != doi:
                raise ValueError("DOI inválido")
            if resumo is not None and (not isinstance(resumo, str) or "\x00" in resumo):
                raise ValueError("resumo inválido")
            if not isinstance(titulo_fonte, str) or "\x00" in titulo_fonte or not titulo_fonte.strip():
                raise ValueError("título da fonte vazio")
            if isinstance(ano_fonte, bool) or not isinstance(ano_fonte, int) or not (1 <= ano_fonte <= 9999):
                raise ValueError("ano da fonte inválido")
            if chamada_id is not None and (
                isinstance(chamada_id, bool) or not isinstance(chamada_id, int) or not (1 <= chamada_id <= max_id)
            ):
                raise ValueError(f"chamada inválida: {chamada_id!r}")
            if not isinstance(agora, str) or "\x00" in agora or not agora.strip():
                raise ValueError("data inválida")

            if not em_transacao and not self.conn.in_transaction:
                self.conn.execute("BEGIN IMMEDIATE")
            cur = self.conn.execute(
                """INSERT INTO artigo_metadados
                   (artigo_id, fonte, doi, resumo, titulo_fonte, ano_fonte, chamada_id, criado_em)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT (artigo_id, fonte) DO NOTHING""",
                (artigo_id, fonte, doi, resumo, titulo_fonte, ano_fonte, chamada_id, agora),
            )
            inserido = cur.rowcount == 1
            if not em_transacao:
                self.conn.commit()
            return inserido
        except BaseException:
            if not em_transacao:
                self.conn.rollback()
            raise

    def metadados_do_artigo(self, artigo_id):
        """Devolve os metadados gravados para o artigo, ordenados por `fonte`."""
        if isinstance(artigo_id, bool) or not isinstance(artigo_id, int) or not (1 <= artigo_id <= 9223372036854775807):
            return []
        rows = self.conn.execute(
            """SELECT fonte, doi, resumo, titulo_fonte, ano_fonte, chamada_id, criado_em
               FROM artigo_metadados WHERE artigo_id = ? ORDER BY fonte""",
            (artigo_id,),
        ).fetchall()
        return [dict(r) for r in rows]

    @staticmethod
    def _agora_embedding_valida(agora):
        if not isinstance(agora, str) or "\x00" in agora or not agora.strip():
            return False
        try:
            agora.encode("utf-8")
        except UnicodeEncodeError:
            return False
        return True

    def salvar_doi_informado(self, artigo_id, doi, informado_por, agora):
        """Guarda o DOI que o pesquisador informou para o artigo (um por artigo); devolve `{"doi", "mudou"}`."""
        max_id = 9223372036854775807
        if isinstance(artigo_id, bool) or not isinstance(artigo_id, int) or not (1 <= artigo_id <= max_id):
            raise ValueError("artigo inválido")
        em_transacao = self.conn.in_transaction
        try:
            if not em_transacao:
                self.conn.execute("BEGIN IMMEDIATE")
            if self.conn.execute("SELECT 1 FROM artigos WHERE artigo_id = ?", (artigo_id,)).fetchone() is None:
                raise ValueError("artigo inválido")
            novo = DD.doi_informado_valido(doi)
            if not isinstance(informado_por, str) or informado_por.strip() == "" or len(informado_por) > 200:
                raise ValueError("quem informou é obrigatório")
            atual = self.conn.execute("SELECT doi FROM artigo_doi_informado WHERE artigo_id = ?", (artigo_id,)).fetchone()
            if atual is not None and atual["doi"] == novo:
                mudou = False
            else:
                self.conn.execute(
                    """INSERT INTO artigo_doi_informado (artigo_id, doi, informado_por, informado_em)
                       VALUES (?, ?, ?, ?)
                       ON CONFLICT (artigo_id) DO UPDATE SET doi = excluded.doi,
                           informado_por = excluded.informado_por, informado_em = excluded.informado_em""",
                    (artigo_id, novo, informado_por, agora),
                )
                mudou = True
            if not em_transacao:
                self.conn.commit()
            return {"doi": novo, "mudou": mudou}
        except BaseException:
            if not em_transacao:
                self.conn.rollback()
            raise

    def doi_informado(self, artigo_id):
        """DOI informado pelo pesquisador para o artigo, com quem e quando; `None` se não há."""
        linha = self.conn.execute(
            "SELECT doi, informado_por, informado_em FROM artigo_doi_informado WHERE artigo_id = ?", (artigo_id,)
        ).fetchone()
        return None if linha is None else {"doi": linha["doi"], "informado_por": linha["informado_por"],
                                           "informado_em": linha["informado_em"]}

    def salvar_embedding(self, artigo_id, modelo, dimensao, texto_sha256, vetor, chamada_id, agora, campo="ficha"):
        """Salva o vetor de embedding de um texto (campo) de um artigo, preservando a primeira gravação da chave."""
        max_id = 9223372036854775807
        if isinstance(artigo_id, bool) or not isinstance(artigo_id, int) or not (1 <= artigo_id <= max_id):
            raise ValueError(f"artigo inexistente: {artigo_id!r}")

        em_transacao = self.conn.in_transaction
        try:
            if self.conn.execute("SELECT 1 FROM artigos WHERE artigo_id = ?", (artigo_id,)).fetchone() is None:
                raise ValueError(f"artigo inexistente: {artigo_id!r}")
            if not DE.modelo_embedding_valido(modelo):
                raise ValueError("modelo inválido")
            if isinstance(dimensao, bool) or not isinstance(dimensao, int) or not (1 <= dimensao <= 8192):
                raise ValueError("dimensão inválida")
            if not isinstance(texto_sha256, str) or not re.fullmatch(r"[0-9a-f]{64}", texto_sha256):
                raise ValueError("sha256 do texto inválido")
            if not isinstance(vetor, (list, tuple)):
                raise ValueError("vetor inválido")
            floats = DE.floats_do_vetor(vetor, dimensao, "vetor inválido")
            if chamada_id is not None and (
                isinstance(chamada_id, bool) or not isinstance(chamada_id, int) or not (1 <= chamada_id <= max_id)
            ):
                raise ValueError(f"chamada inválida: {chamada_id!r}")
            if not self._agora_embedding_valida(agora):
                raise ValueError("data inválida")
            if not isinstance(campo, str) or campo not in DE.CAMPOS_DE_EMBEDDING:
                raise ValueError("campo inválido")

            vetor_json = json.dumps(floats, separators=(",", ":"))
            if not em_transacao and not self.conn.in_transaction:
                self.conn.execute("BEGIN IMMEDIATE")
            cur = self.conn.execute(
                """INSERT INTO embeddings
                   (artigo_id, modelo, dimensao, texto_sha256, vetor, chamada_id, criado_em, campo)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT (artigo_id, modelo, dimensao, texto_sha256) DO NOTHING""",
                (artigo_id, modelo, dimensao, texto_sha256, vetor_json, chamada_id, agora, campo),
            )
            inserido = cur.rowcount == 1
            if not em_transacao:
                self.conn.commit()
            return inserido
        except BaseException:
            if not em_transacao:
                self.conn.rollback()
            raise

    def reservar_busca_sentido(self, usuario_id, agora, limite):
        """Reserva uma busca paga do dia da pessoa usuária: devolve o `busca_id`, ou `None` quando o limite do dia já foi
        atingido. Valores inválidos levantam `ValueError` antes de qualquer gravação."""
        if isinstance(usuario_id, bool) or not isinstance(usuario_id, int) or not (1 <= usuario_id <= 9223372036854775807):
            raise ValueError("usuário inválido")
        if isinstance(limite, bool) or not isinstance(limite, int) or not (1 <= limite <= 10000):
            raise ValueError("limite inválido")
        if not self._agora_embedding_valida(agora):
            raise ValueError("data inválida")
        try:
            momento = datetime.fromisoformat(agora)
        except ValueError:
            raise ValueError("data inválida") from None
        if momento.utcoffset() != timedelta(0):
            raise ValueError("data inválida")
        dia = agora[:10]

        em_transacao = self.conn.in_transaction
        try:
            if not em_transacao:
                self.conn.execute("BEGIN IMMEDIATE")
            usadas = self.conn.execute(
                "SELECT COUNT(*) FROM buscas_sentido WHERE usuario_id = ? AND dia = ?", (usuario_id, dia)
            ).fetchone()[0]
            if usadas >= limite:
                if not em_transacao:
                    self.conn.commit()
                return None
            cur = self.conn.execute(
                "INSERT INTO buscas_sentido (usuario_id, dia, criado_em) VALUES (?, ?, ?)", (usuario_id, dia, agora)
            )
            if not em_transacao:
                self.conn.commit()
            return cur.lastrowid
        except BaseException:
            if not em_transacao:
                self.conn.rollback()
            raise

    def vetor_em_cache(self, chave, provedor, modelo, dimensao):
        """Devolve o vetor da frase guardado no cache, como lista de floats, ou `None` se ausente ou inválido."""
        linha = self.conn.execute(
            "SELECT vetor FROM vetores_consulta WHERE chave = ? AND provedor = ? AND modelo = ? AND dimensao = ?",
            (chave, provedor, modelo, dimensao),
        ).fetchone()
        if linha is None:
            return None
        try:
            return list(DE.vetor_gravado(linha[0], dimensao))
        except ValueError:
            return None

    def guardar_vetor_consulta(self, chave, provedor, modelo, dimensao, vetor, agora):
        """Guarda o vetor de uma frase no cache, preservando o primeiro vetor válido; um vetor inválido gravado antes é
        trocado pelo novo."""
        if not self._agora_embedding_valida(agora):
            raise ValueError("data inválida")
        if not isinstance(vetor, (list, tuple)):
            raise ValueError("vetor inválido")
        floats = DE.floats_do_vetor(vetor, dimensao, "vetor inválido")
        vetor_json = json.dumps(floats, separators=(",", ":"))

        em_transacao = self.conn.in_transaction
        try:
            if not em_transacao:
                self.conn.execute("BEGIN IMMEDIATE")
            linha = self.conn.execute("SELECT vetor FROM vetores_consulta WHERE chave = ?", (chave,)).fetchone()
            if linha is None:
                self.conn.execute(
                    """INSERT INTO vetores_consulta (chave, provedor, modelo, dimensao, vetor, criado_em)
                       VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT (chave) DO NOTHING""",
                    (chave, provedor, modelo, dimensao, vetor_json, agora),
                )
            else:
                try:
                    DE.vetor_gravado(linha[0], dimensao)
                except ValueError:
                    self.conn.execute(
                        "UPDATE vetores_consulta SET provedor = ?, modelo = ?, dimensao = ?, vetor = ?, criado_em = ? "
                        "WHERE chave = ?",
                        (provedor, modelo, dimensao, vetor_json, agora, chave),
                    )
            if not em_transacao:
                self.conn.commit()
        except BaseException:
            if not em_transacao:
                self.conn.rollback()
            raise

    def embedding_do_artigo(self, artigo_id, modelo, dimensao, texto_sha256):
        """Devolve o vetor gravado como tupla de floats, ou `None` se inexistente ou chave inválida."""
        if isinstance(artigo_id, bool) or not isinstance(artigo_id, int) or not (1 <= artigo_id <= 9223372036854775807):
            return None
        if not DE.modelo_embedding_valido(modelo):
            return None
        if isinstance(dimensao, bool) or not isinstance(dimensao, int) or not (1 <= dimensao <= 8192):
            return None
        if not isinstance(texto_sha256, str) or not re.fullmatch(r"[0-9a-f]{64}", texto_sha256):
            return None
        row = self.conn.execute(
            """SELECT vetor FROM embeddings
               WHERE artigo_id = ? AND modelo = ? AND dimensao = ? AND texto_sha256 = ?""",
            (artigo_id, modelo, dimensao, texto_sha256),
        ).fetchone()
        if row is None:
            return None
        return DE.vetor_gravado(row["vetor"], dimensao)

    def chaves_de_embeddings(self, modelo, dimensao, artigo_ids) -> set[tuple[int, str]]:
        """Devolve o conjunto `(artigo_id, texto_sha256)` já gravado para `modelo` e `dimensao` dentre `artigo_ids`."""
        if not DE.modelo_embedding_valido(modelo):
            return set()
        if isinstance(dimensao, bool) or not isinstance(dimensao, int) or not (1 <= dimensao <= 8192):
            return set()
        ids_validos = list(dict.fromkeys(
            x for x in artigo_ids
            if not isinstance(x, bool) and isinstance(x, int) and 1 <= x <= 9223372036854775807
        ))
        if not ids_validos:
            return set()
        marcas = ", ".join("?" for _ in ids_validos)
        sql = (
            f"SELECT artigo_id, texto_sha256 FROM embeddings "
            f"WHERE modelo = ? AND dimensao = ? AND artigo_id IN ({marcas})"
        )
        rows = self.conn.execute(sql, (modelo, dimensao, *ids_validos)).fetchall()
        return {(r["artigo_id"], r["texto_sha256"]) for r in rows}

    def salvar_celulas_matriz(self, artigo_id, documento_id, celulas, chamada_id, prompt_versao):
        """Grava células da matriz para um artigo, preservando decisões humanas e evitando regravar `ia` idênticas."""
        em_transacao = self.conn.in_transaction
        if not em_transacao:
            self.conn.execute("BEGIN IMMEDIATE")
        try:
            if self.conn.execute("SELECT 1 FROM artigos WHERE artigo_id = ?", (artigo_id,)).fetchone() is None:
                raise ValueError("Artigo inexistente.")
            colunas_validas = {r["coluna_id"] for r in self.conn.execute("SELECT coluna_id FROM matriz_colunas")}
            for c in celulas:
                cid = c["coluna_id"]
                if cid not in colunas_validas:
                    raise ValueError(f"Coluna inexistente: {cid}.")
            if documento_id is not None:
                prow = self.conn.execute(
                    "SELECT artigo_id FROM artigo_documentos WHERE documento_id = ?", (documento_id,)).fetchone()
                if prow is None or prow["artigo_id"] != artigo_id:
                    raise ValueError("O documento não é deste artigo.")

            existentes = {
                r["coluna_id"]: dict(r)
                for r in self.conn.execute("SELECT * FROM matriz_celulas WHERE artigo_id = ?", (artigo_id,))
            }
            contagens = {"gravadas": 0, "inalteradas": 0, "preservadas": 0}
            quando = agora()
            for c in celulas:
                cid = c["coluna_id"]
                ev_conf = None if c["evidencia_confere"] is None else int(bool(c["evidencia_confere"]))
                valido = None if c["valido"] is None else int(bool(c["valido"]))
                problemas = list(c["problemas"])
                prob_json = json.dumps(problemas, ensure_ascii=False)
                atual = existentes.get(cid)
                if atual is not None:
                    if atual["estado"] in ("revisada", "rejeitada"):
                        contagens["preservadas"] += 1
                        continue
                    if (
                        atual["estado"] == "ia"
                        and atual["documento_id"] == documento_id
                        and atual["valido"] == 1
                        and not valido
                    ):
                        contagens["preservadas"] += 1
                        continue
                    atual_prob = json.loads(atual["problemas_json"]) if atual["problemas_json"] else []
                    if (
                        atual["estado"] == "ia"
                        and atual["documento_id"] == documento_id
                        and atual["valor"] == c["valor"]
                        and atual["evidencia"] == c["evidencia"]
                        and atual["pagina"] == c["pagina"]
                        and atual["evidencia_confere"] == ev_conf
                        and atual["valido"] == valido
                        and atual_prob == problemas
                        and atual["chamada_id"] == chamada_id
                        and atual["prompt_versao"] == prompt_versao
                    ):
                        contagens["inalteradas"] += 1
                        continue
                    self.conn.execute(
                        """UPDATE matriz_celulas
                           SET documento_id=?, valor=?, evidencia=?, pagina=?, evidencia_confere=?, valido=?,
                               problemas_json=?, estado='ia', chamada_id=?, prompt_versao=?, revisor=NULL, atualizado_em=?
                           WHERE celula_id=?""",
                        (documento_id, c["valor"], c["evidencia"], c["pagina"], ev_conf, valido,
                         prob_json, chamada_id, prompt_versao, quando, atual["celula_id"]))
                    contagens["gravadas"] += 1
                else:
                    self._inserir(
                        "matriz_celulas", artigo_id=artigo_id, coluna_id=cid, documento_id=documento_id,
                        valor=c["valor"], evidencia=c["evidencia"], pagina=c["pagina"],
                        evidencia_confere=ev_conf, valido=valido, problemas_json=prob_json,
                        estado="ia", chamada_id=chamada_id, prompt_versao=prompt_versao,
                        revisor=None, atualizado_em=quando)
                    contagens["gravadas"] += 1

            if not em_transacao:
                self.conn.commit()
            return contagens
        except BaseException:
            if not em_transacao:
                self.conn.rollback()
            raise

    @staticmethod
    def _formatar_celula_matriz(row):
        d = dict(row)
        pj = d.pop("problemas_json", None)
        d["problemas"] = json.loads(pj) if pj else []
        d["evidencia_confere"] = None if d["evidencia_confere"] is None else bool(d["evidencia_confere"])
        d["valido"] = None if d["valido"] is None else bool(d["valido"])
        return d

    def celulas_matriz(self, artigo_ids=None):
        """Lista células da matriz ordenadas por `artigo_id` e pela ordem da coluna."""
        if artigo_ids is not None and len(artigo_ids) == 0:
            return []
        sql = """SELECT m.celula_id, m.artigo_id, m.coluna_id, m.documento_id, m.valor, m.evidencia, m.pagina,
                        m.evidencia_confere, m.valido, m.problemas_json, m.estado, m.chamada_id,
                        m.prompt_versao, m.revisor, m.atualizado_em
                 FROM matriz_celulas m
                 JOIN matriz_colunas c ON c.coluna_id = m.coluna_id"""
        params = ()
        if artigo_ids is not None:
            marcas = ", ".join("?" for _ in artigo_ids)
            sql += f" WHERE m.artigo_id IN ({marcas})"
            params = tuple(artigo_ids)
        sql += " ORDER BY m.artigo_id, c.ordem, m.coluna_id"
        return [self._formatar_celula_matriz(r) for r in self.conn.execute(sql, params).fetchall()]

    def revisar_celula_matriz(self, celula_id, acao, valor, revisor):
        """Aplica revisão humana a uma célula da matriz e registra histórico."""
        em_transacao = self.conn.in_transaction
        if not em_transacao:
            self.conn.execute("BEGIN IMMEDIATE")
        try:
            row = self.conn.execute("SELECT * FROM matriz_celulas WHERE celula_id = ?", (celula_id,)).fetchone()
            if row is None:
                raise ValueError("Célula inexistente.")
            atual = self._formatar_celula_matriz(row)
            nova, erros = DM.aplicar_revisao(atual, acao, valor)
            if erros:
                if not em_transacao:
                    self.conn.rollback()
                return None, erros
            quando = agora()
            anterior_json = json.dumps({"valor": atual["valor"], "estado": atual["estado"]}, ensure_ascii=False)
            posterior_json = json.dumps({"valor": nova["valor"], "estado": nova["estado"]}, ensure_ascii=False)
            self.conn.execute(
                "UPDATE matriz_celulas SET valor=?, estado=?, revisor=?, atualizado_em=? WHERE celula_id=?",
                (nova["valor"], nova["estado"], revisor, quando, celula_id))
            self._inserir("matriz_revisoes", celula_id=celula_id, revisor=revisor, acao=acao,
                          anterior_json=anterior_json, posterior_json=posterior_json, criado_em=quando)
            nova_row = self.conn.execute("SELECT * FROM matriz_celulas WHERE celula_id = ?", (celula_id,)).fetchone()
            if not em_transacao:
                self.conn.commit()
            return self._formatar_celula_matriz(nova_row), []
        except BaseException:
            if not em_transacao:
                self.conn.rollback()
            raise

    def historico_celula_matriz(self, celula_id):
        """Devolve o histórico de revisões de uma célula em ordem cronológica."""
        rows = self.conn.execute(
            """SELECT revisao_id, acao, revisor, anterior_json, posterior_json, criado_em
               FROM matriz_revisoes WHERE celula_id = ? ORDER BY revisao_id""",
            (celula_id,)).fetchall()
        return [
            {
                "revisao_id": r["revisao_id"],
                "acao": r["acao"],
                "revisor": r["revisor"],
                "anterior": json.loads(r["anterior_json"]),
                "posterior": json.loads(r["posterior_json"]),
                "criado_em": r["criado_em"],
            }
            for r in rows
        ]

    @staticmethod
    def _validar_limite_positivo(limite):
        validar_limite_positivo(limite)

    def artigos_sem_documento(self, limite=None, ids=None):
        """Artigos sem documento gravado, ordenados por `artigo_id`."""
        self._validar_limite_positivo(limite)
        params = ()
        if ids is not None:
            ids_unicos = list(dict.fromkeys(ids))
            if not ids_unicos:
                return []
            marcas = ", ".join("?" for _ in ids_unicos)
            sql = (f"SELECT a.artigo_id, a.titulo, a.link FROM artigos a "
                   f"WHERE a.artigo_id IN ({marcas}) AND NOT EXISTS "
                   f"(SELECT 1 FROM artigo_documentos d WHERE d.artigo_id = a.artigo_id) ORDER BY a.artigo_id")
            params = tuple(ids_unicos)
        else:
            sql = ("SELECT a.artigo_id, a.titulo, a.link FROM artigos a "
                   "WHERE NOT EXISTS (SELECT 1 FROM artigo_documentos d WHERE d.artigo_id = a.artigo_id) ORDER BY a.artigo_id")
        if limite is not None:
            sql += " LIMIT ?"
            params = params + (limite,)
        return [dict(r) for r in self.conn.execute(sql, params).fetchall()]

    def artigos_com_documento(self, limite=None, ids=None):
        """IDs dos artigos que possuem pelo menos um documento, em ordem crescente."""
        self._validar_limite_positivo(limite)
        params = ()
        if ids is not None:
            ids_unicos = list(dict.fromkeys(ids))
            if not ids_unicos:
                return []
            marcas = ", ".join("?" for _ in ids_unicos)
            sql = f"SELECT DISTINCT artigo_id FROM artigo_documentos WHERE artigo_id IN ({marcas}) ORDER BY artigo_id"
            params = tuple(ids_unicos)
        else:
            sql = "SELECT DISTINCT artigo_id FROM artigo_documentos ORDER BY artigo_id"
        if limite is not None:
            sql += " LIMIT ?"
            params = params + (limite,)
        return [r["artigo_id"] for r in self.conn.execute(sql, params).fetchall()]

    def triagem_da_matriz(self, ids):
        """Tipo de fonte e exclusão pelo modelo da última triagem válida com tipo para cada artigo."""
        return triagem_da_matriz_em(self.conn, ids)

    def artigos_da_matriz(self, limite=None, ids=None, refazer=False):
        """IDs em ordem crescente dos artigos com documento admitidos na matriz e com coluna pendente."""
        self._validar_limite_positivo(limite)
        candidatos = self.artigos_com_documento(ids=ids)
        if not candidatos:
            return []
        cols_ativas = [c["coluna_id"] for c in self.colunas_matriz()]
        situacoes = situacao_na_matriz_em(self.conn, candidatos)
        docs_atuais = {}
        cels_atuais = {}
        if cols_ativas:
            for i in range(0, len(candidatos), 500):
                lote = candidatos[i:i + 500]
                marcas = ", ".join("?" for _ in lote)
                for r in self.conn.execute(
                    f"SELECT artigo_id, MAX(documento_id) AS documento_id FROM artigo_documentos "
                    f"WHERE artigo_id IN ({marcas}) GROUP BY artigo_id",
                    tuple(lote),
                ).fetchall():
                    docs_atuais[r["artigo_id"]] = r["documento_id"]
                for r in self.conn.execute(
                    f"SELECT artigo_id, coluna_id, documento_id, estado FROM matriz_celulas "
                    f"WHERE artigo_id IN ({marcas})",
                    tuple(lote),
                ).fetchall():
                    cels_atuais.setdefault(r["artigo_id"], {})[r["coluna_id"]] = (r["documento_id"], r["estado"])

        def _tem_pendente(aid):
            if not cols_ativas:
                return True
            por_col = cels_atuais.get(aid, {})
            doc_atual = docs_atuais.get(aid)
            for cid_col in cols_ativas:
                cel = por_col.get(cid_col)
                if cel is None:
                    return True
                doc_cel, estado = cel
                if estado in ("revisada", "rejeitada"):
                    continue
                if refazer or doc_cel != doc_atual:
                    return True
            return False

        admitidos = []
        for aid in candidatos:
            if situacoes[aid] is not None or not _tem_pendente(aid):
                continue
            admitidos.append(aid)
            if limite is not None and len(admitidos) >= limite:
                break
        return admitidos

    def artigos_para_buscar_documento(self, limite=None, ids=None, repetir=False):
        """Artigos sem documento que possuem tipo de fonte, não excluídos pelo modelo e ainda não tentados."""
        return artigos_para_buscar_documento_em(self.conn, limite=limite, ids=ids, repetir=repetir)

    def artigos_para_metadados(self, limite=None, ids=None):
        """Artigos admitidos na matriz que ainda não possuem metadados em `artigo_metadados`."""
        self._validar_limite_positivo(limite)
        if ids is not None:
            ids_unicos = list(dict.fromkeys(ids))
            if not ids_unicos:
                return []
            marcas = ", ".join("?" for _ in ids_unicos)
            sql = (
                f"SELECT a.artigo_id, a.titulo, a.ano FROM artigos a "
                f"WHERE a.artigo_id IN ({marcas}) AND NOT EXISTS "
                f"(SELECT 1 FROM artigo_metadados m WHERE m.artigo_id = a.artigo_id) ORDER BY a.artigo_id"
            )
            candidatos = [dict(r) for r in self.conn.execute(sql, tuple(ids_unicos)).fetchall()]
        else:
            sql = (
                "SELECT a.artigo_id, a.titulo, a.ano FROM artigos a "
                "WHERE NOT EXISTS (SELECT 1 FROM artigo_metadados m WHERE m.artigo_id = a.artigo_id) "
                "ORDER BY a.artigo_id"
            )
            candidatos = [dict(r) for r in self.conn.execute(sql).fetchall()]
        if not candidatos:
            return []
        triagens = self.triagem_da_matriz([a["artigo_id"] for a in candidatos])
        selecionados = [
            a for a in candidatos
            if triagens[a["artigo_id"]]["tipo_fonte"] is not None
            and not triagens[a["artigo_id"]]["excluido_pelo_modelo"]
            and not triagens[a["artigo_id"]]["excluido_por_pessoa"]
        ]
        return selecionados[:limite] if limite is not None else selecionados

    def artigos_para_embeddings(self, limite=None, ids=None) -> list[dict]:
        """Lista todos os artigos (sem filtro da matriz), ordenados por `artigo_id`, com o resumo bruto preferencial."""
        self._validar_limite_positivo(limite)
        if ids is not None:
            ids_unicos = list(dict.fromkeys(ids))
            if not ids_unicos:
                return []
            marcas = ", ".join("?" for _ in ids_unicos)
            artigos = self.conn.execute(
                f"SELECT artigo_id, titulo, snippet FROM artigos WHERE artigo_id IN ({marcas}) ORDER BY artigo_id",
                tuple(ids_unicos),
            ).fetchall()
        else:
            artigos = self.conn.execute(
                "SELECT artigo_id, titulo, snippet FROM artigos ORDER BY artigo_id"
            ).fetchall()
        if limite is not None:
            artigos = artigos[:limite]
        if not artigos:
            return []
        artigo_ids = [a["artigo_id"] for a in artigos]
        marcas = ", ".join("?" for _ in artigo_ids)
        meta_rows = self.conn.execute(
            f"SELECT artigo_id, fonte, resumo FROM artigo_metadados WHERE artigo_id IN ({marcas})",
            tuple(artigo_ids),
        ).fetchall()
        resumos = resumo_por_artigo((r["artigo_id"], r["fonte"], r["resumo"]) for r in meta_rows)
        return [
            {
                "artigo_id": a["artigo_id"],
                "titulo": a["titulo"],
                "snippet": a["snippet"],
                "resumo": resumos.get(a["artigo_id"]),
            }
            for a in artigos
        ]

    def ultima_tentativa_documento(self, ids):
        """Última tentativa registrada em `chamadas` (`matriz_documento`) para cada artigo de `ids`."""
        return ultima_tentativa_documento_em(self.conn, ids)

    def criar_pedido_execucao_paga(
        self,
        *,
        usuario_id,
        login,
        banco,
        argumentos,
        estimativa_usd,
        codigo,
        codigo_sal,
        agora,
        versao_cadastro=None,
    ) -> int:
        """Cria um pedido de execução paga em estado `aguardando_codigo` e grava seu histórico inicial."""
        if banco != "vies":
            raise ValueError(execucao_paga.M_BANCO)
        dt_agora = autenticacao.ler_instante(agora)
        if dt_agora is None:
            raise ValueError("agora precisa ter fuso horário")
        if not _id_inteiro_valido(usuario_id):
            raise ValueError("usuario_id inválido")
        if not _texto_sql_valido(login):
            raise ValueError("login inválido")
        cmd_sha = execucao_paga.comando_sha256(argumentos)
        if not execucao_paga.valor_usd_valido(estimativa_usd):
            raise ValueError("estimativa_usd inválida")
        if not isinstance(codigo, str) or execucao_paga.normalizar_codigo(codigo) != codigo:
            raise ValueError("codigo inválido")
        if not isinstance(codigo_sal, str) or re.fullmatch(r"[0-9a-f]{32}", codigo_sal) is None:
            raise ValueError("codigo_sal inválido")
        if versao_cadastro is not None and (
            not isinstance(versao_cadastro, str) or re.fullmatch(r"[0-9a-f]{12}", versao_cadastro) is None
        ):
            raise ValueError("versao_cadastro inválida")

        argumentos_json = json.dumps(argumentos, ensure_ascii=False, separators=(",", ":"))
        codigo_sha = execucao_paga.sha256_codigo(codigo, codigo_sal)
        expira_em = (dt_agora + timedelta(minutes=execucao_paga.MINUTOS_VALIDADE_CODIGO)).isoformat()

        try:
            if not self.conn.in_transaction:
                self.conn.execute("BEGIN IMMEDIATE")
            cursor = self.conn.execute(
                "INSERT INTO pedidos_execucao_paga "
                "(usuario_id, login, banco, argumentos_json, comando_sha256, estimativa_usd, "
                "estado, codigo_sal, codigo_sha256, expira_em, tentativas, criado_em, versao_cadastro) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    usuario_id,
                    login,
                    banco,
                    argumentos_json,
                    cmd_sha,
                    estimativa_usd,
                    "aguardando_codigo",
                    codigo_sal,
                    codigo_sha,
                    expira_em,
                    0,
                    agora,
                    versao_cadastro,
                ),
            )
            pedido_id = cursor.lastrowid
            self.conn.execute(
                "INSERT INTO historico_pedidos_execucao_paga "
                "(pedido_id, quando, de_estado, para_estado, detalhe) "
                "VALUES (?, ?, ?, ?, ?)",
                (pedido_id, agora, None, "aguardando_codigo", None),
            )
            self.conn.commit()
            return pedido_id
        except BaseException:
            self.conn.rollback()
            raise

    def pedido_execucao_paga(self, pedido_id) -> dict | None:
        """Retorna o pedido de execução paga pelo identificador, ou None."""
        if not _id_inteiro_valido(pedido_id):
            return None
        row = self.conn.execute(
            "SELECT pedido_id, usuario_id, login, banco, argumentos_json, comando_sha256, estimativa_usd, "
            "estado, codigo_sal, codigo_sha256, expira_em, tentativas, criado_em, confirmado_em, "
            "run_id, custo_real_usd, terminado_em "
            "FROM pedidos_execucao_paga WHERE pedido_id = ?",
            (pedido_id,),
        ).fetchone()
        if row is None:
            return None
        return {
            "pedido_id": row[0],
            "usuario_id": row[1],
            "login": row[2],
            "banco": row[3],
            "argumentos_json": row[4],
            "comando_sha256": row[5],
            "estimativa_usd": row[6],
            "estado": row[7],
            "codigo_sal": row[8],
            "codigo_sha256": row[9],
            "expira_em": row[10],
            "tentativas": row[11],
            "criado_em": row[12],
            "confirmado_em": row[13],
            "run_id": row[14],
            "custo_real_usd": row[15],
            "terminado_em": row[16],
        }

    def historico_pedido_execucao_paga(self, pedido_id) -> list[dict]:
        """Retorna o histórico de transições de um pedido em ordem de gravação."""
        if not _id_inteiro_valido(pedido_id):
            return []
        rows = self.conn.execute(
            "SELECT quando, de_estado, para_estado, detalhe "
            "FROM historico_pedidos_execucao_paga WHERE pedido_id = ? ORDER BY id",
            (pedido_id,),
        ).fetchall()
        return [
            {
                "quando": r[0],
                "de_estado": r[1],
                "para_estado": r[2],
                "detalhe": r[3],
            }
            for r in rows
        ]

    def uso_mensal_execucao_paga(self, *, banco, usuario_id, agora) -> dict:
        """Calcula o uso mensal (no fuso de Brasília, UTC-3) da pessoa e da pesquisa em dólares."""
        dt_agora = _validar_banco_e_agora_instante(banco, agora)
        if not _id_inteiro_valido(usuario_id):
            raise ValueError("usuario_id inválido")

        inicio, fim = execucao_paga.limites_do_mes(dt_agora)
        estados_reserva = execucao_paga.ESTADOS_COM_RESERVA
        estados_terminados = execucao_paga.ESTADOS_TERMINADOS

        rows_pessoa = self.conn.execute(
            "SELECT estado, estimativa_usd, custo_real_usd "
            "FROM pedidos_execucao_paga "
            "WHERE banco = ? AND usuario_id = ? AND confirmado_em >= ? AND confirmado_em < ?",
            (banco, usuario_id, inicio, fim),
        ).fetchall()

        valores_pessoa = []
        for estado, estimativa, custo_real in rows_pessoa:
            if estado in estados_reserva:
                valores_pessoa.append(estimativa)
            elif estado in estados_terminados:
                if not execucao_paga.valor_usd_valido(estimativa):
                    raise ValueError("valor de custo inválido no banco")
                valores_pessoa.append(estimativa if custo_real is None else custo_real)

        rows_chamadas = self.conn.execute(
            "SELECT custo_usd FROM chamadas "
            "WHERE custo_usd IS NOT NULL AND requisitado_em >= ? AND requisitado_em < ?",
            (inicio, fim),
        ).fetchall()
        marcas_reserva = ", ".join("?" for _ in estados_reserva)
        rows_reservas = self.conn.execute(
            f"SELECT estimativa_usd FROM pedidos_execucao_paga "
            f"WHERE banco = ? AND estado IN ({marcas_reserva}) AND confirmado_em >= ? AND confirmado_em < ?",
            (banco, *estados_reserva, inicio, fim),
        ).fetchall()

        total_pessoa = _somar_custos_banco(valores_pessoa)
        total_pesquisa = _somar_custos_banco(
            [r[0] for r in rows_chamadas] + [r[0] for r in rows_reservas]
        )
        return {
            "usuario_usd": float(total_pessoa),
            "pesquisa_usd": float(total_pesquisa),
        }

    def _gravar_historico_pedido(self, pedido_id: int, quando: str, de_estado: str | None, para_estado: str, detalhe: str | None) -> None:
        self.conn.execute(
            "INSERT INTO historico_pedidos_execucao_paga "
            "(pedido_id, quando, de_estado, para_estado, detalhe) "
            "VALUES (?, ?, ?, ?, ?)",
            (pedido_id, quando, de_estado, para_estado, detalhe),
        )

    def confirmar_pedido_execucao_paga(
        self,
        *,
        pedido_id,
        usuario_id,
        digitado,
        agora,
        chave_geral,
        estado_concessao,
        teto_execucao_usd,
        limite_mensal_usuario_usd,
        teto_mensal_global_usd,
    ) -> dict:
        """Confirma um pedido pelo código sob trava de gravação, reavaliando concessão, tetos e concorrência."""
        dt_agora = autenticacao.ler_instante(agora)
        if dt_agora is None:
            raise ValueError("agora precisa ter fuso horário")
        if not _id_inteiro_valido(pedido_id) or not _id_inteiro_valido(usuario_id):
            return {"resultado": "indisponivel", "motivos": (execucao_paga.MENSAGENS_CODIGO["indisponivel"],)}

        try:
            if not self.conn.in_transaction:
                self.conn.execute("BEGIN IMMEDIATE")

            pedido = self.pedido_execucao_paga(pedido_id)
            if pedido is None or pedido["usuario_id"] != usuario_id or pedido["banco"] != "vies":
                self.conn.commit()
                return {"resultado": "indisponivel", "motivos": (execucao_paga.MENSAGENS_CODIGO["indisponivel"],)}

            status = execucao_paga.verificar_codigo(pedido, digitado, dt_agora)
            if status == "invalido":
                novas_tentativas = pedido["tentativas"] + 1
                self.conn.execute(
                    "UPDATE pedidos_execucao_paga SET tentativas = ? WHERE pedido_id = ?",
                    (novas_tentativas, pedido_id),
                )
                self._gravar_historico_pedido(
                    pedido_id,
                    agora,
                    "aguardando_codigo",
                    "aguardando_codigo",
                    f"código incorreto (tentativa {novas_tentativas})",
                )
                self.conn.commit()
                return {"resultado": "invalido", "motivos": (execucao_paga.MENSAGENS_CODIGO["invalido"],)}

            if status == "expirado":
                if pedido["estado"] == "aguardando_codigo":
                    self.conn.execute(
                        "UPDATE pedidos_execucao_paga SET estado = 'expirado' WHERE pedido_id = ?",
                        (pedido_id,),
                    )
                    self._gravar_historico_pedido(pedido_id, agora, "aguardando_codigo", "expirado", None)
                self.conn.commit()
                return {"resultado": "expirado", "motivos": (execucao_paga.MENSAGENS_CODIGO["expirado"],)}

            if status in ("tentativas_esgotadas", "indisponivel"):
                self.conn.commit()
                return {"resultado": status, "motivos": (execucao_paga.MENSAGENS_CODIGO[status],)}

            row_versao = self.conn.execute(
                "SELECT versao_cadastro FROM pedidos_execucao_paga WHERE pedido_id = ?",
                (pedido_id,),
            ).fetchone()
            versao_previa = row_versao["versao_cadastro"] if row_versao is not None else None
            if versao_previa is not None and self.versao_cadastro() != versao_previa:
                self.conn.execute(
                    "UPDATE pedidos_execucao_paga SET estado = 'recusado' WHERE pedido_id = ?",
                    (pedido_id,),
                )
                self._gravar_historico_pedido(
                    pedido_id, agora, "aguardando_codigo", "recusado", execucao_paga.M_CADASTRO_MUDOU
                )
                self.conn.commit()
                return {"resultado": "recusado", "motivos": (execucao_paga.M_CADASTRO_MUDOU,)}

            uso = self.uso_mensal_execucao_paga(banco="vies", usuario_id=usuario_id, agora=agora)
            em_andamento = self.execucao_paga_em_andamento(banco="vies", exceto_pedido_id=pedido_id)
            av = execucao_paga.avaliar_pedido(
                chave_geral=chave_geral,
                banco="vies",
                estado=estado_concessao,
                estimativa_usd=pedido["estimativa_usd"],
                teto_execucao_usd=teto_execucao_usd,
                limite_mensal_usuario_usd=limite_mensal_usuario_usd,
                teto_mensal_global_usd=teto_mensal_global_usd,
                usado_mes_usuario_usd=uso["usuario_usd"],
                usado_mes_global_usd=uso["pesquisa_usd"],
                execucao_em_andamento=em_andamento,
            )
            if av.permitido:
                confirmado_em = dt_agora.astimezone(timezone.utc).isoformat(timespec="seconds")
                self.conn.execute(
                    "UPDATE pedidos_execucao_paga SET estado = 'confirmado', confirmado_em = ? WHERE pedido_id = ?",
                    (confirmado_em, pedido_id),
                )
                self._gravar_historico_pedido(pedido_id, agora, "aguardando_codigo", "confirmado", None)
                self.conn.commit()
                return {"resultado": "confirmado", "motivos": ()}

            self.conn.execute(
                "UPDATE pedidos_execucao_paga SET estado = 'recusado' WHERE pedido_id = ?",
                (pedido_id,),
            )
            self._gravar_historico_pedido(
                pedido_id, agora, "aguardando_codigo", "recusado", " ".join(av.motivos)
            )
            self.conn.commit()
            return {"resultado": "recusado", "motivos": av.motivos}
        except BaseException:
            self.conn.rollback()
            raise

    def _pedidos_contados_do_mes(self, banco: str, inicio: str, fim: str, usuario_id: int | None = None):
        estados_contados = execucao_paga.ESTADOS_COM_RESERVA + execucao_paga.ESTADOS_TERMINADOS
        marcas = ", ".join("?" for _ in estados_contados)
        sql = (
            "SELECT pedido_id, usuario_id, login, estado, estimativa_usd, custo_real_usd, confirmado_em, terminado_em "
            "FROM pedidos_execucao_paga "
            f"WHERE banco = ? AND estado IN ({marcas}) AND confirmado_em >= ? AND confirmado_em < ?"
        )
        params: list = [banco, *estados_contados, inicio, fim]
        if usuario_id is not None:
            sql += " AND usuario_id = ?"
            params.append(usuario_id)
        sql += " ORDER BY confirmado_em DESC, pedido_id DESC"
        rows = self.conn.execute(sql, tuple(params)).fetchall()
        for r in rows:
            if not execucao_paga.valor_usd_valido(r[4]):
                raise ValueError("valor de custo inválido no banco")
            if r[5] is not None and not execucao_paga.valor_usd_valido(r[5]):
                raise ValueError("valor de custo inválido no banco")
        return rows

    def resumo_mensal_execucao_paga(self, *, banco, agora) -> list[dict]:
        """Resumo mensal de custos das execuções pagas por pessoa, ordenado por login e usuario_id."""
        dt_agora = _validar_banco_e_agora_instante(banco, agora)
        inicio, fim = execucao_paga.limites_do_mes(dt_agora)
        rows = self._pedidos_contados_do_mes(banco, inicio, fim)

        por_pessoa: dict[int, dict] = {}
        for pedido_id, uid, login, estado, estimativa, custo_real, _, _ in rows:
            item = por_pessoa.get(uid)
            if item is None:
                item = {
                    "usuario_id": uid,
                    "login": login,
                    "pedidos": 0,
                    "valores_reservado": [],
                    "valores_real": [],
                    "sem_custo_real": 0,
                    "acima_da_estimativa": 0,
                }
                por_pessoa[uid] = item
            item["pedidos"] += 1
            if estado in execucao_paga.ESTADOS_COM_RESERVA:
                item["valores_reservado"].append(estimativa)
            else:
                if custo_real is None:
                    item["sem_custo_real"] += 1
                else:
                    item["valores_real"].append(custo_real)
                    if Decimal(str(custo_real)) > Decimal(str(estimativa)):
                        item["acima_da_estimativa"] += 1

        saida = []
        for item in por_pessoa.values():
            reservado = _somar_custos_banco(item["valores_reservado"])
            real = _somar_custos_banco(item["valores_real"])
            saida.append({
                "usuario_id": item["usuario_id"],
                "login": item["login"],
                "pedidos": item["pedidos"],
                "reservado_usd": float(reservado),
                "real_usd": float(real),
                "sem_custo_real": item["sem_custo_real"],
                "acima_da_estimativa": item["acima_da_estimativa"],
            })
        saida.sort(key=lambda x: (x["login"], x["usuario_id"]))
        return saida

    def pedidos_do_mes_execucao_paga(self, *, banco, agora, usuario_id=None) -> list[dict]:
        """Lista os pedidos de execução paga confirmados no mês em ordem decrescente de confirmação."""
        dt_agora = _validar_banco_e_agora_instante(banco, agora)
        if usuario_id is not None and not _id_inteiro_valido(usuario_id):
            raise ValueError("usuario_id inválido")
        inicio, fim = execucao_paga.limites_do_mes(dt_agora)
        rows = self._pedidos_contados_do_mes(banco, inicio, fim, usuario_id=usuario_id)
        return [
            {
                "pedido_id": r[0],
                "usuario_id": r[1],
                "login": r[2],
                "estado": r[3],
                "estimativa_usd": r[4],
                "custo_real_usd": r[5],
                "confirmado_em": r[6],
                "terminado_em": r[7],
                "acima_da_estimativa": (
                    r[3] in execucao_paga.ESTADOS_TERMINADOS
                    and r[5] is not None
                    and Decimal(str(r[5])) > Decimal(str(r[4]))
                ),
            }
            for r in rows
        ]

    def iniciar_pedido_execucao_paga(self, *, pedido_id, agora, chave_geral) -> dict:
        """Passa um pedido confirmado para `em_execucao` uma única vez, conferindo chave geral e comando."""
        if autenticacao.ler_instante(agora) is None:
            raise ValueError("agora precisa ter fuso horário")
        if not _id_inteiro_valido(pedido_id):
            return {"resultado": "indisponivel"}

        try:
            if not self.conn.in_transaction:
                self.conn.execute("BEGIN IMMEDIATE")

            pedido = self.pedido_execucao_paga(pedido_id)
            if pedido is None or pedido["banco"] != "vies" or pedido["estado"] != "confirmado":
                self.conn.rollback()
                return {"resultado": "indisponivel"}

            if chave_geral is not True:
                self.conn.execute(
                    "UPDATE pedidos_execucao_paga SET estado = 'falhou', terminado_em = ? WHERE pedido_id = ?",
                    (agora, pedido_id),
                )
                self._gravar_historico_pedido(pedido_id, agora, "confirmado", "falhou", execucao_paga.M_DESLIGADO)
                self.conn.commit()
                return {"resultado": "recusado", "motivo": execucao_paga.M_DESLIGADO}

            bruto = pedido["argumentos_json"]
            lista = None
            valido = False
            if isinstance(bruto, str):
                try:
                    lista = json.loads(bruto)
                except ValueError:
                    lista = None
                if isinstance(lista, list) and lista and all(isinstance(x, str) for x in lista):
                    try:
                        sha = execucao_paga.comando_sha256(lista)
                    except ValueError:
                        sha = None
                    valido = sha == pedido["comando_sha256"]

            if not valido:
                self.conn.execute(
                    "UPDATE pedidos_execucao_paga SET estado = 'falhou', terminado_em = ? WHERE pedido_id = ?",
                    (agora, pedido_id),
                )
                self._gravar_historico_pedido(pedido_id, agora, "confirmado", "falhou", execucao_paga.M_COMANDO_ALTERADO)
                self.conn.commit()
                return {"resultado": "recusado", "motivo": execucao_paga.M_COMANDO_ALTERADO}

            self.conn.execute(
                "UPDATE pedidos_execucao_paga SET estado = 'em_execucao' WHERE pedido_id = ?",
                (pedido_id,),
            )
            self._gravar_historico_pedido(pedido_id, agora, "confirmado", "em_execucao", None)
            self.conn.commit()
            return {"resultado": "iniciado", "argumentos": lista}
        except BaseException:
            self.conn.rollback()
            raise

    def vincular_run_pedido_execucao_paga(self, *, pedido_id, run_id) -> None:
        """Associa `run_id` ao pedido em execução (uma única vez)."""
        if not _id_inteiro_valido(pedido_id):
            raise ValueError("pedido_id inválido")
        if not _texto_sql_valido(run_id):
            raise ValueError("run_id inválido")

        try:
            if not self.conn.in_transaction:
                self.conn.execute("BEGIN IMMEDIATE")
            cur = self.conn.execute(
                "UPDATE pedidos_execucao_paga SET run_id = ? "
                "WHERE pedido_id = ? AND estado = 'em_execucao' AND run_id IS NULL",
                (run_id, pedido_id),
            )
            if cur.rowcount != 1:
                self.conn.rollback()
                raise ValueError("O pedido não está em execução ou já tem uma execução ligada.")
            self.conn.commit()
        except BaseException:
            self.conn.rollback()
            raise

    def terminar_pedido_execucao_paga(self, *, pedido_id, sucesso, detalhe, agora) -> bool:
        """Encerra um pedido em execução com `concluido` ou `falhou` e registra o custo real."""
        if autenticacao.ler_instante(agora) is None:
            raise ValueError("agora precisa ter fuso horário")
        if type(sucesso) is not bool:
            raise ValueError("sucesso precisa ser booleano")
        if detalhe is not None and not isinstance(detalhe, str):
            raise ValueError("detalhe inválido")
        if not _id_inteiro_valido(pedido_id):
            return False

        try:
            if not self.conn.in_transaction:
                self.conn.execute("BEGIN IMMEDIATE")

            pedido = self.pedido_execucao_paga(pedido_id)
            if pedido is None or pedido["estado"] != "em_execucao":
                self.conn.rollback()
                return False

            run_id = pedido["run_id"]
            detalhe_final = detalhe
            if run_id is None:
                custo_real_usd = None
            else:
                linhas = self.conn.execute(
                    "SELECT custo_usd FROM chamadas WHERE run_id = ? AND custo_usd IS NOT NULL",
                    (run_id,),
                ).fetchall()
                try:
                    custo_real_usd = float(_somar_custos_banco(l[0] for l in linhas))
                except ValueError:
                    custo_real_usd = None
                    detalhe_final = (
                        execucao_paga.M_CUSTO_ILEGIVEL
                        if detalhe is None
                        else f"{detalhe} {execucao_paga.M_CUSTO_ILEGIVEL}"
                    )

            novo_estado = "concluido" if sucesso else "falhou"
            self.conn.execute(
                "UPDATE pedidos_execucao_paga SET estado = ?, terminado_em = ?, custo_real_usd = ? WHERE pedido_id = ?",
                (novo_estado, agora, custo_real_usd, pedido_id),
            )
            self._gravar_historico_pedido(pedido_id, agora, "em_execucao", novo_estado, detalhe_final)
            self.conn.commit()
            return True
        except BaseException:
            self.conn.rollback()
            raise

    def status_execucao(self, run_id) -> str | None:
        """Retorna `execucoes.status` para `run_id`, ou `None` se ausente ou inválido."""
        if not _texto_sql_valido(run_id):
            return None
        linha = self.conn.execute("SELECT status FROM execucoes WHERE run_id = ?", (run_id,)).fetchone()
        return linha[0] if linha is not None else None

    def execucao_paga_em_andamento(self, *, banco, exceto_pedido_id=None) -> bool:
        """Indica se há outro pedido com reserva ativa em `banco` (uma leitura, sem abrir transação)."""
        if banco != "vies":
            raise ValueError(execucao_paga.M_BANCO)
        if exceto_pedido_id is not None and not _id_inteiro_valido(exceto_pedido_id):
            raise ValueError("exceto_pedido_id inválido")
        estados = execucao_paga.ESTADOS_COM_RESERVA
        marcas = ", ".join("?" for _ in estados)
        if exceto_pedido_id is None:
            sql = f"SELECT 1 FROM pedidos_execucao_paga WHERE banco = 'vies' AND estado IN ({marcas}) LIMIT 1"
            params = estados
        else:
            sql = (
                f"SELECT 1 FROM pedidos_execucao_paga "
                f"WHERE pedido_id != ? AND banco = 'vies' AND estado IN ({marcas}) LIMIT 1"
            )
            params = (exceto_pedido_id, *estados)
        return self.conn.execute(sql, params).fetchone() is not None

    def falhar_pedido_confirmado_execucao_paga(self, *, pedido_id, detalhe, agora) -> bool:
        """Marca como `falhou` um pedido confirmado sem execução vinculada cujo disparo não começou."""
        if not _id_inteiro_valido(pedido_id):
            return False
        if autenticacao.ler_instante(agora) is None:
            raise ValueError("agora precisa ter fuso horário")
        if not _texto_sql_valido(detalhe):
            raise ValueError("detalhe inválido")

        try:
            if not self.conn.in_transaction:
                self.conn.execute("BEGIN IMMEDIATE")
            pedido = self.pedido_execucao_paga(pedido_id)
            if (
                pedido is None
                or pedido["banco"] != "vies"
                or pedido["estado"] != "confirmado"
                or pedido["run_id"] is not None
            ):
                self.conn.rollback()
                return False
            self.conn.execute(
                "UPDATE pedidos_execucao_paga SET estado = 'falhou', terminado_em = ? WHERE pedido_id = ?",
                (agora, pedido_id),
            )
            self._gravar_historico_pedido(pedido_id, agora, "confirmado", "falhou", detalhe)
            self.conn.commit()
            return True
        except BaseException:
            self.conn.rollback()
            raise

    def _ordenar_temporarios(self, linhas) -> dict[str, str]:
        prefixo = cadastro_termos.PREFIXO_TEMPORARIO_VIES
        pares = [(r["codigo"], r["texto"]) for r in linhas]
        pares.sort(
            key=lambda p: (
                0,
                int(p[0][len(prefixo):]),
            )
            if p[0].startswith(prefixo) and p[0][len(prefixo):].isdigit()
            else (1, p[0])
        )
        return dict(pares)

    def termos_temporarios(self) -> dict:
        """Retorna `{codigo: texto}` dos termos temporários ativos (não promovidos), ordenados pelo número após `LX`."""
        linhas = self.conn.execute("SELECT codigo, texto FROM termos_temporarios WHERE promovido_para IS NULL").fetchall()
        return self._ordenar_temporarios(linhas)

    def textos_dos_temporarios(self) -> dict[str, str]:
        """Retorna `{codigo: texto}` de todos os termos temporários, incluindo os promovidos."""
        linhas = self.conn.execute("SELECT codigo, texto FROM termos_temporarios").fetchall()
        return self._ordenar_temporarios(linhas)

    def registrar_termo_temporario(self, texto, run_id, agora) -> str:
        """Registra ou reutiliza um código `LX<n>` para `texto` usando `chave_igualdade` (ou o código promovido)."""
        chave = cadastro_termos.chave_igualdade(texto)
        try:
            if not self.conn.in_transaction:
                self.conn.execute("BEGIN IMMEDIATE")
            existente = self.conn.execute(
                "SELECT codigo, promovido_para FROM termos_temporarios WHERE chave = ?",
                (chave,),
            ).fetchone()
            if existente is not None:
                self.conn.commit()
                return existente["promovido_para"] or existente["codigo"]
            existentes = [
                r["codigo"]
                for r in self.conn.execute("SELECT codigo FROM termos_temporarios").fetchall()
            ]
            codigo = cadastro_termos.proximo_codigo_temporario(existentes)
            self.conn.execute(
                "INSERT INTO termos_temporarios (codigo, texto, chave, run_id, criado_em) VALUES (?, ?, ?, ?, ?)",
                (codigo, texto, chave, run_id, agora),
            )
            self.conn.commit()
            return codigo
        except BaseException:
            self.conn.rollback()
            raise

    def registrar_prompt_execucao(self, texto, versao_base, criado_por, agora) -> str:
        """Guarda um prompt alterado pelo sha256 do texto e devolve o sha. Quem já está guardado não muda; o texto não é
        validado aqui (a CLI valida antes com `dominio.prompt_execucao`)."""
        if not (isinstance(texto, str) and isinstance(versao_base, str) and versao_base
                and (criado_por is None or isinstance(criado_por, str)) and isinstance(agora, str)):
            raise ValueError("Parâmetros inválidos para registrar o prompt.")
        sha = PE.sha256_texto(texto)
        try:
            if not self.conn.in_transaction:
                self.conn.execute("BEGIN IMMEDIATE")
            existente = self.conn.execute("SELECT 1 FROM prompts_execucao WHERE sha256 = ?", (sha,)).fetchone()
            if existente is None:
                self.conn.execute(
                    "INSERT INTO prompts_execucao (sha256, texto, versao_base, criado_por, criado_em) VALUES (?, ?, ?, ?, ?)",
                    (sha, texto, versao_base, criado_por, agora),
                )
            self.conn.commit()
            return sha
        except BaseException:
            self.conn.rollback()
            raise

    def prompt_execucao(self, sha256) -> dict | None:
        """Retorna o prompt guardado com esse sha256, ou None (sha inválido nem vai ao banco)."""
        if not PE.sha256_valido(sha256):
            return None
        linha = self.conn.execute(
            "SELECT sha256, texto, versao_base, criado_por, criado_em FROM prompts_execucao WHERE sha256 = ?", (sha256,),
        ).fetchone()
        return dict(linha) if linha is not None else None

    def garantir_cadastro(self, conjuntos, agora) -> bool:
        """Carrega os conjuntos iniciais no cadastro de termos se ele ainda estiver vazio."""
        try:
            if not self.conn.in_transaction:
                self.conn.execute("BEGIN IMMEDIATE")
            if (
                self.conn.execute("SELECT 1 FROM termos_cadastro LIMIT 1").fetchone() is not None
                or self.conn.execute("SELECT 1 FROM conjuntos_termos LIMIT 1").fetchone() is not None
            ):
                self.conn.commit()
                return False

            if not isinstance(conjuntos, dict) or not conjuntos:
                raise cadastro_termos.ErroCadastroTermos("A carga inicial precisa de ao menos um conjunto.")

            codigos_vistos: set[str] = set()
            chaves_vistas: set[str] = set()
            conjuntos_lidos: list[tuple[str, list[tuple[str, str, str, str, str]]]] = []
            for nome, termos in conjuntos.items():
                if not isinstance(nome, str) or len(nome) != 1 or not ("A" <= nome <= "Z") or nome == "X":
                    raise cadastro_termos.ErroCadastroTermos(f"Conjunto inválido na carga inicial: {nome}.")
                termos_lista = list(termos)
                if not termos_lista:
                    raise cadastro_termos.ErroCadastroTermos(f"A carga inicial precisa de ao menos um termo no conjunto {nome}.")
                prefixo = cadastro_termos.prefixo_do_conjunto(nome)
                padrao = re.compile(re.escape(prefixo) + r"[1-9][0-9]{0,8}")
                itens_validados: list[tuple[str, str, str, str, str]] = []
                for termo in termos_lista:
                    texto = cadastro_termos.limpar_texto_termo(termo.query, ())
                    if not isinstance(termo.id, str) or not padrao.fullmatch(termo.id):
                        raise cadastro_termos.ErroCadastroTermos(f"Código fora do conjunto na carga inicial: {termo.id}.")
                    if termo.id in codigos_vistos:
                        raise cadastro_termos.ErroCadastroTermos(f"Código repetido na carga inicial: {termo.id}.")
                    chave = cadastro_termos.chave_igualdade(texto)
                    if chave in chaves_vistas:
                        raise cadastro_termos.ErroCadastroTermos(f"Termo repetido na carga inicial: {termo.id}.")
                    codigos_vistos.add(termo.id)
                    chaves_vistas.add(chave)
                    itens_validados.append((termo.id, texto, chave, termo.idioma, termo.grupo))
                conjuntos_lidos.append((nome, itens_validados))

            descricao = "Conjunto carregado de config/consultas.py"
            for nome, _ in conjuntos_lidos:
                self.conn.execute(
                    "INSERT INTO conjuntos_termos (nome, descricao, criado_em) VALUES (?, ?, ?)",
                    (nome, descricao, agora),
                )
            for nome, itens_validados in conjuntos_lidos:
                for codigo, texto, chave, idioma, grupo in itens_validados:
                    self.conn.execute(
                        "INSERT INTO termos_cadastro (codigo, texto, chave, idioma, grupo, conjunto, criado_em) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?)",
                        (codigo, texto, chave, idioma, grupo, nome, agora),
                    )
            for nome, _ in conjuntos_lidos:
                self.conn.execute(
                    "INSERT INTO historico_termos (alvo, codigo, acao, texto_antes, texto_depois, usuario, em) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?)",
                    ("conjunto", nome, "carga", None, descricao, "sistema", agora),
                )
            for _, itens_validados in conjuntos_lidos:
                for codigo, texto, _, _, _ in itens_validados:
                    self.conn.execute(
                        "INSERT INTO historico_termos (alvo, codigo, acao, texto_antes, texto_depois, usuario, em) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?)",
                        ("termo", codigo, "carga", None, texto, "sistema", agora),
                    )
            self.conn.commit()
            return True
        except BaseException:
            self.conn.rollback()
            raise

    def cadastro_termos(self) -> tuple[list[cadastro_termos.TermoCadastro], list[cadastro_termos.ConjuntoCadastro]]:
        """Retorna os termos (ordenados por conjunto e número) e os conjuntos do cadastro."""
        linhas_conjuntos = self.conn.execute(
            "SELECT nome, descricao, arquivado FROM conjuntos_termos ORDER BY nome"
        ).fetchall()
        linhas_termos = self.conn.execute(
            "SELECT codigo, texto, idioma, grupo, conjunto, pai, variante, arquivado FROM termos_cadastro"
        ).fetchall()
        return cadastro_termos.cadastro_de_linhas(linhas_termos, linhas_conjuntos)

    def versao_cadastro(self) -> str:
        """Retorna a versão canônica do cadastro atual."""
        return cadastro_termos.versao_cadastro(*self.cadastro_termos())

    def registrar_consultas_da_execucao(self, run_id, itens) -> None:
        """Grava a lista ordenada `(codigo, texto)` de consultas usadas na execução `run_id`."""
        if isinstance(itens, (str, bytes)):
            raise ValueError("Consultas da execução inválidas.")
        try:
            lista = list(itens)
        except TypeError as exc:
            raise ValueError("Consultas da execução inválidas.") from exc
        if not lista:
            raise ValueError("Consultas da execução inválidas.")
        normalizados: list[tuple[str, str]] = []
        for item in lista:
            if not isinstance(item, (tuple, list)) or len(item) != 2:
                raise ValueError("Consultas da execução inválidas.")
            codigo, texto = item
            if not isinstance(codigo, str) or not isinstance(texto, str) or not codigo.strip() or not texto.strip():
                raise ValueError("Consultas da execução inválidas.")
            normalizados.append((codigo, texto))

        try:
            if not self.conn.in_transaction:
                self.conn.execute("BEGIN IMMEDIATE")
            existentes = [
                (r["codigo"], r["texto"])
                for r in self.conn.execute(
                    "SELECT codigo, texto FROM execucao_consultas WHERE run_id = ? ORDER BY ordem",
                    (run_id,),
                ).fetchall()
            ]
            if existentes:
                if existentes == normalizados:
                    self.conn.commit()
                    return
                raise ValueError("As consultas desta execução já foram gravadas com outro conteúdo.")
            for ordem, (codigo, texto) in enumerate(normalizados, 1):
                self.conn.execute(
                    "INSERT INTO execucao_consultas (run_id, ordem, codigo, texto) VALUES (?, ?, ?, ?)",
                    (run_id, ordem, codigo, texto),
                )
            self.conn.commit()
        except BaseException:
            self.conn.rollback()
            raise

    def consultas_da_execucao(self, run_id) -> list[tuple[str, str]]:
        """Retorna as consultas registradas para `run_id`, na ordem de execução."""
        rows = self.conn.execute(
            "SELECT codigo, texto FROM execucao_consultas WHERE run_id = ? ORDER BY ordem",
            (run_id,),
        ).fetchall()
        return [(r["codigo"], r["texto"]) for r in rows]

    @staticmethod
    def _validar_usuario_e_data(usuario, agora) -> None:
        if not isinstance(usuario, str) or not isinstance(agora, str) or not usuario.strip() or not agora.strip():
            raise cadastro_termos.ErroCadastroTermos("Usuário ou data inválidos.")

    def criar_termo(self, conjunto, texto, usuario, agora) -> str:
        """Cria um termo padrão no conjunto ativo e grava o histórico na mesma transação."""
        self._validar_usuario_e_data(usuario, agora)
        try:
            if not self.conn.in_transaction:
                self.conn.execute("BEGIN IMMEDIATE")
            row_conj = (
                self.conn.execute("SELECT arquivado FROM conjuntos_termos WHERE nome = ?", (conjunto,)).fetchone()
                if isinstance(conjunto, str)
                else None
            )
            if row_conj is None:
                raise cadastro_termos.ErroCadastroTermos(f"Conjunto inexistente: {conjunto}.")
            if bool(row_conj["arquivado"]):
                raise cadastro_termos.ErroCadastroTermos(f"O conjunto {conjunto} está arquivado.")

            existentes = self.conn.execute("SELECT codigo, texto FROM termos_cadastro").fetchall()
            texto_limpo = cadastro_termos.limpar_texto_termo(texto, (r["texto"] for r in existentes))
            chave = cadastro_termos.chave_igualdade(texto_limpo)

            prefixo = cadastro_termos.prefixo_do_conjunto(conjunto)
            codigo = cadastro_termos.proximo_codigo(prefixo, (r["codigo"] for r in existentes), 1)
            if len(codigo) > len(prefixo) + 9:
                raise cadastro_termos.ErroCadastroTermos(f"Códigos do conjunto {conjunto} esgotados.")

            self.conn.execute(
                "INSERT INTO termos_cadastro (codigo, texto, chave, idioma, grupo, conjunto, criado_em) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (codigo, texto_limpo, chave, "pt", f"conjunto_{conjunto}", conjunto, agora),
            )
            temp = self.conn.execute(
                "SELECT codigo FROM termos_temporarios WHERE chave = ? AND promovido_para IS NULL",
                (chave,),
            ).fetchone()
            texto_antes = None
            if temp is not None:
                texto_antes = temp["codigo"]
                self.conn.execute(
                    "UPDATE termos_temporarios SET promovido_para = ? WHERE codigo = ?",
                    (codigo, texto_antes),
                )
            self.conn.execute(
                "INSERT INTO historico_termos (alvo, codigo, acao, texto_antes, texto_depois, usuario, em) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                ("termo", codigo, "criar", texto_antes, texto_limpo, usuario, agora),
            )
            self.conn.commit()
            return codigo
        except BaseException:
            self.conn.rollback()
            raise

    def _alterar_arquivado_termo(self, codigo, arquivado: bool, acao: str, usuario, agora) -> bool:
        self._validar_usuario_e_data(usuario, agora)
        try:
            if not self.conn.in_transaction:
                self.conn.execute("BEGIN IMMEDIATE")
            row = (
                self.conn.execute("SELECT arquivado FROM termos_cadastro WHERE codigo = ?", (codigo,)).fetchone()
                if isinstance(codigo, str)
                else None
            )
            if row is None:
                raise cadastro_termos.ErroCadastroTermos(f"Termo inexistente: {codigo}.")
            if bool(row["arquivado"]) == arquivado:
                self.conn.commit()
                return False
            self.conn.execute(
                "UPDATE termos_cadastro SET arquivado = ? WHERE codigo = ?",
                (1 if arquivado else 0, codigo),
            )
            self.conn.execute(
                "INSERT INTO historico_termos (alvo, codigo, acao, texto_antes, texto_depois, usuario, em) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                ("termo", codigo, acao, None, None, usuario, agora),
            )
            self.conn.commit()
            return True
        except BaseException:
            self.conn.rollback()
            raise

    def arquivar_termo(self, codigo, usuario, agora) -> bool:
        """Arquiva um termo do cadastro de forma idempotente."""
        return self._alterar_arquivado_termo(codigo, True, "arquivar", usuario, agora)

    def reativar_termo(self, codigo, usuario, agora) -> bool:
        """Reativa um termo arquivado do cadastro de forma idempotente."""
        return self._alterar_arquivado_termo(codigo, False, "reativar", usuario, agora)

    def corrigir_termo(self, codigo, texto, usuario, agora) -> bool:
        """Corrige o texto de um termo do cadastro (não promovido de `LX`) e grava o histórico."""
        self._validar_usuario_e_data(usuario, agora)
        try:
            if not self.conn.in_transaction:
                self.conn.execute("BEGIN IMMEDIATE")
            linhas = self.conn.execute("SELECT codigo, texto, chave FROM termos_cadastro").fetchall()
            alvo = next((r for r in linhas if isinstance(codigo, str) and r["codigo"] == codigo), None)
            if alvo is None:
                raise cadastro_termos.ErroCadastroTermos(f"Termo inexistente: {codigo}.")

            origem = self.conn.execute(
                "SELECT codigo FROM termos_temporarios WHERE promovido_para = ? LIMIT 1",
                (codigo,),
            ).fetchone()
            if origem is not None:
                raise cadastro_termos.ErroCadastroTermos(
                    f"O termo {codigo} veio da consulta livre {origem['codigo']} e não pode ter o texto corrigido; "
                    "crie um termo novo com o texto certo."
                )

            outros = [r["texto"] for r in linhas if r["codigo"] != codigo]
            texto_limpo = cadastro_termos.limpar_texto_termo(texto, outros)
            texto_antigo = alvo["texto"]
            if texto_limpo == texto_antigo:
                self.conn.commit()
                return False

            chave = cadastro_termos.chave_igualdade(texto_limpo)
            if chave != alvo["chave"]:
                temp = self.conn.execute(
                    "SELECT codigo FROM termos_temporarios WHERE chave = ? AND promovido_para IS NULL",
                    (chave,),
                ).fetchone()
                if temp is not None:
                    raise cadastro_termos.ErroCadastroTermos(
                        f"Este texto é o de uma consulta livre ({temp['codigo']}); "
                        "crie um termo novo com ele para promovê-la."
                    )

            self.conn.execute(
                "UPDATE termos_cadastro SET texto = ?, chave = ? WHERE codigo = ?",
                (texto_limpo, chave, codigo),
            )
            self.conn.execute(
                "INSERT INTO historico_termos (alvo, codigo, acao, texto_antes, texto_depois, usuario, em) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                ("termo", codigo, "corrigir", texto_antigo, texto_limpo, usuario, agora),
            )
            self.conn.commit()
            return True
        except BaseException:
            self.conn.rollback()
            raise

    def criar_conjunto(self, descricao, usuario, agora) -> str:
        """Cria um conjunto novo com a próxima letra livre (pulando `X`) e grava no histórico."""
        self._validar_usuario_e_data(usuario, agora)
        try:
            if not self.conn.in_transaction:
                self.conn.execute("BEGIN IMMEDIATE")
            nomes = [r["nome"] for r in self.conn.execute("SELECT nome FROM conjuntos_termos").fetchall()]
            if not nomes:
                raise cadastro_termos.ErroCadastroTermos("O cadastro de termos ainda não foi criado.")
            # letras já usadas por conjuntos apagados também não voltam (UX-61a, D219)
            nomes += [
                r["codigo"]
                for r in self.conn.execute("SELECT codigo FROM historico_termos WHERE alvo = 'conjunto'").fetchall()
            ]
            nome = cadastro_termos.proxima_letra(nomes)
            descricao_limpa = cadastro_termos.limpar_descricao_conjunto(descricao)
            self.conn.execute(
                "INSERT INTO conjuntos_termos (nome, descricao, criado_em) VALUES (?, ?, ?)",
                (nome, descricao_limpa, agora),
            )
            self.conn.execute(
                "INSERT INTO historico_termos (alvo, codigo, acao, texto_antes, texto_depois, usuario, em) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                ("conjunto", nome, "criar", None, descricao_limpa, usuario, agora),
            )
            self.conn.commit()
            return nome
        except BaseException:
            self.conn.rollback()
            raise

    def _linha_conjunto(self, nome):
        row = (
            self.conn.execute(
                "SELECT nome, descricao, arquivado FROM conjuntos_termos WHERE nome = ?", (nome,)
            ).fetchone()
            if isinstance(nome, str)
            else None
        )
        if row is None:
            raise cadastro_termos.ErroCadastroTermos(f"Conjunto inexistente: {nome}.")
        return row

    def corrigir_conjunto(self, nome, descricao, usuario, agora) -> bool:
        """Corrige a descrição de um conjunto (a letra não muda) e grava o histórico na mesma transação."""
        self._validar_usuario_e_data(usuario, agora)
        try:
            if not self.conn.in_transaction:
                self.conn.execute("BEGIN IMMEDIATE")
            row = self._linha_conjunto(nome)
            descricao_limpa = cadastro_termos.limpar_descricao_conjunto(descricao)
            if descricao_limpa == row["descricao"]:
                self.conn.commit()
                return False
            self.conn.execute("UPDATE conjuntos_termos SET descricao = ? WHERE nome = ?", (descricao_limpa, nome))
            self.conn.execute(
                "INSERT INTO historico_termos (alvo, codigo, acao, texto_antes, texto_depois, usuario, em) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                ("conjunto", nome, "corrigir", row["descricao"], descricao_limpa, usuario, agora),
            )
            self.conn.commit()
            return True
        except BaseException:
            self.conn.rollback()
            raise

    def _alterar_arquivado_conjunto(self, nome, arquivado: bool, acao: str, usuario, agora) -> bool:
        self._validar_usuario_e_data(usuario, agora)
        try:
            if not self.conn.in_transaction:
                self.conn.execute("BEGIN IMMEDIATE")
            row = self._linha_conjunto(nome)
            if bool(row["arquivado"]) == arquivado:
                self.conn.commit()
                return False
            self.conn.execute(
                "UPDATE conjuntos_termos SET arquivado = ? WHERE nome = ?",
                (1 if arquivado else 0, nome),
            )
            self.conn.execute(
                "INSERT INTO historico_termos (alvo, codigo, acao, texto_antes, texto_depois, usuario, em) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                ("conjunto", nome, acao, None, None, usuario, agora),
            )
            self.conn.commit()
            return True
        except BaseException:
            self.conn.rollback()
            raise

    def arquivar_conjunto(self, nome, usuario, agora) -> bool:
        """Arquiva um conjunto de forma idempotente."""
        return self._alterar_arquivado_conjunto(nome, True, "arquivar", usuario, agora)

    def reativar_conjunto(self, nome, usuario, agora) -> bool:
        """Reativa um conjunto arquivado de forma idempotente."""
        return self._alterar_arquivado_conjunto(nome, False, "reativar", usuario, agora)

    def apagar_conjunto(self, nome, usuario, agora) -> None:
        """Apaga um conjunto sem termos (arquivados contam) e não grava histórico (D219)."""
        self._validar_usuario_e_data(usuario, agora)
        try:
            if not self.conn.in_transaction:
                self.conn.execute("BEGIN IMMEDIATE")
            self._linha_conjunto(nome)
            tem_termos = self.conn.execute(
                "SELECT 1 FROM termos_cadastro WHERE conjunto = ? LIMIT 1", (nome,)
            ).fetchone()
            if tem_termos is not None:
                raise cadastro_termos.ErroCadastroTermos(
                    f"O conjunto {nome} tem termos e não pode ser apagado; arquive-o."
                )
            self.conn.execute("DELETE FROM conjuntos_termos WHERE nome = ?", (nome,))
            self.conn.commit()
        except BaseException:
            self.conn.rollback()
            raise

    def dispensar_consulta(self, codigo, usuario, agora) -> bool:
        """Dispensa uma consulta livre ativa (D220): guarda quem e quando, sem apagar nada e sem histórico."""
        self._validar_usuario_e_data(usuario, agora)
        try:
            if not self.conn.in_transaction:
                self.conn.execute("BEGIN IMMEDIATE")
            row = (
                self.conn.execute(
                    "SELECT codigo, promovido_para, dispensado_em FROM termos_temporarios WHERE codigo = ?", (codigo,)
                ).fetchone()
                if isinstance(codigo, str)
                else None
            )
            if row is None or row["promovido_para"] is not None:
                raise cadastro_termos.ErroCadastroTermos(f"Consulta livre inexistente: {codigo}.")
            if row["dispensado_em"] is not None:
                self.conn.commit()
                return False
            self.conn.execute(
                "UPDATE termos_temporarios SET dispensado_em = ?, dispensado_por = ? WHERE codigo = ?",
                (agora, usuario, codigo),
            )
            self.conn.commit()
            return True
        except BaseException:
            self.conn.rollback()
            raise

    def _destinos_itens(self, ids: list[int], codigos: tuple[str, ...], tabela_oc: str, col_item: str, col_cod: str, prisoes) -> dict[int, str]:
        if not ids:
            return {}
        presos: dict[int, str] = {}
        lote_max = 500
        ph_cod = ", ".join("?" * len(codigos))
        for inicio in range(0, len(ids), lote_max):
            lote = ids[inicio:inicio + lote_max]
            ph_ids = ", ".join("?" * len(lote))
            for r in self.conn.execute(
                f"SELECT DISTINCT {col_item} AS id FROM {tabela_oc} "
                f"WHERE {col_item} IN ({ph_ids}) AND {col_cod} NOT IN ({ph_cod})",
                (*lote, *codigos),
            ).fetchall():
                presos[r["id"]] = "outra_busca"

        for motivo, specs in prisoes:
            faltam = [i for i in ids if i not in presos]
            if not faltam:
                break
            for tabela, col, filtro in specs:
                faltam = [i for i in faltam if i not in presos]
                if not faltam:
                    break
                for inicio in range(0, len(faltam), lote_max):
                    lote = faltam[inicio:inicio + lote_max]
                    ph_f = ", ".join("?" * len(lote))
                    where = f"{col} IN ({ph_f})" + (f" AND {filtro}" if filtro else "")
                    for r in self.conn.execute(f"SELECT DISTINCT {col} AS id FROM {tabela} WHERE {where}", lote).fetchall():
                        presos[r["id"]] = motivo

        return {i: presos.get(i, "sai") for i in ids}

    def _calcular_previa_remocao(self, codigo):
        if not isinstance(codigo, str):
            raise cadastro_termos.ErroCadastroTermos(f"Termo inexistente: {codigo}.")
        no_cadastro = self.conn.execute("SELECT 1 FROM termos_cadastro WHERE codigo = ?", (codigo,)).fetchone() is not None
        if no_cadastro:
            promovidos = {
                r["codigo"]
                for r in self.conn.execute("SELECT codigo FROM termos_temporarios WHERE promovido_para = ?", (codigo,)).fetchall()
            }
            extras = [c for c in self.textos_dos_temporarios() if c in promovidos] if promovidos else []
            codigos = (codigo, *extras)
        else:
            temp = self.conn.execute("SELECT promovido_para FROM termos_temporarios WHERE codigo = ?", (codigo,)).fetchone()
            if temp is None:
                raise cadastro_termos.ErroCadastroTermos(f"Termo inexistente: {codigo}.")
            destino = temp["promovido_para"]
            if destino is not None:
                raise cadastro_termos.ErroCadastroTermos(
                    f"A consulta livre {codigo} foi promovida a {destino}; apague os resultados pelo termo {destino}."
                )
            codigos = (codigo,)

        ph = ", ".join("?" * len(codigos))
        links_art = self.conn.execute(
            f"SELECT ocorrencia_id, artigo_id, run_id, chamada_id, termo_id "
            f"FROM ocorrencias WHERE termo_id IN ({ph}) ORDER BY ocorrencia_id",
            codigos,
        ).fetchall()
        links_ref = self.conn.execute(
            f"SELECT ocorrencia_id, referencia_id, run_id, chamada_id, consulta_id "
            f"FROM ocorrencias_web WHERE consulta_id IN ({ph}) ORDER BY ocorrencia_id",
            codigos,
        ).fetchall()

        artigo_ids = sorted({r["artigo_id"] for r in links_art})
        ref_ids = sorted({r["referencia_id"] for r in links_ref})
        destinos_art = self._destinos_itens(artigo_ids, codigos, "ocorrencias", "artigo_id", "termo_id", _PRISOES_ARTIGO)
        destinos_ref = self._destinos_itens(ref_ids, codigos, "ocorrencias_web", "referencia_id", "consulta_id", _PRISOES_REFERENCIA)

        ligacoes = [["artigo", r["ocorrencia_id"]] for r in links_art] + [["referencia", r["ocorrencia_id"]] for r in links_ref]
        itens = [["artigo", aid, destinos_art[aid]] for aid in artigo_ids] + [["referencia", rid, destinos_ref[rid]] for rid in ref_ids]
        payload = json.dumps(
            {"codigos": list(codigos), "itens": sorted(itens), "ligacoes": sorted(ligacoes)},
            sort_keys=True,
            separators=(",", ":"),
        )
        assinatura = hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]

        artigos_ficam = {m: sum(1 for d in destinos_art.values() if d == m) for m in ("outra_busca", "decisao_humana", "dado_pago")}
        referencias_ficam = {m: sum(1 for d in destinos_ref.values() if d == m) for m in ("outra_busca", "decisao_humana", "dado_pago")}
        previa = {
            "codigos": codigos,
            "ligacoes_artigos": len(links_art),
            "ligacoes_referencias": len(links_ref),
            "artigos_saem": sum(1 for d in destinos_art.values() if d == "sai"),
            "referencias_saem": sum(1 for d in destinos_ref.values() if d == "sai"),
            "artigos_ficam": artigos_ficam,
            "referencias_ficam": referencias_ficam,
            "assinatura": assinatura,
        }
        return previa, links_art, links_ref, destinos_art, destinos_ref

    def previa_remocao_termo(self, codigo) -> dict:
        """Calcula o resumo e a assinatura da remoção dos resultados de `codigo` sem gravar nada."""
        estava_em_transacao = self.conn.in_transaction
        try:
            previa, *_ = self._calcular_previa_remocao(codigo)
            return previa
        finally:
            if not estava_em_transacao and self.conn.in_transaction:
                self.conn.commit()

    def apagar_resultados_termo(self, codigo, assinatura, usuario, agora) -> int:
        """Apaga definitivamente os resultados de `codigo` após conferir `assinatura` sob trava."""
        self._validar_usuario_e_data(usuario, agora)
        if self.conn.in_transaction:
            raise RuntimeError("apagar_resultados_termo precisa começar sem transação aberta.")
        try:
            self.conn.execute("BEGIN IMMEDIATE")
            previa, links_art, links_ref, destinos_art, destinos_ref = self._calcular_previa_remocao(codigo)
            if not isinstance(assinatura, str) or assinatura != previa["assinatura"]:
                raise cadastro_termos.ErroCadastroTermos(
                    "Os resultados do termo mudaram desde a prévia; gere uma nova prévia."
                )
            if not links_art and not links_ref:
                raise cadastro_termos.ErroCadastroTermos(f"O termo {codigo} não tem resultados para apagar.")

            codigos = previa["codigos"]
            cursor = self.conn.execute(
                "INSERT INTO remocoes_resultados "
                "(codigo, codigos_json, usuario, em, ligacoes_artigos, ligacoes_referencias, "
                "artigos_removidos, referencias_removidas) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    codigo,
                    json.dumps(list(codigos)),
                    usuario,
                    agora,
                    previa["ligacoes_artigos"],
                    previa["ligacoes_referencias"],
                    previa["artigos_saem"],
                    previa["referencias_saem"],
                ),
            )
            remocao_id = cursor.lastrowid
            itens_log = [
                (
                    remocao_id,
                    "artigo",
                    r["ocorrencia_id"],
                    r["artigo_id"],
                    r["run_id"],
                    r["chamada_id"],
                    r["termo_id"],
                    1 if destinos_art[r["artigo_id"]] == "sai" else 0,
                )
                for r in links_art
            ] + [
                (
                    remocao_id,
                    "referencia",
                    r["ocorrencia_id"],
                    r["referencia_id"],
                    r["run_id"],
                    r["chamada_id"],
                    r["consulta_id"],
                    1 if destinos_ref[r["referencia_id"]] == "sai" else 0,
                )
                for r in links_ref
            ]
            for inicio in range(0, len(itens_log), 100):
                lote = itens_log[inicio:inicio + 100]
                placeholders = ", ".join(["(?, ?, ?, ?, ?, ?, ?, ?)"] * len(lote))
                params = [v for linha in lote for v in linha]
                self.conn.execute(
                    "INSERT INTO remocoes_resultados_itens "
                    "(remocao_id, fonte, ocorrencia_id, item_id, run_id, chamada_id, termo_id, saiu_do_banco) "
                    f"VALUES {placeholders}",
                    params,
                )

            ph_cod = ", ".join("?" * len(codigos))
            if links_art:
                self.conn.execute(f"DELETE FROM ocorrencias WHERE termo_id IN ({ph_cod})", codigos)
            if links_ref:
                self.conn.execute(f"DELETE FROM ocorrencias_web WHERE consulta_id IN ({ph_cod})", codigos)

            lote_max = 500
            artigos_saindo = [aid for aid, d in destinos_art.items() if d == "sai"]
            for inicio in range(0, len(artigos_saindo), lote_max):
                lote = artigos_saindo[inicio:inicio + lote_max]
                ph_a = ", ".join("?" * len(lote))
                self.conn.execute(
                    f"DELETE FROM origem_ids WHERE tabela = 'artigos' AND id_central IN ({ph_a})",
                    lote,
                )
                self.conn.execute(f"DELETE FROM artigos WHERE artigo_id IN ({ph_a})", lote)

            refs_saindo = [rid for rid, d in destinos_ref.items() if d == "sai"]
            for inicio in range(0, len(refs_saindo), lote_max):
                lote = refs_saindo[inicio:inicio + lote_max]
                ph_r = ", ".join("?" * len(lote))
                self.conn.execute(
                    f"DELETE FROM origem_ids WHERE tabela = 'referencias_web' AND id_central IN ({ph_r})",
                    lote,
                )
                self.conn.execute(f"DELETE FROM referencias_web WHERE referencia_id IN ({ph_r})", lote)

            self.conn.commit()
            return remocao_id
        except BaseException:
            self.conn.rollback()
            raise
