"""Atualização do andamento de uma execução paga: o JSON curto traz os textos já formatados pelo painel, e a página consulta
esse JSON sozinha, só enquanto a execução não terminou e a aba está visível, sem conexão aberta."""
import json
import re
from pathlib import Path

import pytest

from painel import formatacao
from test_andamento_execucao_paga import _chamadas, _em_execucao, _entrar, _estado, _json, _pagina, _pedido, p  # noqa: F401
from test_painel import demo  # noqa: F401
from test_pagina_execucao_paga_nova import _nunca_abre_o_data_real  # noqa: F401

SCRIPT = Path("painel/static/andamento.js")
TAG = '<script src="/static/andamento.js" defer></script>'
AVISO = "Não foi possível atualizar o andamento. Recarregue a página para tentar de novo."
TRES = [("busca_literatura", 1, 0.01, "2026-12-03T10:03:00+00:00"),
        ("busca_literatura", 0, None, "2026-12-03T10:04:00+00:00"),
        ("busca_literatura", 1, 0.02, "2026-12-03T10:05:30+00:00")]


# ---------------------------------------------------------------- JSON com os textos

def test_json_traz_os_textos_do_painel(p):
    cli, contas, ids, copia = p
    pid = _pedido(copia, ids["maria"])
    _chamadas(copia, _em_execucao(copia, pid), TRES)
    _entrar(cli, "maria")
    j = cli.get(_json(pid)).json()
    assert list(j)[-2:] == ["custo_texto", "ultima_chamada_texto"]
    assert (j.get("custo_texto", "AUSENTE"), j.get("ultima_chamada_texto", "AUSENTE")) == ("US$ 0,03", "03/12/2026 10:05")


def test_textos_sem_chamadas(p):
    cli, contas, ids, copia = p
    pid = _pedido(copia, ids["maria"])
    _entrar(cli, "maria")
    j = cli.get(_json(pid)).json()
    assert (j.get("custo_texto", "AUSENTE"), j.get("ultima_chamada_texto", "AUSENTE")) == ("US$ 0,00", "—")


def test_custo_pequeno_em_quatro_casas(p):
    cli, contas, ids, copia = p
    pid = _pedido(copia, ids["maria"])
    _chamadas(copia, _em_execucao(copia, pid), [("busca_literatura", 1, 0.0012, "2026-12-03T10:03:00+00:00")])
    _entrar(cli, "maria")
    assert cli.get(_json(pid)).json().get("custo_texto", "AUSENTE") == "US$ 0,0012"


def test_sem_ver_custos_o_texto_do_custo_e_nulo(p):
    cli, contas, ids, copia = p
    pid = _pedido(copia, ids["maria"])
    _chamadas(copia, _em_execucao(copia, pid), TRES)
    _entrar(cli, "auditor")                                               # ver_chamadas, sem ver_custos
    j = cli.get(_json(pid)).json()
    assert j["custo_usd"] is None and j.get("custo_texto", "AUSENTE") is None and j.get("ultima_chamada_texto") == "03/12/2026 10:05"


def test_textos_vem_das_funcoes_de_formatacao_do_painel(p, monkeypatch):
    """Os textos usam as mesmas funções que a página: trocar a função muda o JSON."""
    cli, contas, ids, copia = p
    pid = _pedido(copia, ids["maria"])
    _chamadas(copia, _em_execucao(copia, pid), TRES)
    vistos = []
    monkeypatch.setattr(formatacao, "moeda_usd", lambda v: vistos.append(("moeda", v)) or "MOEDA")
    monkeypatch.setattr(formatacao, "data_hora", lambda v: vistos.append(("data", v)) or "DATA")
    _entrar(cli, "maria")
    j = cli.get(_json(pid)).json()
    assert (j.get("custo_texto", "AUSENTE"), j.get("ultima_chamada_texto", "AUSENTE")) == ("MOEDA", "DATA")
    assert sorted(vistos) == [("data", "2026-12-03T10:05:30+00:00"), ("moeda", 0.03)]


def test_sem_ver_custos_nao_formata_o_custo(p, monkeypatch):
    cli, contas, ids, copia = p
    pid = _pedido(copia, ids["maria"])
    _chamadas(copia, _em_execucao(copia, pid), TRES)
    vistos = []
    monkeypatch.setattr(formatacao, "moeda_usd", lambda v: vistos.append(v) or "MOEDA")
    _entrar(cli, "auditor")
    assert cli.get(_json(pid)).json().get("custo_texto", "AUSENTE") is None and vistos == []


# ---------------------------------------------------------------- página e arquivo do script


@pytest.mark.parametrize("estado", ["aguardando_codigo", "confirmado", "em_execucao", "concluido", "falhou", "expirado", "recusado",
                                    "desconhecido"])
def test_pagina_carrega_o_script_logo_depois_dos_cartoes(p, estado):
    cli, contas, ids, copia = p
    pid = _pedido(copia, ids["maria"])
    _em_execucao(copia, pid)
    _estado(copia, pid, estado)
    _entrar(cli, "maria")
    t = cli.get(_pagina(pid)).text
    assert t.count(TAG) == 1 and t.count("andamento.js") == 1
    assert '<span class="kpi-rotulo">Última chamada</span></div>\n</div>\n' + TAG in t      # logo depois do </div> de #andamento


def test_script_so_na_pagina_do_andamento():
    for arq in sorted(Path("painel/templates").glob("*.html")):
        if arq.name != "execucao_paga_andamento.html":
            assert "andamento.js" not in arq.read_text(encoding="utf-8"), arq.name


CABECALHO_JS = ("// Andamento da execução paga: pergunta ao painel, a cada poucos segundos e só com a aba visível, como vai a\n"
                "// execução, e atualiza os cartões. Sem JavaScript a página funciona igual: mostra os números do momento em que\n"
                "// foi aberta.\n")
PROIBIDOS = ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval", "new Function", "import ", "require(",
             "http://", "https://", "EventSource", "WebSocket", "localStorage", "sessionStorage")


def test_script_sem_dependencias_e_sem_html_montado():
    js = SCRIPT.read_text(encoding="utf-8")
    for proibido in PROIBIDOS:
        assert proibido not in js, proibido
    assert js.startswith(CABECALHO_JS)                                     # comentário em português no alto, como copiar.js


# ---------------------------------------------------------------- no navegador

BASE = "http://painel.teste"
VISIBILIDADE = """
window.__visivel = %s;
Object.defineProperty(Document.prototype, 'visibilityState', {configurable: true, get() { return window.__visivel ? 'visible' : 'hidden'; }});
Object.defineProperty(Document.prototype, 'hidden', {configurable: true, get() { return !window.__visivel; }});
"""
CARTOES = ("andamento-estado", "andamento-chamadas", "andamento-com-erro", "andamento-custo", "andamento-ultima")
INICIAIS = ["Em execução", "3", "1", "US$ 0,03", "03/12/2026 10:05"]          # a página como o painel a entrega (TRES)
RESPOSTA = ["Rótulo da resposta", "4", "2", "US$ 0,04", "03/12/2026 10:06"]   # o que _resposta() escreve nos cartões


def _resposta(**k):
    """Uma resposta válida do JSON (textos diferentes dos da página), com os campos dados trocados ou, com None em `sem`,
    removidos."""
    r = {"estado": "em_execucao", "estado_rotulo": "Rótulo da resposta", "terminado": False, "chamadas": 4, "com_erro": 2,
         "custo_usd": 0.04, "ultima_chamada_em": "2026-12-03T10:06:10+00:00", "proxima_em_s": 5,
         "custo_texto": "US$ 0,04", "ultima_chamada_texto": "03/12/2026 10:06"}
    sem = k.pop("sem", ())
    r.update(k)
    return {c: v for c, v in r.items() if c not in sem}


class Navegador:
    """A página do andamento servida pelo próprio teste: o HTML e os cabeçalhos (CSP incluída) vêm do painel (TestClient), os
    arquivos de /static vêm do disco, e o JSON vem de uma fila de respostas. O relógio da página é falso e parado (só andar()
    o move), e a visibilidade da aba é controlada pelo teste."""

    def __init__(self, pw, resposta_pagina, pid, visivel=True, html=None):
        self.pid = pid
        self.fila = []
        self.pedidos = []
        self.retidas = []
        self.nav = pw.chromium.launch()
        self.pg = self.nav.new_page(viewport={"width": 1280, "height": 900})
        self.pg.add_init_script(VISIBILIDADE % ("true" if visivel else "false"))
        self.pg.clock.install(time=1_800_000_000_000)
        self.pg.clock.pause_at(1_800_000_001_000)
        self.pg.context.add_cookies([{"name": "sessao_teste", "value": "1", "url": BASE}])     # a sessão do painel, no teste
        cab = {k: v for k, v in resposta_pagina.headers.items() if k.lower() not in ("content-length", "content-encoding")}
        corpo = resposta_pagina.text if html is None else html
        self.pg.route(BASE + "/static/**", self._estatico)
        self.pg.route(BASE + _json(pid), self._json)
        self.pg.route(BASE + _pagina(pid), lambda r: r.fulfill(status=200, headers=cab, body=corpo))
        self.erros_csp = []
        self.pg.on("console", lambda m: self.erros_csp.append(m.text) if "Content Security Policy" in m.text else None)
        self.pg.goto(BASE + _pagina(pid))
        self.pg.wait_for_load_state("load")

    def _estatico(self, rota):
        nome = rota.request.url.split("/static/", 1)[1].split("?")[0]
        caminho = Path("painel/static") / nome
        tipo = {"js": "text/javascript", "css": "text/css", "woff2": "font/woff2"}.get(caminho.suffix[1:], "application/octet-stream")
        rota.fulfill(status=200, content_type=tipo, body=caminho.read_bytes())

    def _json(self, rota):
        cab = rota.request.headers
        self.pedidos.append({"metodo": rota.request.method, "aceita": cab.get("accept", ""), "cookie": cab.get("cookie", "")})
        r = self.fila.pop(0) if self.fila else {"corpo": _resposta()}
        if r.get("reter"):
            self.retidas.append((rota, r))
            return
        self._responder(rota, r)

    def _responder(self, rota, r):
        if r.get("abortar"):
            rota.abort()
            return
        corpo = r["corpo"] if isinstance(r["corpo"], str) else json.dumps(r["corpo"])
        rota.fulfill(status=r.get("status", 200), content_type=r.get("tipo", "application/json"), body=corpo)

    def soltar(self):
        """Entrega a resposta retida mais antiga."""
        rota, r = self.retidas.pop(0)
        self._responder(rota, r)
        self.assentar()

    def assentar(self):
        """Deixa a página tratar o que já chegou (as rotas são atendidas durante as chamadas ao Playwright)."""
        for _ in range(6):
            self.pg.wait_for_timeout(50)

    def esperar_pedidos(self, n):
        """Espera até haver n pedidos (no máximo 10 s), e então assenta."""
        for _ in range(200):
            if len(self.pedidos) >= n:
                break
            self.pg.wait_for_timeout(50)
        self.assentar()

    def andar(self, ms, pedidos=None):
        """Avança o relógio da página; com `pedidos`, espera esse total de pedidos antes de seguir."""
        self.pg.clock.run_for(ms)
        if pedidos is None:
            self.assentar()
        else:
            self.esperar_pedidos(pedidos)

    def visivel(self, sim, pedidos=None):
        self.pg.evaluate("v => { window.__visivel = v; document.dispatchEvent(new Event('visibilitychange')); }", sim)
        if pedidos is None:
            self.assentar()
        else:
            self.esperar_pedidos(pedidos)

    def esperar_valor(self, id_, texto):
        self.pg.wait_for_function("([i, t]) => { const e = document.getElementById(i); return e && e.textContent === t; }",
                                  arg=[id_, texto], timeout=10000)

    def esperar_aviso(self):
        self.pg.wait_for_selector("#andamento-falhou", state="attached", timeout=10000)

    def valor(self, id_):
        return self.pg.evaluate("i => { const e = document.getElementById(i); return e ? e.textContent : null; }", id_)

    def valores(self):
        return [self.valor(i) for i in CARTOES]

    def aviso(self):
        return self.pg.evaluate("""() => { const e = document.getElementById('andamento-falhou');
            return e ? {texto: e.textContent, classe: e.className, papel: e.getAttribute('role'),
                        depois: e.previousElementSibling && e.previousElementSibling.id} : null; }""")

    def fechar(self):
        self.nav.close()


@pytest.fixture
def abrir(p):
    from playwright.sync_api import sync_playwright
    pw = sync_playwright().start()
    abertos = []
    cli, contas, ids, copia = p

    def _abrir(estado="em_execucao", quem="maria", visivel=True, trocar=None):
        pid = _pedido(copia, ids["maria"])
        run = _em_execucao(copia, pid)
        _chamadas(copia, run, TRES)
        _estado(copia, pid, estado)
        _entrar(cli, quem)
        r = cli.get(_pagina(pid))
        assert r.status_code == 200 and "Content-Security-Policy" in r.headers
        html = r.text if trocar is None else r.text.replace(*trocar)
        if trocar is not None:
            assert html != r.text
        n = Navegador(pw, r, pid, visivel, html)
        n.cli, n.copia, n.run = cli, copia, run
        abertos.append(n)
        return n
    yield _abrir
    for n in abertos:
        n.fechar()
    pw.stop()


def test_navegador_primeira_consulta_depois_de_cinco_segundos(abrir):
    n = abrir()
    assert n.valores() == INICIAIS
    n.andar(4900)
    assert n.pedidos == []
    n.andar(100, pedidos=1)
    n.esperar_valor("andamento-estado", RESPOSTA[0])
    assert len(n.pedidos) == 1 and n.pedidos[0]["metodo"] == "GET" and "application/json" in n.pedidos[0]["aceita"]
    assert "sessao_teste=1" in n.pedidos[0]["cookie"]                      # a consulta leva a sessão (rota só para quem entrou)
    assert n.valores() == RESPOSTA and n.aviso() is None and n.erros_csp == []


def test_navegador_com_o_json_do_proprio_painel(abrir):
    """O script lê o JSON que o servidor de fato devolve (sem cópia à mão dos campos)."""
    n = abrir()
    _chamadas(n.copia, n.run, [("busca_literatura", 0, 0.5, "2026-12-03T10:09:00+00:00")])     # uma chamada nova, com erro
    real = n.cli.get(_json(n.pid))
    assert real.status_code == 200
    n.fila = [{"corpo": real.text}]
    n.andar(5000, pedidos=1)
    n.esperar_valor("andamento-ultima", "03/12/2026 10:09")
    assert n.valores() == ["Em execução", "4", "2", "US$ 0,53", "03/12/2026 10:09"] and n.aviso() is None
    n.andar(5000, pedidos=2)                                              # em execução: continua


def test_navegador_segue_o_intervalo_de_cada_resposta_e_para_ao_terminar(abrir):
    n = abrir()
    n.fila = [{"corpo": _resposta(proxima_em_s=7)}, {"corpo": _resposta(proxima_em_s=3)},
              {"corpo": _resposta(estado="concluido", estado_rotulo="Concluída", terminado=True, proxima_em_s=None, chamadas=9)}]
    n.andar(5000, pedidos=1)
    n.andar(6900)
    assert len(n.pedidos) == 1                                            # 7 s depois da primeira resposta, não 5
    n.andar(100, pedidos=2)
    n.andar(2900)
    assert len(n.pedidos) == 2                                            # 3 s depois da segunda, não 7
    n.andar(100, pedidos=3)
    n.esperar_valor("andamento-estado", "Concluída")
    assert n.valor("andamento-chamadas") == "9"
    n.andar(120000)
    n.visivel(False)
    n.visivel(True)
    n.andar(60000)
    assert len(n.pedidos) == 3 and n.aviso() is None


def test_navegador_intervalo_minimo_de_um_segundo(abrir):
    n = abrir()
    n.fila = [{"corpo": _resposta(proxima_em_s=1)}]
    n.andar(5000, pedidos=1)
    n.andar(900)
    assert len(n.pedidos) == 1
    n.andar(100, pedidos=2)
    assert n.aviso() is None


def test_navegador_continua_enquanto_nao_termina(abrir):
    n = abrir()
    n.andar(5000, pedidos=1)
    n.andar(5000, pedidos=2)
    n.andar(5000, pedidos=3)
    assert len(n.pedidos) == 3


def test_navegador_aba_escondida_nao_consulta(abrir):
    n = abrir()
    n.andar(2000)
    n.visivel(False)
    n.andar(60000)
    assert n.pedidos == []
    n.visivel(True, pedidos=1)                                            # volta: consulta na hora
    n.andar(4900)
    assert len(n.pedidos) == 1
    n.andar(100, pedidos=2)


def test_navegador_aberta_em_segundo_plano_espera_a_aba_aparecer(abrir):
    n = abrir(visivel=False)
    n.andar(60000)
    assert n.pedidos == []
    n.visivel(True, pedidos=1)
    n.esperar_valor("andamento-chamadas", "4")


def test_navegador_esconder_e_mostrar_de_novo_consulta_na_hora(abrir):
    n = abrir()
    n.andar(1000)
    n.visivel(False)
    n.visivel(True, pedidos=1)
    n.andar(4900)
    assert len(n.pedidos) == 1                                            # a contagem recomeça da resposta
    n.andar(100, pedidos=2)


def test_navegador_visivel_de_novo_sem_ter_escondido_nao_antecipa(abrir):
    """Só a volta de uma aba escondida consulta na hora; outro aviso de 'visível' com a contagem correndo não muda nada."""
    n = abrir()
    n.andar(1000)
    n.visivel(True)
    n.visivel(True)
    assert n.pedidos == []
    n.andar(3900)
    assert n.pedidos == []
    n.andar(100, pedidos=1)


def test_navegador_nunca_dois_pedidos_ao_mesmo_tempo(abrir):
    """Com uma consulta sem resposta, nem o tempo nem a aba voltando abrem outra; a contagem seguinte começa da resposta."""
    n = abrir()
    n.fila = [{"reter": True, "corpo": _resposta(proxima_em_s=5)}]
    n.andar(5000, pedidos=1)
    n.andar(30000)
    n.visivel(False)
    n.visivel(True)
    n.andar(30000)
    assert len(n.pedidos) == 1 and n.valor("andamento-estado") == INICIAIS[0]
    n.soltar()
    n.esperar_valor("andamento-estado", RESPOSTA[0])
    n.andar(4900)
    assert len(n.pedidos) == 1
    n.andar(100, pedidos=2)


def test_navegador_resposta_chega_com_a_aba_escondida(abrir):
    """Resposta que chega com a aba escondida não inicia contagem; ao voltar, consulta na hora."""
    n = abrir()
    n.fila = [{"reter": True, "corpo": _resposta()}]
    n.andar(5000, pedidos=1)
    n.visivel(False)
    n.soltar()
    n.esperar_valor("andamento-estado", RESPOSTA[0])
    n.andar(60000)
    assert len(n.pedidos) == 1
    n.visivel(True, pedidos=2)


@pytest.mark.parametrize("estado", ["concluido", "falhou"])
def test_navegador_execucao_terminada_nunca_consulta(abrir, estado):
    n = abrir(estado=estado)
    n.andar(60000)
    n.visivel(False)
    n.visivel(True)
    n.andar(60000)
    assert n.pedidos == []


ATRIBUTOS_RUINS = {"zero": "0", "acima_de_3600": "3601", "letras": "abc", "zeros_a_esquerda": "0005", "espaco": " 5",
                   "fracionario": "1.5", "negativo": "-5"}


@pytest.mark.parametrize("valor", list(ATRIBUTOS_RUINS.values()), ids=list(ATRIBUTOS_RUINS))
def test_navegador_atributo_inicial_fora_da_regra_nao_consulta(abrir, valor):
    n = abrir(trocar=('data-proxima-em-s="5"', f'data-proxima-em-s="{valor}"'))
    n.andar(60000)
    n.visivel(False)
    n.visivel(True)
    n.andar(60000)
    assert n.pedidos == [] and n.aviso() is None


@pytest.mark.parametrize("valor,ms", [("1", 1000), ("3600", 3600000)], ids=["um", "3600"])
def test_navegador_atributo_inicial_nos_limites(abrir, valor, ms):
    n = abrir(trocar=('data-proxima-em-s="5"', f'data-proxima-em-s="{valor}"'))
    n.andar(ms - 100)
    assert n.pedidos == []
    n.andar(100, pedidos=1)


@pytest.mark.parametrize("trocar", [(' data-andamento-url="', ' data-outra="'), ('id="andamento"', 'id="outro"'),
                                    ('data-proxima-em-s="5"', 'data-outro="5"')],
                         ids=["sem_url", "sem_caixa", "sem_intervalo"])
def test_navegador_sem_url_ou_sem_caixa_nao_consulta(abrir, trocar):
    n = abrir(trocar=trocar)
    n.andar(60000)
    n.visivel(False)
    n.visivel(True)
    assert n.pedidos == [] and n.aviso() is None


GRANDE = "9007199254740992"                                               # 2**53: fora dos inteiros seguros do JavaScript
FALHAS = {
    "404_do_painel": {"status": 404, "tipo": "text/html; charset=utf-8", "corpo": "<h1>Página não encontrada</h1>"},
    "erro_500": {"status": 500, "tipo": "text/plain", "corpo": "erro"},
    "status_201": {"status": 201, "corpo": _resposta()},
    "status_204": {"status": 204, "corpo": ""},
    "rede_cortada": {"abortar": True, "corpo": ""},
    "json_quebrado": {"corpo": "{"},
    "html_com_200": {"tipo": "text/html; charset=utf-8", "corpo": "<h1>Entrar</h1>"},
    "lista": {"corpo": "[]"},
    "json_null": {"corpo": "null"},
    "numero": {"corpo": "5"},
    "terminado_texto": {"corpo": _resposta(terminado="false")},
    "terminado_um": {"corpo": _resposta(terminado=1)},
    "terminado_null": {"corpo": _resposta(terminado=None)},
    "terminado_ausente": {"corpo": _resposta(sem=("terminado",))},
    "rotulo_numero": {"corpo": _resposta(estado_rotulo=5)},
    "rotulo_null": {"corpo": _resposta(estado_rotulo=None)},
    "rotulo_ausente": {"corpo": _resposta(sem=("estado_rotulo",))},
    "chamadas_texto": {"corpo": _resposta(chamadas="4")},
    "chamadas_fracionaria": {"corpo": _resposta(chamadas=4.5)},
    "chamadas_negativa": {"corpo": _resposta(chamadas=-1)},
    "chamadas_null": {"corpo": _resposta(chamadas=None)},
    "chamadas_ausente": {"corpo": _resposta(sem=("chamadas",))},
    "chamadas_2_53": {"corpo": json.dumps(_resposta(chamadas=0)).replace('"chamadas": 0', '"chamadas": ' + GRANDE)},
    "chamadas_infinita": {"corpo": json.dumps(_resposta(chamadas=0)).replace('"chamadas": 0', '"chamadas": 1e400')},
    "com_erro_texto": {"corpo": _resposta(com_erro="2")},
    "com_erro_2_53": {"corpo": json.dumps(_resposta(com_erro=0)).replace('"com_erro": 0', '"com_erro": ' + GRANDE)},
    "com_erro_fracionaria": {"corpo": _resposta(com_erro=0.5)},
    "com_erro_negativa": {"corpo": _resposta(com_erro=-2)},
    "com_erro_null": {"corpo": _resposta(com_erro=None)},
    "com_erro_ausente": {"corpo": _resposta(sem=("com_erro",))},
    "custo_numero": {"corpo": _resposta(custo_texto=0.04)},
    "custo_ausente": {"corpo": _resposta(sem=("custo_texto",))},
    "ultima_null": {"corpo": _resposta(ultima_chamada_texto=None)},
    "ultima_numero": {"corpo": _resposta(ultima_chamada_texto=5)},
    "ultima_ausente": {"corpo": _resposta(sem=("ultima_chamada_texto",))},
    "proxima_zero": {"corpo": _resposta(proxima_em_s=0)},
    "proxima_negativa": {"corpo": _resposta(proxima_em_s=-5)},
    "proxima_fracionaria": {"corpo": _resposta(proxima_em_s=1.5)},
    "proxima_texto": {"corpo": _resposta(proxima_em_s="5")},
    "proxima_null_sem_terminar": {"corpo": _resposta(proxima_em_s=None)},
    "proxima_ausente_sem_terminar": {"corpo": _resposta(sem=("proxima_em_s",))},
    "proxima_acima_de_3600": {"corpo": _resposta(proxima_em_s=3601)},
}


@pytest.mark.parametrize("falha", list(FALHAS), ids=list(FALHAS))
def test_navegador_resposta_ruim_para_e_avisa(abrir, falha):
    n = abrir()
    n.fila = [FALHAS[falha]]
    n.andar(5000, pedidos=1)
    n.esperar_aviso()
    assert n.aviso() == {"texto": AVISO, "classe": "aviso", "papel": "status", "depois": "andamento"}
    assert n.valores() == INICIAIS                                        # nenhum cartão muda, nem os que seriam válidos
    n.andar(60000)
    n.visivel(False)
    n.visivel(True)
    n.andar(60000)
    assert len(n.pedidos) == 1
    assert n.pg.evaluate("() => document.querySelectorAll('#andamento-falhou').length") == 1


def test_navegador_proxima_no_limite_de_3600_segue(abrir):
    n = abrir()
    n.fila = [{"corpo": _resposta(proxima_em_s=3600)}]
    n.andar(5000, pedidos=1)
    n.andar(3599000)
    assert len(n.pedidos) == 1 and n.aviso() is None
    n.andar(1000, pedidos=2)


def test_navegador_terminado_com_qualquer_proxima_para_sem_aviso(abrir):
    n = abrir()
    n.fila = [{"corpo": _resposta(terminado=True, proxima_em_s="qualquer", estado_rotulo="Falhou")}]
    n.andar(5000, pedidos=1)
    n.esperar_valor("andamento-estado", "Falhou")
    n.andar(60000)
    assert len(n.pedidos) == 1 and n.aviso() is None


def test_navegador_rotulo_vazio_vale(abrir):
    """Um estado gravado vazio vira rótulo vazio no servidor (fatia 1); o script o escreve como veio."""
    n = abrir()
    n.fila = [{"corpo": _resposta(estado="", estado_rotulo="", terminado=True, proxima_em_s=None)}]
    n.andar(5000, pedidos=1)
    n.esperar_valor("andamento-estado", "")
    assert n.aviso() is None


def test_navegador_texto_com_marcacao_fica_texto(abrir):
    n = abrir()
    n.fila = [{"corpo": _resposta(estado_rotulo="<b>x</b>", estado="<b>x</b>", terminado=True, proxima_em_s=None)}]
    n.andar(5000, pedidos=1)
    n.esperar_valor("andamento-estado", "<b>x</b>")
    assert n.pg.evaluate("() => document.querySelectorAll('#andamento b').length") == 0


def test_navegador_sem_cartao_do_custo_nada_aparece(abrir):
    n = abrir(quem="auditor")
    assert n.valor("andamento-custo") is None
    n.fila = [{"corpo": _resposta(custo_usd=None, custo_texto=None)}, {"corpo": _resposta(custo_texto="US$ 9,99", chamadas=7)}]
    n.andar(5000, pedidos=1)
    n.esperar_valor("andamento-chamadas", "4")
    assert n.valor("andamento-custo") is None and n.aviso() is None
    n.andar(5000, pedidos=2)
    n.esperar_valor("andamento-chamadas", "7")
    assert n.valor("andamento-custo") is None and "US$" not in n.pg.inner_text("main") and n.aviso() is None


def test_navegador_custo_nulo_mantem_o_cartao(abrir):
    """Com o cartão do custo na página, um custo nulo na resposta deixa o cartão como estava."""
    n = abrir()
    n.fila = [{"corpo": _resposta(custo_usd=None, custo_texto=None)}]
    n.andar(5000, pedidos=1)
    n.esperar_valor("andamento-chamadas", "4")
    assert n.valor("andamento-custo") == "US$ 0,03" and n.aviso() is None


def test_navegador_url_vazia_nao_consulta(abrir):
    n = abrir(trocar=('data-andamento-url="/execucoes-pagas/pedidos/', 'data-andamento-url="" data-x="'))
    n.andar(60000)
    assert n.pedidos == [] and n.aviso() is None


@pytest.mark.parametrize("chamadas,com_erro", [(0, 0), (9007199254740991, 9007199254740991)], ids=["zero", "maior_seguro"])
def test_navegador_contadores_nos_limites_valem(abrir, chamadas, com_erro):
    n = abrir()
    n.fila = [{"corpo": _resposta(chamadas=chamadas, com_erro=com_erro)}]
    n.andar(5000, pedidos=1)
    n.esperar_valor("andamento-chamadas", str(chamadas))
    assert n.valor("andamento-com-erro") == str(com_erro) and n.aviso() is None


def test_navegador_chave_a_mais_e_ignorada(abrir):
    n = abrir()
    n.fila = [{"corpo": dict(_resposta(), outra_chave={"x": [1]})}]
    n.andar(5000, pedidos=1)
    n.esperar_valor("andamento-estado", RESPOSTA[0])
    assert n.aviso() is None
    n.andar(5000, pedidos=2)


def test_navegador_terminada_sem_proxima_vale(abrir):
    n = abrir()
    n.fila = [{"corpo": _resposta(terminado=True, estado_rotulo="Concluída", sem=("proxima_em_s",))}]
    n.andar(5000, pedidos=1)
    n.esperar_valor("andamento-estado", "Concluída")
    n.andar(60000)
    assert len(n.pedidos) == 1 and n.aviso() is None


def test_navegador_resposta_ruim_com_a_aba_escondida_avisa_na_hora(abrir):
    n = abrir()
    n.fila = [{"reter": True, "corpo": "{"}]
    n.andar(5000, pedidos=1)
    n.visivel(False)
    n.soltar()
    n.esperar_aviso()
    assert n.aviso()["texto"] == AVISO and n.valores() == INICIAIS
    n.visivel(True)
    n.andar(60000)
    assert len(n.pedidos) == 1
