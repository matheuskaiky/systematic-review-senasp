"""O <strong> de abertura de um aviso fica no fluxo do texto: nenhuma regra o transforma em bloco. Ele so fica em linha propria
quando o que vem depois ja e bloco (lista, paragrafo) ou uma quebra de linha; no meio de uma frase ("Evidencia nao localizada
no texto enviado." seguido da explicacao) e texto em negrito, e a frase nao quebra em tres linhas."""
import re
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parent.parent
PAINEL = RAIZ / "painel"
_STRONG_EM_BLOCO = re.compile(r"\.aviso[^{},]*\bstrong\b[^{]*\{[^}]*\bdisplay\s*:\s*block", re.S)


def _css():
    for p in sorted((PAINEL / "static").glob("*.css")) + sorted((RAIZ / "design" / "src").rglob("*.css")):
        yield p.relative_to(RAIZ).as_posix(), p.read_text(encoding="utf-8")


@pytest.mark.parametrize("css, esperado", [
    (".aviso > strong:first-child:not(.em-linha) { display: block; margin-bottom: .1rem; }", True),
    (".aviso > strong:first-child { display: block }", True),
    (".aviso strong{display:block}", True),
    (".aviso > strong:first-child:has(+ p, + ul) { display: block; }", True),
    (".aviso p { margin: .25rem 0 0; }", False),
    (".aviso > strong { font-weight: 700; }", False),
    (".outro > strong { display: block; }", False),
])
def test_detector_da_regra(css, esperado):
    assert bool(_STRONG_EM_BLOCO.search(css)) is esperado


def test_nenhum_css_poe_o_strong_do_aviso_em_bloco():
    achados = [onde for onde, texto in _css() if _STRONG_EM_BLOCO.search(texto)]
    assert achados == []


@pytest.mark.parametrize("arquivo,trecho", [
    ("artigos.html", '<strong class="em-linha">{{ fmt.numero(res.ocultos_llm) }}</strong> {{ fmt.pl(res.ocultos_llm, "artigo excluído pelo modelo está oculto", "artigos excluídos pelo modelo estão ocultos") }}'),
    ("literatura.html", '<strong class="em-linha">{{ fmt.numero(d.n_ocultos_llm) }}</strong> {{ fmt.pl(d.n_ocultos_llm, "artigo excluído pelo modelo está oculto", "artigos excluídos pelo modelo estão ocultos") }}'),
    ("triagem_escopo.html", '<strong class="em-linha">{{ fmt.numero(res.ocultos) }}</strong> {{ fmt.pl(res.ocultos, "item excluído pelo modelo está oculto", "itens excluídos pelo modelo estão ocultos") }}'),
    ("metodologia.html", '<strong class="em-linha">Antes de usar este texto</strong>: {{ m.ressalvas|length }}'),
])
def test_os_quatro_avisos_que_comecam_frase(arquivo, trecho):
    assert trecho in (PAINEL / "templates" / arquivo).read_text(encoding="utf-8")


def test_aviso_com_titulo_e_lista_continua_com_a_lista_logo_depois():
    """O caso que precisa de linha propria (titulo seguido de lista) a ganha da propria lista, que e bloco."""
    t = (PAINEL / "templates" / "validacao_item.html").read_text(encoding="utf-8")
    assert '<strong>Resposta não gravada</strong><ul>' in t
