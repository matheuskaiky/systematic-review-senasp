import hashlib
import json
from dominio.modelos import (RegistroChamada, ResultadoWeb, RespostaBusca, ArtigoAcademico, PaginaAcademica,
                             ArquivoBaixado, TextoExtraido, Achado, ResultadoClassificacao, ResultadoTriagemLote)
from dominio.triagem_escopo import chave_item
from infra.util import agora

# Sample text kept in Portuguese on purpose: the simulated classifier matches "reconhecimento facial".
_TEXTO = ("A Secretaria de Segurança Pública implantou reconhecimento facial nas câmeras da capital "
          "em 2024, com contrato firmado com empresa de tecnologia e atendimento à LGPD.")


# Nome proprio demonstrativo do classificador simulado: preenche `nome_solucao` so quando o texto o contem.
NOME_SOLUCAO_DEMO = "Sistema Simulado"


def _reg(provedor, op, **kw):
    return RegistroChamada(provedor=provedor, operacao=op, parametros={}, requisitado_em=agora(),
                           http_status=200, latencia_ms=1, **kw)


class BuscaSimulada:
    nome = "simulado"
    def buscar(self, consulta, filtros):
        if not consulta.uf:
            # busca de literatura (sem UF): dois resultados proprios da consulta e um comum a todas (exercita a juncao)
            res = [ResultadoWeb(f"https://exemplo.org/literatura/{consulta.id.lower()}/{n}", f"Referência simulada {consulta.id} {n}",
                                "inteligência artificial na segurança pública", None, n) for n in (1, 2)]
            res.append(ResultadoWeb("https://www.exemplo.org/literatura/comum?utm_source=x", "Referência simulada comum",
                                    "inteligência artificial na segurança pública", None, 3))
            return RespostaBusca(res, _reg(self.nome, "buscar", raw=b'{"simulado": true}'))
        res = [ResultadoWeb(f"https://exemplo.gov.br/{consulta.uf.lower()}/{n}?utm_source=x",
                            f"Reconhecimento facial {consulta.uf} {n}",
                            "câmeras com reconhecimento facial", None, n) for n in range(1, 4)]
        return RespostaBusca(res, _reg(self.nome, "buscar", raw=b'{"simulado": true}'))


class AcademicoSimulado:
    nome = "simulado"
    def saldo(self): return 999
    def buscar_pagina(self, termo, inicio, filtros):
        arts = [ArtigoAcademico(f"Artigo simulado {termo.id} {inicio + n}", None, "Autor - Revista, 2023",
                                2023, "resumo", n, inicio + n) for n in range(3)]
        return PaginaAcademica(arts, 3, _reg(self.nome, "buscar_pagina", raw=b'{"simulado": true}'))


class FetcherSimulado:
    nome = "simulado"
    def baixar(self, url):
        reg = _reg(self.nome, "baixar", raw=_TEXTO.encode(), raw_ext="html")
        return ArquivoBaixado(url, 200, "text/html", _TEXTO.encode(), False, reg)


class ExtratorSimulado:
    def extrair(self, conteudo, content_type, url):
        return TextoExtraido(conteudo.decode(), "simulado", True)


class ClassificadorSimulado:
    nome = "simulado"
    def classificar(self, entrada, instr):
        reg = _reg(self.nome, "classificar", raw=b'{"simulado": true}', tokens_entrada=100, tokens_saida=20, custo_usd=0.0)
        if "reconhecimento facial" in entrada.texto:
            trecho = "implantou reconhecimento facial nas câmeras da capital"
            # nome demonstrativo fixo: so e devolvido se o texto o traz (o texto padrao nao traz, entao nada muda nos testes antigos)
            nome = NOME_SOLUCAO_DEMO if NOME_SOLUCAO_DEMO in entrada.texto else ""
            a = Achado("reconhecimento_facial", "em_uso", "", True, trecho, "alta", nome_solucao=nome)
            return ResultadoClassificacao(True, [a], True, "{}", reg)
        return ResultadoClassificacao(False, [], True, "{}", reg)


class TriadorSimulado:
    """Triador deterministico que obedece ao esquema, com uma mistura de status e categorias (quem decide e o hash da
    chave do item). Serve ao `--simulado` e aos testes. Para exercitar as conferencias:
    `omitir` (chaves de item que a resposta deixa de devolver), `termo_ruim` (devolve um termo fora da lista nos itens
    em quarentena ou excluidos), `falhar_chamadas` (numeros das chamadas, a partir de 1, que falham com HTTP 500),
    `truncar_chamadas` (idem, mas como MAX_TOKENS), `cota_diaria_chamadas` (idem, mas como cota diaria esgotada: HTTP 429 com a marca
    `cota_diaria_esgotada`), `json_invalido` (resposta que nao e JSON) e `custo_por_chamada`.
    Na triagem curta (esquema com relevancia), responde id, relevancia, confianca alta e escopo_geografico."""
    nome = "simulado"

    def __init__(self, omitir=(), termo_ruim=False, falhar_chamadas=(), truncar_chamadas=(), json_invalido=False,
                 custo_por_chamada=0.0, cota_diaria_chamadas=()):
        self.omitir, self.termo_ruim, self.json_invalido = set(omitir), termo_ruim, json_invalido
        self.falhar_chamadas, self.truncar_chamadas = set(falhar_chamadas), set(truncar_chamadas)
        self.cota_diaria_chamadas = set(cota_diaria_chamadas)
        self.custo_por_chamada, self.chamadas = custo_por_chamada, 0

    @staticmethod
    def _veredito(item):
        h = int(hashlib.sha1(chave_item(item).encode()).hexdigest()[:8], 16) % 10
        if h < 4:
            return "elegivel", "media" if h == 0 else "alta", None
        if h < 7:
            return "quarentena", "baixa" if h == 4 else "media", ("AMBIGUIDADE_LEXICAL" if h == 5 else "SEM_IA_OU_TECNOLOGIA")
        if h == 7:
            return "excluido", "media", "FORA_SEGURANCA_PUBLICA"        # sera rebaixado pela regra de seguranca
        if h == 8:
            return "excluido", "alta", "FORA_SEGURANCA_PUBLICA"
        return "quarentena", "media", "FORA_DO_RECORTE_GEOGRAFICO"

    def _objeto(self, item):
        status, conf, cat = self._veredito(item)
        termos = item.get("termos") or []
        palavras = [p for p in (item.get("titulo") or "").split() if len(p) >= 4 and p.isalpha()]
        ruido = status != "elegivel"
        return {"id": chave_item(item), "status": status, "confianca": conf, "categoria_motivo": cat or "NENHUMA",
                "justificativa": "Avaliação simulada, sem leitura do conteúdo.",
                "termo_gerador_ruido": ("termo que nao esta na lista" if self.termo_ruim else termos[0]) if ruido and termos else "",
                "sinal_negativo": palavras[0] if ruido and palavras else "",
                "dominio_tematico": "seguranca_publica" if status == "elegivel" else "outro",
                "escopo_geografico": "internacional" if cat == "FORA_DO_RECORTE_GEOGRAFICO" else "brasil",
                "tipo_documento": "artigo_periodico" if item["fonte"] == "artigo" else "noticia_pagina_institucional"}

    @staticmethod
    def _objeto_curto(item):
        h = int(hashlib.sha1(chave_item(item).encode()).hexdigest()[:8], 16) % 3
        return {"id": chave_item(item), "relevancia": ("alta", "media", "baixa")[h], "confianca": "alta",
                "escopo_geografico": "brasil"}

    def triar(self, itens, instr):
        self.chamadas += 1
        n_in = len(instr.usuario) // 3 + 100
        if self.chamadas in self.cota_diaria_chamadas:
            reg = _reg(self.nome, "triar_escopo", raw=b'{"error": {"code": 429}}')
            reg.erro, reg.http_status = "HTTP 429", 429
            reg.extras.update({"cota_diaria_esgotada": True, "cota_renova_em_s": 3600.0})
            return ResultadoTriagemLote("", reg)
        if self.chamadas in self.falhar_chamadas:
            reg = _reg(self.nome, "triar_escopo", raw=b'{"simulado": true}', tokens_entrada=n_in, tokens_saida=0,
                       custo_usd=self.custo_por_chamada)
            reg.erro, reg.http_status = "HTTP 500: falha simulada", 500
            return ResultadoTriagemLote("", reg)
        curta = "relevancia" in (((instr.esquema or {}).get("properties") or {}).get("itens") or {}).get("items", {}).get("properties", {})
        objetos = [(self._objeto_curto(i) if curta else self._objeto(i)) for i in itens if chave_item(i) not in self.omitir]
        texto = "isto nao e json" if self.json_invalido else json.dumps({"itens": objetos}, ensure_ascii=False)
        reg = _reg(self.nome, "triar_escopo", raw=texto.encode(), tokens_entrada=n_in,
                   tokens_saida=len(texto) // 3, custo_usd=self.custo_por_chamada)
        if self.chamadas in self.truncar_chamadas:
            reg.erro = "resposta_truncada: MAX_TOKENS"
        return ResultadoTriagemLote(texto, reg)


class PreenchedorMatrizSimulado:
    nome = "simulado"

    def __init__(self, falhar=False, cota_diaria=False, custo_por_chamada=0.0):
        self._falhar = falhar
        self._cota = cota_diaria
        self._custo = custo_por_chamada

    def preencher(self, instr, coluna, paginas):
        primeira = next(((n, t.strip()) for n, t in paginas if isinstance(t, str) and t.strip()), None)
        if primeira is not None:
            num, txt = primeira
            evidencia = " ".join(txt.split()[:6])
            payload = {"valor": f"Simulado: {coluna['rotulo']}", "evidencia": evidencia, "pagina": num}
        else:
            payload = {"valor": "", "evidencia": "", "pagina": 0}
        texto_resp = json.dumps(payload, ensure_ascii=False)
        erro = "http_429" if self._cota else ("http_500" if self._falhar else None)
        extras = {"cota_diaria_esgotada": True} if self._cota else {}
        reg = RegistroChamada(
            provedor=self.nome, operacao="preencher_matriz",
            parametros={"coluna": coluna.get("coluna_id")}, requisitado_em=agora(),
            http_status=429 if self._cota else (500 if self._falhar else 200), latencia_ms=1,
            erro=erro, custo_usd=self._custo, raw=texto_resp.encode(), raw_ext="json", extras=extras)
        return ResultadoTriagemLote(texto_resp, reg)


class LeitorPdfSimulado:
    nome = "simulado"

    def ler(self, conteudo):
        paginas = [(1, "Texto simulado da página 1."), (2, "Texto simulado da página 2.")]
        raw = json.dumps({"paginas": [{"numero": n, "texto": t} for n, t in paginas]}, ensure_ascii=False).encode()
        reg = RegistroChamada(
            provedor=self.nome, operacao="ler_pdf", parametros={"pdf_bytes": len(conteudo)},
            requisitado_em=agora(), http_status=200, latencia_ms=1, custo_usd=0.0, raw=raw, raw_ext="json")
        return paginas, reg


class FonteTextoAbertoSimulada:
    nome = "simulado"

    def buscar(self, titulo):
        reg = RegistroChamada(
            provedor=self.nome,
            operacao="buscar_titulo",
            parametros={"titulo": titulo},
            requisitado_em=agora(),
        )
        return [], reg


class MetadadosSimulado:
    """Fonte simulada de metadados por título (não retorna candidatos)."""

    def __init__(self, nome):
        self.nome = nome

    def buscar(self, titulo):
        reg = RegistroChamada(
            provedor=self.nome,
            operacao="buscar_metadados",
            parametros={"titulo": titulo},
            requisitado_em=agora(),
            http_status=200,
            latencia_ms=1,
            custo_usd=0.0,
            raw=b'{"items": []}',
            raw_ext="json",
        )
        return [], reg


class TextoAbertoDoiSimulado:
    """Rota simulada de texto aberto pelo DOI (nunca acha PDF)."""

    def __init__(self, nome):
        self.nome = nome

    def buscar_por_doi(self, doi):
        reg = RegistroChamada(
            provedor=self.nome,
            operacao="buscar_texto_aberto",
            parametros={"doi": doi},
            requisitado_em=agora(),
            http_status=200,
            latencia_ms=1,
            custo_usd=0.0,
            raw=b"{}",
            raw_ext="json",
        )
        return None, reg


class EmbeddingsSimulado:
    """Gerador simulado e determinístico de embeddings unitários (sem rede)."""

    nome = "simulado"
    modelo = "simulado"

    def __init__(self, dimensao=768):
        if isinstance(dimensao, bool) or not isinstance(dimensao, int) or dimensao < 1:
            raise ValueError(f"dimensão inválida: {dimensao!r} (use um inteiro positivo)")
        self.dimensao = dimensao

    def gerar(self, entradas, tarefa):
        if not entradas:
            return [], None
        import hashlib
        import json
        import math

        vetores = []
        for titulo, texto in entradas:
            h = hashlib.sha256(json.dumps([tarefa, titulo, texto], ensure_ascii=False).encode("utf-8")).digest()
            bruto = [hashlib.sha256(h + i.to_bytes(4, "big")).digest()[0] - 127.5 for i in range(self.dimensao)]
            norma = math.sqrt(sum(x * x for x in bruto))
            vetores.append([x / norma for x in bruto])
        reg = RegistroChamada(
            provedor="simulado",
            operacao="embeddings",
            parametros={
                "modelo": "simulado",
                "dimensao": self.dimensao,
                "tarefa": tarefa,
                "quantidade": len(entradas),
            },
            requisitado_em=agora(),
            http_status=200,
            latencia_ms=1,
            custo_usd=0.0,
            raw=b"{}",
            raw_ext="json",
        )
        return vetores, reg


POR_PORTA = {"busca_web": BuscaSimulada, "academico": AcademicoSimulado, "fetcher": FetcherSimulado,
             "extrator": ExtratorSimulado, "classificador": ClassificadorSimulado,
             "triador": TriadorSimulado, "preenchedor_matriz": PreenchedorMatrizSimulado,
             "leitor_pdf": LeitorPdfSimulado, "texto_aberto": FonteTextoAbertoSimulada}
