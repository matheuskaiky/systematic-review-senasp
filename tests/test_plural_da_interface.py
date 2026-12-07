"""Plural da interface: nenhuma palavra com plural generico entre parenteses ("achado(s)", "item(ns)", "operador(es)") no texto
do painel; uma so funcao decide singular e plural, `formatacao.pl(n, singular, plural)` (singular so quando n == 1), e a
metodologia usa a mesma funcao. A palavra composta vai inteira ("artigo excluído" / "artigos excluídos"), com o verbo junto
quando ele concorda."""
import io
import re
import tokenize
from pathlib import Path

import pytest

from painel import formatacao, metodologia_texto

RAIZ = Path(__file__).resolve().parent.parent
PAINEL = RAIZ / "painel"
PLURAL_GENERICO = re.compile(r"(?<=[a-zà-ú])\((s|ns|es|is)\)")
JINJA = re.compile(r"\{\{.*?\}\}|\{%.*?%\}|\{#.*?#\}", re.S)


# ====================== a funcao ======================
@pytest.mark.parametrize("n, esperado", [
    (1, "achado"), (0, "achados"), (2, "achados"), (1234, "achados"), (-1, "achados"), (1.0, "achado"), (None, "achados"),
])
def test_pl(n, esperado):
    assert formatacao.pl(n, "achado", "achados") == esperado


def test_pl_palavra_composta():
    assert formatacao.pl(2, "artigo excluído", "artigos excluídos") == "artigos excluídos"
    assert formatacao.pl(1, "artigo excluído", "artigos excluídos") == "artigo excluído"


def test_a_metodologia_usa_a_mesma_funcao(monkeypatch):
    monkeypatch.setattr(formatacao, "pl", lambda n, s, p: f"<{n}|{s}|{p}>")
    assert metodologia_texto._pl(3, "a", "b") == "<3|a|b>"


def test_disponivel_nos_templates():
    from painel.app import criar_app  # noqa: F401  (o ambiente e montado dentro de criar_app)
    import jinja2
    amb = jinja2.Environment()
    amb.globals["fmt"] = formatacao
    t = amb.from_string('{{ fmt.numero(n) }} {{ fmt.pl(n, "achado", "achados") }}')
    assert t.render(n=1) == "1 achado" and t.render(n=1234) == "1.234 achados" and t.render(n=0) == "0 achados"


# ====================== nenhum plural generico ======================
def _textos_de_template():
    for p in sorted((PAINEL / "templates").rglob("*.html")):
        texto = JINJA.sub(" ", p.read_text(encoding="utf-8"))
        for i, linha in enumerate(texto.splitlines(), 1):
            yield f"{p.relative_to(RAIZ)}:{i}", linha


def _strings_python():
    tipos = {tokenize.STRING} | {getattr(tokenize, "FSTRING_MIDDLE", tokenize.STRING)}
    for p in sorted(PAINEL.rglob("*.py")):
        for tok in tokenize.generate_tokens(io.StringIO(p.read_text(encoding="utf-8")).readline):
            if tok.type in tipos:
                yield f"{p.relative_to(RAIZ)}:{tok.start[0]}", tok.string


@pytest.mark.parametrize("texto, achou", [
    ("3 achado(s)", True), ("item(ns)", True), ("operador(es)", True), ("1 achado", False), ("len(s)", True),
    ("(s)", False), ("Hash A (hash)", False),
])
def test_detector(texto, achou):
    assert bool(PLURAL_GENERICO.search(texto)) is achou


def test_nenhum_plural_generico_no_texto_dos_templates():
    assert [onde for onde, linha in _textos_de_template() if PLURAL_GENERICO.search(linha)] == []


def test_nenhum_plural_generico_nas_strings_do_painel():
    assert [onde for onde, s in _strings_python() if PLURAL_GENERICO.search(s)] == []


# ====================== as frases, uma por lugar ======================
# arquivo, trecho exato do codigo-fonte depois da mudanca
FRASES = [
    ("painel/analises_blocos.py", '''f"Achado por {x['faixa']} {fmt.pl(x['n_termos_min'], 'termo', 'termos')}"'''),
    ("painel/analises_blocos.py", '''f"{fmt.numero(d['n_discordancias'])} {fmt.pl(d['n_discordancias'], 'achado', 'achados')} com decisões diferentes {fmt.pl(d['n_discordancias'], 'espera', 'esperam')} a reunião de consenso'''),
    ("painel/graficos.py", '''f"{l['n_confirmados']} {fmt.pl(l['n_confirmados'], 'achado confirmado', 'achados confirmados')}"'''),
    ("painel/graficos.py", '''f"{l['n_achados']} {fmt.pl(l['n_achados'], 'achado', 'achados')}, nenhum confirmado ainda"'''),
    ("painel/relatorio.py", '''f"{l['n_confirmados']} {fmt.pl(l['n_confirmados'], 'achado confirmado', 'achados confirmados')}"'''),
    ("painel/relatorio.py", '''f"{l['n_achados']} {fmt.pl(l['n_achados'], 'achado', 'achados')}, nenhum confirmado ainda"'''),
    ("painel/relatorio.py", '''{fmt.numero(lit["sem_ano"])} {fmt.pl(lit["sem_ano"], "artigo sem ano identificado não aparece", "artigos sem ano identificado não aparecem")} no gráfico.'''),
    ("painel/relatorio.py", '''{fmt.pl(len(d["nao_verificados"]), "achado", "achados")} <strong>{fmt.pl(len(d["nao_verificados"]), "não verificado", "não verificados")} por humano</strong>. {fmt.pl(len(d["nao_verificados"]), "Ele é uma hipótese", "Eles são hipóteses")} do classificador'''),
    ("painel/relatorio.py", '''{fmt.numero(pend)} {fmt.pl(pend, "achado ainda sem verificação humana ficou", "achados ainda sem verificação humana ficaram")} de fora.'''),
    ("painel/templates/achados.html", '''{{ fmt.numero(entidades_resumo.n_entidades) }}</span> {{ fmt.pl(entidades_resumo.n_entidades, "entidade", "entidades") }}, <span class="n">{{ fmt.numero(entidades_resumo.n_achados) }}</span> {{ fmt.pl(entidades_resumo.n_achados, "achado", "achados") }} no levantamento'''),
    ("painel/templates/achados.html", '''{% set n_grafias = entidade_atual|map(attribute="n")|sum %}'''),
    ("painel/templates/achados.html", '''{{ fmt.numero(n_grafias) }} {{ fmt.pl(n_grafias, "achado", "achados") }} com as grafias'''),
    ("painel/templates/achados.html", '''<strong>{{ fmt.numero(res.total) }}</strong> {{ fmt.pl(res.total, "achado", "achados") }}'''),
    ("painel/templates/achados.html", '''em {{ paginas }} {{ fmt.pl(paginas, "página", "páginas") }}.'''),
    ("painel/templates/admin_auditoria.html", '''<strong>{{ fmt.numero(total) }}</strong> {{ fmt.pl(total, "registro", "registros") }}'''),
    ("painel/templates/admin_auditoria.html", '''em {{ paginas }} {{ fmt.pl(paginas, "página", "páginas") }}.'''),
    ("painel/templates/artigos.html", '''<strong>{{ fmt.numero(res.total) }}</strong> {{ fmt.pl(res.total, "artigo", "artigos") }}'''),
    ("painel/templates/artigos.html", '''<strong class="em-linha">{{ fmt.numero(res.ocultos_llm) }}</strong> {{ fmt.pl(res.ocultos_llm, "artigo excluído pelo modelo está oculto", "artigos excluídos pelo modelo estão ocultos") }} desta lista'''),
    ("painel/templates/artigos.html", '''em {{ paginas }} {{ fmt.pl(paginas, "página", "páginas") }}.'''),
    ("painel/templates/artigos.html", '''+ {{ a.n_bases_manuais }} {{ fmt.pl(a.n_bases_manuais, "base", "bases") }}'''),
    ("painel/templates/buscar_texto.html", '''<strong>{{ n_paginas }}</strong> {{ fmt.pl(n_paginas, "página", "páginas") }}'''),
    ("painel/templates/buscar_texto.html", '''{{ sem_arquivo }} {{ fmt.pl(sem_arquivo, "página ficou", "páginas ficaram") }} de fora porque o arquivo de texto não foi encontrado em data/raw.'''),
    ("painel/templates/comparar.html", '''{{ diferencas|length }} {{ fmt.pl(diferencas|length, "diferença", "diferenças") }}.'''),
    ("painel/templates/chamada.html", '''{{ extras.get("robots_tentativas") }} {{ fmt.pl(extras.get("robots_tentativas"), "leitura", "leituras") }}'''),
    ("painel/templates/chamada.html", '''{{ c.classificacao.n_achados }} {{ fmt.pl(c.classificacao.n_achados, "achado", "achados") }}'''),
    ("painel/templates/classificadores.html", '''{{ fmt.numero(n_div) }} {{ fmt.pl(n_div, "divergência", "divergências") }}.'''),
    ("painel/templates/chamadas.html", '''<strong>{{ fmt.numero(res.total) }}</strong> {{ fmt.pl(res.total, "chamada", "chamadas") }}'''),
    ("painel/templates/chamadas.html", '''em {{ paginas }} {{ fmt.pl(paginas, "página", "páginas") }}.'''),
    ("painel/templates/fila_vazia.html", '''Tudo revisado: {{ fmt.numero(rev.confirmados) }} {{ fmt.pl(rev.confirmados, "confirmado", "confirmados") }} e {{ fmt.numero(rev.descartados) }} {{ fmt.pl(rev.descartados, "descartado", "descartados") }}.'''),
    ("painel/templates/estado.html", '''{{ total }} {{ fmt.pl(total, "achado, agrupado", "achados, agrupados") }} por tecnologia.'''),
    ("painel/templates/literatura.html", '''<strong class="em-linha">{{ fmt.numero(d.n_ocultos_llm) }}</strong> {{ fmt.pl(d.n_ocultos_llm, "artigo excluído pelo modelo está oculto", "artigos excluídos pelo modelo estão ocultos") }} destas contagens e das listas'''),
    ("painel/templates/literatura.html", '''{{ fmt.numero(d.sem_ano) }} {{ fmt.pl(d.sem_ano, "artigo sem ano identificado não aparece", "artigos sem ano identificado não aparecem") }} no gráfico.'''),
    ("painel/templates/prisma.html", '''{{ fmt.numero(aviso_manual[0]) }} {{ fmt.pl(aviso_manual[0], "registro selecionado", "registros selecionados") }}, mas há {{ fmt.numero(aviso_manual[1]) }} {{ fmt.pl(aviso_manual[1], "artigo importado", "artigos importados") }} por base.'''),
    ("painel/templates/solucoes.html", '''({{ k.entidade.n }} {{ fmt.pl(k.entidade.n, "achado", "achados") }} no total;'''),
    ("painel/templates/solucoes.html", '''{{ k.n_urls_resultados }} {{ fmt.pl(k.n_urls_resultados, "endereço diferente", "endereços diferentes") }}'''),
    ("painel/templates/solucoes.html", '''{{ entidades|length }} {{ fmt.pl(entidades|length, "entidade", "entidades") }} e {{ n_achados_nomeados }} {{ fmt.pl(n_achados_nomeados, "achado", "achados") }}.'''),
    ("painel/templates/referencias.html", '''<strong>{{ fmt.numero(total) }}</strong> {{ fmt.pl(total, "referência", "referências") }}.'''),
    ("painel/templates/triagem_escopo.html", '''({{ fmt.numero(resumo.n_chamadas) }} {{ fmt.pl(resumo.n_chamadas, "chamada", "chamadas") }})'''),
    ("painel/templates/triagem_escopo.html", '''{{ f.n_invalidos }} {{ fmt.pl(f.n_invalidos, "linha", "linhas") }} com conferência falha'''),
    ("painel/templates/triagem_escopo.html", '''{{ fmt.numero(n_negativos) }} {{ fmt.pl(n_negativos, "operador sugerido", "operadores sugeridos") }}, {{ fmt.numero(n_perigosos) }} {{ fmt.pl(n_perigosos, "perigoso", "perigosos") }}.'''),
    ("painel/templates/triagem_escopo.html", '''<strong>{{ fmt.numero(res.total) }}</strong> {{ fmt.pl(res.total, "item", "itens") }}'''),
    ("painel/templates/triagem_escopo.html", '''<strong class="em-linha">{{ fmt.numero(res.ocultos) }}</strong> {{ fmt.pl(res.ocultos, "item excluído pelo modelo está oculto", "itens excluídos pelo modelo estão ocultos") }} desta lista'''),
    ("painel/templates/triagem_escopo.html", '''em {{ paginas }} {{ fmt.pl(paginas, "página", "páginas") }}.'''),
    ("painel/templates/triagem_vazia.html", '''{{ fmt.numero(tri.incluidos) }} {{ fmt.pl(tri.incluidos, "incluído", "incluídos") }} e {{ fmt.numero(tri.excluidos) }} {{ fmt.pl(tri.excluidos, "excluído", "excluídos") }}.'''),
    ("painel/templates/triagem_vazia.html", '''{{ fmt.numero(tri.ocultos_llm) }} {{ fmt.pl(tri.ocultos_llm, "artigo excluído pelo modelo fica", "artigos excluídos pelo modelo ficam") }} fora da fila'''),
    ("painel/templates/_triagem_achado.html", '''{{ restantes }} {{ fmt.pl(restantes, "pendente", "pendentes") }}'''),
    ("painel/templates/_triagem_achado.html", '''ver {{ fmt.pl(e.n, "o", "os") }} {{ e.n }} {{ fmt.pl(e.n, "achado", "achados") }} desta solução'''),
    ("painel/templates/_triagem_artigo.html", '''{{ restantes }} {{ fmt.pl(restantes, "pendente", "pendentes") }}'''),
]


@pytest.mark.parametrize("arquivo, trecho", FRASES)
def test_cada_frase_no_lugar(arquivo, trecho):
    assert trecho in (RAIZ / arquivo).read_text(encoding="utf-8")
