"""Paleta: um acento de marca, um acento solido para preenchimento (botao principal, item ativo) e cor so para estado. Os cinco
matizes por area convergem para o acento; o menu nao muda de cor por area; superficie, botao, selo, cartao e marca sem gradiente
(ficam so os gradientes com funcao: a sombra de rolagem da tabela e o fundo em duas colunas do layout)."""
import re
import sys
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ / "design" / "tools"))
import tokens as T  # noqa: E402

PAINEL_CSS = (RAIZ / "painel" / "static" / "painel.css").read_text(encoding="utf-8")

# token: (claro, escuro)
VALORES = {
    "--fundo": ("#f5f5f7", "#111113"), "--superficie": ("#ffffff", "#1c1c1e"), "--superficie-subtil": ("#f5f5f7", "#2c2c2e"),
    "--superficie-elevada": ("#ffffff", "#2c2c2e"),
    "--texto": ("#1d1d1f", "#f5f5f7"), "--texto-suave": ("#515154", "#d1d1d6"), "--texto-mutado": ("#68686d", "#a6a6ab"),
    "--texto-botao": ("#ffffff", "#ffffff"),
    "--borda": ("#e8e8ed", "#38383a"), "--borda-forte": ("#d2d2d7", "#48484a"), "--borda-controle": ("#86868b", "#8e8e93"),
    "--acento": ("#0066cc", "#2997ff"), "--acento-fundo": ("#e8f1fc", "#0f2a45"), "--acento-borda": ("#bcd5f3", "#1d4a78"),
    "--acento-solido": ("#0066cc", "#0071e3"), "--acento-solido-hover": ("#005ab4", "#0063c8"),
    "--acento-solido-ativo": ("#00509f", "#0058b1"),
    "--inclusao": ("#1a7f37", "#32d74b"), "--inclusao-fundo": ("#e8f5ec", "#11301a"), "--inclusao-borda": ("#c2e4cd", "#1e5a2d"),
    "--ok": ("#1a7f37", "#32d74b"), "--ok-fundo": ("#e8f5ec", "#11301a"),
    "--exclusao": ("#b4440a", "#ff9f64"), "--exclusao-fundo": ("#fdeee4", "#35200f"), "--exclusao-borda": ("#f4cfb9", "#6a3d1b"),
    "--duvida": ("#8a5300", "#ffd60a"), "--duvida-fundo": ("#fff4dc", "#33290a"), "--duvida-fundo-suave": ("#fff4dc", "#33290a"),
    "--duvida-borda": ("#f0dba6", "#66530f"),
    "--alerta": ("#8a5300", "#ffd60a"), "--alerta-fundo": ("#fff4dc", "#33290a"),
    "--perigo": ("#d70015", "#ff6961"), "--perigo-fundo": ("#fdecee", "#3a1618"),
    "--st-anunciado": ("#5143c4", "#a8a2ff"), "--st-anunciado-fundo": ("#eeecfc", "#24214a"),
    "--st-em_estudo": ("#0a6f80", "#5fd3e6"), "--st-em_estudo-fundo": ("#e3f4f7", "#0f2f35"),
    "--fill": ("#ececf0", "#2c2c2e"), "--fill-2": ("#e3e3e8", "#3a3a3c"),
    "--foco": ("#0066cc", "#2997ff"),
}
# a funcao fica: o realce do trecho citado e o mapa de calor nao mudam
INALTERADOS = {"--marca": ("#f9efb5", "#4a4219"), "--marca-borda": ("#cfae20", "#e6c93a"), "--marca-aprox": ("#d3e0fb", "#1b2a55"),
               "--calor-1": ("#cdeeea", "#143a3a"), "--calor-4": ("#0b6560", "#8de6da")}


@pytest.mark.parametrize("token", sorted({**VALORES, **INALTERADOS}))
@pytest.mark.parametrize("i, tema", [(0, "claro"), (1, "escuro")])
def test_valor_do_token(token, i, tema):
    assert T.valor(token, tema).lower() == {**VALORES, **INALTERADOS}[token][i]


@pytest.mark.parametrize("tom", T.TONS)
@pytest.mark.parametrize("tema", ["claro", "escuro"])
def test_os_matizes_de_area_convergem_para_o_acento(tom, tema):
    v = lambda t: T.valor(t, tema).lower()  # noqa: E731
    assert v(f"--tom-{tom}-tx") == v("--acento") and v(f"--tom-{tom}-fundo") == v("--acento-fundo")
    assert v(f"--tom-{tom}-borda") == v("--acento-borda") and v(f"--tom-{tom}-solido") == v("--acento-solido")
    assert v(f"--tom-{tom}-solido-tx") == v("--texto-botao")


def test_pares_de_contraste():
    assert ("--texto-botao", "--acento-solido") in T.TEXTO_45 + T.PROPRIOS_45
    assert ("--texto-botao", "--acento") not in T.TEXTO_45 + T.PROPRIOS_45       # o texto branco vai so sobre o acento solido
    assert ("--acento-solido", "--superficie") in T.COMPONENTE_3 + T.PROPRIOS_3
    assert ("--acento-solido", "--fundo") in T.COMPONENTE_3 + T.PROPRIOS_3
    assert T.relatorio(verbose=False) == []


# ---------------- CSS publicado ----------------
def _blocos_de_tema(css):
    """Os quatro lugares de troca de tema e a impressao, cada um com o texto de suas declaracoes."""
    def bloco(inicio, texto):
        i = texto.index(inicio)
        j, nivel = texto.index("{", i), 0
        for k in range(j, len(texto)):
            nivel += {"{": 1, "}": -1}.get(texto[k], 0)
            if nivel == 0:
                return texto[j:k + 1]
    return {"claro": bloco(":root {", css), "escuro_sistema": bloco("@media (prefers-color-scheme: dark)", css),
            "botao_escuro": bloco('[data-theme="dark"]', css), "botao_claro": bloco('[data-theme="light"]', css),
            "impressao": bloco("@media print", css)}


@pytest.mark.parametrize("token", ["--acento-solido", "--acento-solido-hover", "--acento-solido-ativo", "--fill", "--fill-2"])
def test_tokens_novos_nos_quatro_lugares_e_na_impressao(token):
    for nome, texto in _blocos_de_tema(PAINEL_CSS).items():
        if nome == "impressao":
            continue
        assert f"{token}:" in texto, (token, nome)


_FUNDO_ACENTO = re.compile(r"background(?:-color)?\s*:[^;}]*var\(--acento\)")


@pytest.mark.parametrize("css, achou", [
    (".x { background: var(--acento); }", True), (".x { background-color: var(--acento) }", True),
    (".x { background: var(--mt-solido, var(--acento)); }", True),
    (".x { background: var(--acento-solido); }", False), (".x { background: var(--acento-fundo); }", False),
    (".x { box-shadow: 0 0 0 2px var(--acento); }", False), (".x { color: var(--acento); }", False),
])
def test_detector_de_fundo_no_acento(css, achou):
    assert bool(_FUNDO_ACENTO.search(css)) is achou


def test_preenchimento_usa_o_acento_solido():
    """Texto branco sobre var(--acento) reprova no escuro (3,02:1): todo fundo cheio de acento usa --acento-solido."""
    for nome in ("painel", "analises", "classificadores", "metodologia", "relevancia", "solucoes", "triagem_escopo"):
        css = (RAIZ / "painel" / "static" / f"{nome}.css").read_text(encoding="utf-8")
        assert _FUNDO_ACENTO.findall(css) == [], nome


def test_menu_nao_usa_matiz_de_area():
    regras = re.findall(r"([^{}]*\.menu[^{}]*)\{([^}]*)\}", PAINEL_CSS)
    # o menu e o sujeito do seletor; `.layout:has(.menu-lista ...) main > h1` e a regra do titulo da pagina, nao do menu
    do_menu = [s for s, d in regras if "--tom-" in d and any(re.search(r"\.menu", re.sub(r":has\([^()]*(?:\([^()]*\)[^()]*)*\)", "", x))
                                                             for x in s.split(","))]
    assert [s.strip()[:60] for s in do_menu] == []
    for suf in ("fundo", "tx", "solido"):
        valores = set(re.findall(rf"--menu-(?:{'|'.join(T.TONS)})-{suf}:\s*([^;]+);", _blocos_de_tema(PAINEL_CSS)["claro"]))
        assert len(valores) == 1, (suf, valores)                                 # nenhuma cor identifica a area


# ---------------- gradiente so por funcao ----------------
def _gradientes(css):
    return re.findall(r"(?:repeating-)?(?:linear|radial|conic)-gradient\(", css)


def test_painel_css_so_tem_os_gradientes_com_funcao():
    """Ficam: o fundo em duas colunas de `.layout` (1), a sombra de rolagem de `.tabela-rolavel` (4 camadas) e o contorno luminoso
    do campo e do botão principal (`32_aro.css`, 2, D197), mais os da tela de entrada (`65_login.css`, que muda em outro item).
    Cada um que fica traz o comentario 'funcao:' na fonte."""
    fontes = {p.name: p.read_text(encoding="utf-8") for p in sorted((RAIZ / "design" / "src" / "painel").glob("*.css"))}
    fora_do_login = {n: len(_gradientes(t)) for n, t in fontes.items() if n != "65_login.css" and _gradientes(t)}
    assert fora_do_login == {"20_layout.css": 1, "30_componentes.css": 4, "32_aro.css": 2}
    for n in fora_do_login:
        for m in re.finditer(r"[^;{}]*gradient\([^;]*;", fontes[n]):
            antes = fontes[n][max(0, m.start() - 300):m.end() + 200]
            assert "funcao:" in antes or "função:" in antes, (n, m.group(0)[:80])
