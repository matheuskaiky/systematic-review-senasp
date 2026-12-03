"""Forma do selo: pilula de 20 a 24 px, texto --fs-xs em peso 600, 8 px de respiro lateral e nunca mais de uma linha. O que nao cabe
numa linha curta sai do selo e vai ao lado como texto de apoio que pode quebrar (`apoio livre`): o detalhe do bloqueio pelo robots.txt,
a categoria e a conferencia da triagem pelo modelo, a situacao da prontidao, o motivo de exclusao da execucao e a origem dos indicadores."""
import re
import sys
from pathlib import Path

import jinja2
import pytest

sys.path.insert(0, str(Path(__file__).parent))
from test_painel import demo  # noqa: E402,F401
from test_alvos_minimos import navegador, PAGINAS, ENTRADA  # noqa: E402,F401
from painel import rotulos, rotulos_escopo  # noqa: E402

RAIZ = Path(__file__).resolve().parent.parent
TEMPLATES = RAIZ / "painel" / "templates"
FONTES_CSS = RAIZ / "design" / "src"

AMB = jinja2.Environment(loader=jinja2.FileSystemLoader(str(TEMPLATES)))
AMB.globals.update(rotulos=rotulos, rotulos_escopo=rotulos_escopo, dica_entidade=lambda e: "")


def render(chamada, **valores):
    return re.sub(r"\s+", " ", AMB.from_string('{% import "_selos.html" as s %}' + chamada).render(**valores)).strip()


def css():
    return (RAIZ / "painel" / "static" / "painel.css").read_text(encoding="utf-8")


def regra(texto, seletor):
    m = re.search(r"(?:^|\n|\})\s*" + re.escape(seletor) + r" \{([^}]*)\}", texto)
    assert m, seletor
    return m.group(1)


# ---------------- CSS ----------------
def test_regra_base_do_selo():
    corpo = regra(css(), ".selo")
    for decl in ("display: inline-flex", "align-items: center", "padding: 0 .5rem", "border-radius: var(--raio-pilula)",
                 "font-size: var(--fs-xs)", "font-weight: 600", "line-height: 1.125rem", "border: 1px solid var(--borda)",
                 "background: var(--superficie)", "white-space: nowrap"):
        assert decl in corpo, decl


def test_selo_em_tabela_so_muda_o_raio():
    assert regra(css(), "td .selo").strip().rstrip(";").strip() == "border-radius: var(--raio-xs)"


def test_apoio_livre_quebra_linha():
    assert regra(css(), ".apoio.livre").strip().rstrip(";").strip() == "white-space: normal"


def test_nome_da_solucao_no_selo_trunca_com_reticencias():
    corpo = regra(css(), ".selo.solucao-nomeada .solucao-nome")
    assert "min-width: 0" in corpo and "overflow: hidden" in corpo and "text-overflow: ellipsis" in corpo
    assert "max-width: 100%" in regra(css(), ".selo.solucao-nomeada")


def _regras_de_selo_que_quebram():
    """Regras das fontes de CSS (fora da folha de impressao) cujo seletor alcanca um .selo e que o deixam quebrar linha ou mudam a sua
    forma (tamanho de letra, respiro, altura de linha). O icone do selo (::before) tem regra propria."""
    erros = []
    for f in sorted(FONTES_CSS.rglob("*.css")):
        if f.name == "70_impressao.css":
            continue
        texto = re.sub(r"/\*.*?\*/", "", f.read_text(encoding="utf-8"), flags=re.S)
        for sel, corpo in re.findall(r"([^{}]+)\{([^{}]*)\}", texto):
            sel = " ".join(sel.split())
            if not re.search(r"\.selo(?![-\w])", sel) or sel == ".selo" or "::" in sel:
                continue
            if re.search(r"white-space:\s*normal|font-size:|padding:|line-height:|overflow-wrap:", corpo):
                erros.append((f.name, sel))
    return erros


def test_nenhuma_regra_deixa_o_selo_quebrar_ou_muda_a_sua_forma():
    assert _regras_de_selo_que_quebram() == []


def test_classe_de_selo_longo_saiu():
    for pasta in ("painel", "design/src"):
        for f in (RAIZ / pasta).rglob("*"):
            if f.suffix in (".html", ".py", ".css") and "build" not in f.parts:
                assert "selo-longo" not in f.read_text(encoding="utf-8"), f


# ---------------- textos longos fora do selo ----------------
@pytest.mark.parametrize("rotulo, esperado", [
    ("Proibido pelo site (diretiva Disallow do robots.txt)", ("Proibido pelo site", "(diretiva Disallow do robots.txt)")),
    ("Bloqueio preventivo (RFC 9309): robots.txt do site indisponível, após redirecionamento",
     ("Bloqueio preventivo", "(RFC 9309): robots.txt do site indisponível, após redirecionamento")),
    ("Proibido pelo site (a) (b)", ("Proibido pelo site", "(a) (b)")),
    ("Sem parêntese", ("Sem parêntese", "")),
    ("", ("", "")),
])
def test_dividir_rotulo(rotulo, esperado):
    assert rotulos.dividir_rotulo(rotulo) == esperado


EXP_P = rotulos.EXPLICACAO_MOTIVOS_DOWNLOAD["bloqueado_por_robots"]
EXP_I = rotulos.EXPLICACAO_MOTIVOS_DOWNLOAD["robots_inacessivel"]


@pytest.mark.parametrize("erro, esperado", [
    ("bloqueado_por_robots", f'<span class="selo robots-proibido" title="{EXP_P}">Proibido pelo site</span> '
                             '<span class="apoio livre">(diretiva Disallow do robots.txt)</span>'),
    ("robots_inacessivel", f'<span class="selo robots-preventivo" title="{EXP_I}">Bloqueio preventivo</span> '
                           '<span class="apoio livre">(RFC 9309): robots.txt do site indisponível</span>'),
    ("robots_inacessivel_apos_redirecionamento: https://x.gov.br/a",
     f'<span class="selo robots-preventivo" title="{EXP_I}">Bloqueio preventivo</span> '
     '<span class="apoio livre">(RFC 9309): robots.txt do site indisponível, após redirecionamento</span>'),
    ("timeout", ""),
    (None, ""),
])
def test_selo_do_robots_curto_com_o_detalhe_ao_lado(erro, esperado):
    assert render("{{ s.robots(e) }}", e=erro) == esperado


def test_legenda_de_robots_das_chamadas(demo, tmp_path):  # noqa: F811
    from fastapi.testclient import TestClient
    from test_painel import _app
    app, _ = _app(*demo, tmp_path)
    h = TestClient(app).get("/chamadas").text
    leg = h[h.index('<p class="legenda-robots">'):]
    leg = leg[:leg.index("</p>")]
    assert re.search(r'<a class="selo robots-proibido" href="[^"]*" title="[^"]*">Proibido pelo site</a> '
                     r'<span class="apoio livre">\(diretiva Disallow do robots.txt\)</span>', leg)
    assert re.search(r'<a class="selo robots-preventivo" href="[^"]*" title="[^"]*">Bloqueio preventivo</a> '
                     r'<span class="apoio livre">\(RFC 9309\): robots.txt do site indisponível</span>', leg)


CAT = rotulos_escopo.rotulo(rotulos_escopo.CATEGORIAS, "FORA_SEGURANCA_PUBLICA")


@pytest.mark.parametrize("chamada, esperado", [
    ('{{ s.llm("elegivel", none, 1, false) }}', '<span class="selo llm ok">Elegível</span>'),
    ('{{ s.llm("elegivel", "FORA_SEGURANCA_PUBLICA", 1) }}', '<span class="selo llm ok">Triagem LLM: elegível</span>'),
    ('{{ s.llm("elegivel", none, 0, false) }}', '<span class="selo llm ok">Elegível</span> <span class="apoio livre">conferência falhou</span>'),
    ('{{ s.llm("excluido", "FORA_SEGURANCA_PUBLICA", 1, false) }}',
     f'<span class="selo llm st-descartado">Excluído pelo modelo</span> <span class="apoio livre">{CAT}</span>'),
    ('{{ s.llm("quarentena", "outro", 0) }}',
     '<span class="selo llm alerta">Triagem LLM: quarentena</span> <span class="apoio livre">outro · conferência falhou</span>'),
    ('{{ s.llm("excluido", none, none, false) }}', '<span class="selo llm st-descartado">Excluído pelo modelo</span>'),
    ('{{ s.llm("xyz", "c", 1, false) }}', '<span class="selo llm neutro">xyz</span> <span class="apoio livre">c</span>'),
    ('{{ s.llm("quarentena", "outro", 0, false, apoio=true) }}', '<span class="apoio atencao llm">Quarentena · outro · conferência falhou</span>'),
])
def test_selo_da_triagem_pelo_modelo_so_com_o_estado(chamada, esperado):
    assert render(chamada) == esperado


@pytest.mark.parametrize("chamada, esperado", [
    ('{{ s.solucao("Gama App") }}',
     '<span class="selo solucao-nomeada" title="Gama App"><span class="so-leitor">Solução nomeada: </span><span class="solucao-nome">Gama App</span></span>'),
    ('{{ s.solucao(" Gama App ") }}',
     '<span class="selo solucao-nomeada" title="Gama App"><span class="so-leitor">Solução nomeada: </span><span class="solucao-nome">Gama App</span></span>'),
    ('{{ s.solucao("Gama App", apoio=true) }}',
     '<span class="apoio solucao-nomeada" title="Gama App"><span class="so-leitor">Solução nomeada: </span><span class="solucao-nome">Gama App</span></span>'),
])
def test_selo_da_solucao_leva_o_nome_inteiro_no_titulo(chamada, esperado):
    assert render(chamada) == esperado


def test_prontidao_com_a_situacao_curta_e_o_detalhe_ao_lado():
    from dominio import prontidao as P
    from painel import analises_blocos as b
    h2, h5 = P.prontidao_h2(160, 40), P.prontidao_h5(10, 40)
    perdida = b.bloco_prontidao({"h2": h2, "h5": h5, "auditoria": P.prontidao_auditoria(80, 316, n_perdidas=1)})
    c = perdida["cartoes"][2]
    assert (c["status"], c["classe"], c["detalhe"]) == ("Meta não provada", "alerta", "mínimo atingido, mas há aplicação perdida")
    ok = b.bloco_prontidao({"h2": h2, "h5": h5, "auditoria": P.prontidao_auditoria(59, 316)})
    assert [k["detalhe"] for k in ok["cartoes"]] == ["", "", ""]
    assert all(k["detalhe"] == "" for k in b.bloco_prontidao({}).get("cartoes", []))
    modelo = (TEMPLATES / "_prontidao.html").read_text(encoding="utf-8")
    assert ('<p><span class="selo {{ c.classe }}">{{ c.status }}</span>{% if c.detalhe %} <span class="apoio livre">{{ c.detalhe }}</span>'
            '{% endif %}</p>') in modelo


def test_motivo_de_exclusao_da_execucao_fora_do_selo():
    modelo = (TEMPLATES / "execucao.html").read_text(encoding="utf-8")
    assert ('{% else %}<span class="selo alerta">Fora do relatório</span>{% if e.motivo_exclusao %} '
            '<span class="apoio livre">{{ e.motivo_exclusao }}</span>{% endif %}{% endif %}') in modelo


def test_origem_do_indicador_como_apoio():
    modelo = (TEMPLATES / "geral.html").read_text(encoding="utf-8")
    assert '<span class="kpi-rotulo">{{ i.rotulo }}</span><span class="apoio livre">{{ i.origem_rotulo }}</span></div>' in modelo


# ---------------- navegador ----------------
MEDIR = """() => {
  const fora = [];
  const nome = e => e.className + ' "' + e.textContent.trim().slice(0, 40) + '"';
  for (const e of document.querySelectorAll('.selo')) {
    if (e.offsetParent === null) continue;
    const r = e.getBoundingClientRect(); const cs = getComputedStyle(e);
    if (r.height < 20 || r.height > 24) fora.push('altura ' + Math.round(r.height) + ': ' + nome(e));
    if (cs.whiteSpace !== 'nowrap') fora.push('quebra: ' + nome(e));
    if (cs.fontSize !== '12px') fora.push('letra ' + cs.fontSize + ': ' + nome(e));
    if (cs.paddingLeft !== '8px' || cs.paddingRight !== '8px') fora.push('respiro ' + cs.paddingLeft + ': ' + nome(e));
    let p = e.parentElement; while (p && getComputedStyle(p).display.startsWith('inline')) p = p.parentElement;
    if (p && !e.closest('.tabela-rolavel') && r.right > p.getBoundingClientRect().right + 1) fora.push('vaza: ' + nome(e));
  }
  return { fora, rolagem: document.documentElement.scrollWidth > window.innerWidth, n: document.querySelectorAll('.selo').length };
}"""


@pytest.fixture(scope="module")
def medidas(navegador):  # noqa: F811
    chromium, base, cookies = navegador
    saida = {}
    for largura in (1440, 390):
        for com_sessao, caminhos in ((True, PAGINAS), (False, (ENTRADA,))):
            ctx = chromium.new_context(viewport={"width": largura, "height": 900})
            if com_sessao:
                ctx.add_cookies(cookies)
            pg = ctx.new_page()
            for caminho in caminhos:
                assert pg.goto(base + caminho, wait_until="networkidle").status == 200, caminho
                saida[(largura, caminho)] = pg.evaluate(MEDIR)
            ctx.close()
    return saida


def test_ha_selos_para_medir(medidas):
    assert sum(m["n"] for m in medidas.values()) >= 300


def test_todo_selo_numa_linha_com_a_forma_do_token(medidas):
    assert {k: m["fora"] for k, m in medidas.items() if m["fora"]} == {}


def test_nenhuma_pagina_rola_na_horizontal(medidas):
    assert [k for k, m in medidas.items() if m["rolagem"]] == []
