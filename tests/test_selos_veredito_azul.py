"""Selos do veredito do modelo: elegível e quarentena em tons de azul (cheio e só contorno tracejado), só o excluído em vermelho, com
borda suave; no indicador, o selo cabe numa linha (o rótulo que traz um selo usa a largura toda do cartão)."""
import re
import sqlite3
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from test_pagina_execucao_paga_nova import _montar, _entrar, demo  # noqa: E402,F401

RAIZ = Path(__file__).resolve().parent.parent
REGRAS = [
    ".kpi-rotulo:has(> .selo) { max-width: none; }",
    ".selo.llm.ok { color: var(--tom-cobalto-tx); background: var(--tom-cobalto-fundo); border-color: var(--tom-cobalto-borda); }",
    ".selo.llm.alerta { color: var(--tom-cobalto-tx); background: var(--superficie); border: 1px dashed var(--tom-cobalto-borda); }",
    ".selo.llm.st-descartado { color: var(--perigo); background: var(--perigo-fundo); "
    "border-color: color-mix(in srgb, var(--perigo) 30%, var(--perigo-fundo)); }",
]


@pytest.mark.parametrize("arquivo", ["design/src/triagem_escopo.css", "painel/static/triagem_escopo.css"])
@pytest.mark.parametrize("regra", REGRAS)
def test_regras_dos_selos_do_veredito(arquivo, regra):
    texto = " ".join((RAIZ / arquivo).read_text(encoding="utf-8").split())
    assert regra in texto


def test_nenhuma_outra_regra_pinta_o_selo_do_veredito():
    texto = re.sub(r"/\*.*?\*/", "", (RAIZ / "design/src/triagem_escopo.css").read_text(encoding="utf-8"), flags=re.S)
    seletores = [" ".join(s.split()) for s, _ in re.findall(r"([^{}]+)\{([^{}]*)\}", texto)]
    assert [s for s in seletores if ".selo.llm." in s] == [".selo.llm.ok", ".selo.llm.alerta", ".selo.llm.st-descartado"]


def _semear(copia):
    c = sqlite3.connect(copia)
    c.execute("INSERT OR IGNORE INTO execucoes (run_id, comando, status, iniciado_em, config_hash, config_json) "
              "VALUES ('RUN_SELOS','triar-escopo','concluida','2026-10-16T10:00:00+00:00','h','{}')")
    artigos = [r[0] for r in c.execute("SELECT artigo_id FROM artigos ORDER BY artigo_id LIMIT 6")]
    assert len(artigos) == 6
    for n, a in enumerate(artigos):
        status = ("elegivel", "quarentena", "excluido")[n % 3]
        c.execute("INSERT INTO triagem_escopo (run_id, fonte, item_id, uf, status, valido, criado_em, categoria_motivo, confianca) "
                  "VALUES ('RUN_SELOS','artigo',?,'',?,1,'2026-10-16T10:00:00+00:00',?,'alta')",
                  (a, status, None if status == "elegivel" else "fora_seguranca"))
    c.commit()
    c.close()


MEDIR = """() => {
  const sonda = (prop, valor) => { const e = document.createElement('span'); e.style[prop] = valor; document.body.appendChild(e);
    const v = getComputedStyle(e)[prop]; e.remove(); return v; };
  const um = sel => { const e = document.querySelector(sel); const s = getComputedStyle(e);
    return {cor: s.color, fundo: s.backgroundColor, estilo: s.borderTopStyle}; };
  return {
    ok: um('.kpi .selo.llm.ok'), alerta: um('.kpi .selo.llm.alerta'), exc: um('.kpi .selo.llm.st-descartado'),
    azul: sonda('color', 'var(--tom-cobalto-tx)'), azul_fundo: sonda('backgroundColor', 'var(--tom-cobalto-fundo)'),
    superficie: sonda('backgroundColor', 'var(--superficie)'),
    perigo: sonda('color', 'var(--perigo)'), perigo_fundo: sonda('backgroundColor', 'var(--perigo-fundo)'),
    vazam: [...document.querySelectorAll('.selo.llm')].filter(e => e.scrollWidth > e.clientWidth || e.getBoundingClientRect().height > 24)
             .map(e => e.textContent.trim()),
    n: document.querySelectorAll('.kpi .selo.llm').length,
  };
}"""


@pytest.mark.parametrize("largura", [1280, 390])
def test_no_navegador_azul_vermelho_e_uma_linha(demo, tmp_path, largura):  # noqa: F811
    from playwright.sync_api import sync_playwright
    cli, _contas, _ids, copia = _montar(demo, tmp_path)
    _semear(copia)
    _entrar(cli, "chefe")

    def rota(route):
        r = cli.get(route.request.url.replace("http://testserver", ""))
        route.fulfill(status=r.status_code, body=r.content, headers={"content-type": r.headers.get("content-type", "text/html")})

    with sync_playwright() as p:
        b = p.chromium.launch()
        try:
            pg = b.new_page(viewport={"width": largura, "height": 900})
            pg.route("**/*", rota)
            pg.goto("http://testserver/triagem-escopo")
            m = pg.evaluate(MEDIR)
        finally:
            b.close()
    assert m["n"] == 3
    assert m["vazam"] == []
    assert m["ok"] == {"cor": m["azul"], "fundo": m["azul_fundo"], "estilo": "solid"}
    assert m["alerta"] == {"cor": m["azul"], "fundo": m["superficie"], "estilo": "dashed"}
    assert m["exc"] == {"cor": m["perigo"], "fundo": m["perigo_fundo"], "estilo": "solid"}
