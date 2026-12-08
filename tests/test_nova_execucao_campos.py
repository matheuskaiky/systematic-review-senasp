"""Página "Nova execução", aba Busca: os campos curtos de cada formulário de busca ganham o arranjo da triagem (um rótulo
curto, o campo e a regra em texto de ajuda abaixo, os números e o custo lado a lado na mesma grade de duas colunas; as
consultas livres num bloco próprio, na largura toda, fora da grade), e cada execução de entrada do download e da
classificação mostra o código numa linha e a descrição abaixo, sem partir a data e a hora no meio. Um formulário com
um só campo curto o mostra numa coluna da grade, não na largura toda."""
import hashlib
import re

import pytest

from test_painel import demo  # noqa: F401
from test_pagina_execucao_paga_nova import _entrar, _nunca_abre_o_data_real  # noqa: F401
from test_previa_execucao_paga import _csrf, _postar, _texto
from test_cartoes_baixar_classificar import B1, EXECUCOES, P1, W1, _pagina as _pagina_estadual
from test_consultas_livres_painel import _dar_permissao
from test_nova_execucao_tipos import PREENCHER, TIPOS, _secoes
from test_nova_execucao_ux56 import ROLAGEM, TELAS, _html, _medir

URL = "/nova-execucao"
ORDEM = [t for t, _, _ in TIPOS]
D = '{% if motivo %} disabled{% endif %}'
T_LIVRES = "Uma por linha. Cada uma recebe um código temporário LX ao executar."
MAX_PAGINAS = 3                                                         # o máximo de páginas das opções de teste
COM_LIVRES = ("academico", "buscar-literatura")


def _pagina(demo, tmp_path, concessao=True, livres=False, execucoes=None):  # noqa: F811
    """A página como a pessoa `maria` a vê, com ou sem concessão e com ou sem a permissão das consultas livres."""
    extra = {} if execucoes is None else {"execucoes": execucoes}
    cli, contas, ids, copia = _pagina_estadual(demo, tmp_path, concessao=concessao, **extra)
    _dar_permissao(contas, livres)
    _entrar(cli, "maria")
    return cli


# ---------------------------------------------------------------- 1. os blocos exatos

def _entrada(campo_id, nome, campo, ajuda, d, recuo="      "):
    return (f'{recuo}<div class="ep-entrada"><label for="{campo_id}">{nome}</label> {campo[:-1]} id="{campo_id}" '
            f'aria-describedby="{campo_id}-ajuda"{d}{campo[-1]} <p class="ep-ajuda" id="{campo_id}-ajuda">{ajuda}</p></div>')


# (id, rótulo, o campo com os atributos de hoje, na ordem de hoje, ajuda), na ordem do formulário
CAMPOS = {
    "academico": [("ac-paginas", "Páginas por termo", f'<input type="number" name="paginas" min="1" max="{MAX_PAGINAS}">',
                   f"De 1 a {MAX_PAGINAS}. Vazio vale {MAX_PAGINAS}.")],
    "buscar-literatura": [("li-limite", "Máximo de consultas", '<input type="number" name="limite" min="1">',
                           "Vazio vale todas.")],
    "busca-web": [("bw-limite", "Máximo de consultas", '<input type="number" name="limite" min="1" required>',
                   "Obrigatório.")],
    "pipeline-uf": [("pu-limite", "Máximo de itens por etapa", '<input type="number" name="limite" min="1" required>',
                     "Obrigatório."),
                    ("pu-custo", "Teto de custo da classificação (US$)",
                     '<input type="text" name="max_custo" inputmode="decimal" required>', "Obrigatório.")],
    "baixar": [("bx-limite", "Máximo de URLs", '<input type="number" name="limite" min="1" required>', "Obrigatório.")],
    "classificar": [("cl-limite", "Máximo de classificações", '<input type="number" name="limite" min="1" required>',
                     "Obrigatório."),
                    ("cl-custo", "Teto de custo da classificação (US$)",
                     '<input type="text" name="max_custo" inputmode="decimal" required>', "Obrigatório.")],
}
LIVRES_ID = {"academico": "ac-livres", "buscar-literatura": "li-livres"}


def _grade(tipo, d):
    """A grade exata do formulário: a abertura e o fechamento recuados como o resto do formulário, um campo por linha."""
    return ('    <div class="ep-grade">\n'
            + "".join(_entrada(i, n, c, a, d) + "\n" for i, n, c, a in CAMPOS[tipo])
            + "    </div>\n")


def _livres(tipo, d):
    """O bloco das consultas livres, fora da grade, no lugar da linha do campo de hoje."""
    i = LIVRES_ID[tipo]
    return (f'    <div class="ep-entrada"><label for="{i}">Consultas livres</label> <textarea name="consultas_livres" '
            f'rows="3" id="{i}" aria-describedby="{i}-ajuda"{d}></textarea> <p class="ep-ajuda" id="{i}-ajuda">{T_LIVRES}</p>'
            '</div>\n')


def _secao(cli, tipo):
    t = cli.get(f"{URL}?aba=busca&tipo={tipo}").text
    secoes = _secoes(t)
    assert len(secoes) == 1, len(secoes)
    return t, secoes[0]


VARIANTES = [(c, l) for c in (True, False) for l in (False, True)]
IDS_VAR = ["com-concessao", "com-concessao-livres", "sem-concessao", "sem-concessao-livres"]


@pytest.mark.parametrize("concessao, livres", VARIANTES, ids=IDS_VAR)
@pytest.mark.parametrize("tipo", ORDEM)
def test_blocos_exatos_de_cada_formulario(demo, tmp_path, tipo, concessao, livres):  # noqa: F811
    cli = _pagina(demo, tmp_path, concessao=concessao, livres=livres)
    t, s = _secao(cli, tipo)
    d = "" if concessao else " disabled"
    grade = _grade(tipo, d)
    assert s.count(grade) == 1, s
    assert s.count('<div class="ep-grade">') == 1
    tem_livres = livres and tipo in COM_LIVRES
    if tem_livres:
        bloco = _livres(tipo, d)
        assert s.count(bloco) == 1, s
        assert s.index(bloco) < s.index(grade)                                    # o texto livre antes dos números
        assert grade not in s.split(bloco)[0] and bloco not in grade              # fora da grade
    assert ('name="consultas_livres"' in s) == tem_livres
    assert s.count('class="ep-entrada"') == len(CAMPOS[tipo]) + tem_livres
    assert s.count('class="ep-ajuda"') == len(CAMPOS[tipo]) + tem_livres
    assert "ep-campo-curto" not in t
    for campo in re.findall(r"<(?:input|textarea)\b[^>]*\baria-describedby=[^>]*>", s):
        assert campo.endswith(' disabled>') == (not concessao), campo             # `disabled` por último, só sem concessão


def test_paginas_seguem_o_maximo_configurado(demo, tmp_path):  # noqa: F811
    """Com outro máximo de páginas nas opções (7), o atributo `max` e o texto de ajuda acompanham o valor configurado."""
    import dataclasses
    from test_formulario_estadual_painel import ESTADUAL
    from test_pagina_execucao_paga_nova import OPCOES, _conceder, _montar
    cli, contas, ids, _ = _montar(demo, tmp_path, opcoes=dataclasses.replace(OPCOES, max_paginas=7), estadual=ESTADUAL)
    _conceder(contas, ids["maria"])
    _entrar(cli, "maria")
    _, s = _secao(cli, "academico")
    grade = ('    <div class="ep-grade">\n'
             '      <div class="ep-entrada"><label for="ac-paginas">Páginas por termo</label> <input type="number" '
             'name="paginas" min="1" max="7" id="ac-paginas" aria-describedby="ac-paginas-ajuda"> '
             '<p class="ep-ajuda" id="ac-paginas-ajuda">De 1 a 7. Vazio vale 7.</p></div>\n'
             '    </div>\n')
    assert s.count(grade) == 1, s
    assert 'max="3"' not in s and "De 1 a 3" not in s


@pytest.mark.parametrize("livres", [False, True], ids=["sem-livres", "com-livres"])
@pytest.mark.parametrize("tipo", ORDEM)
def test_rotulo_e_ajuda_apontam_para_o_campo(demo, tmp_path, tipo, livres):  # noqa: F811
    cli = _pagina(demo, tmp_path, livres=livres)
    t, s = _secao(cli, tipo)
    blocos = re.findall(r'<div class="ep-entrada">(.*?)</div>', s)
    esperados = ([LIVRES_ID[tipo]] if livres and tipo in COM_LIVRES else []) + [c[0] for c in CAMPOS[tipo]]
    vistos = []
    for b in blocos:
        rot = re.search(r'<label for="([^"]+)">', b).group(1)
        campo = re.search(r'<(?:input|textarea) [^>]*\bid="([^"]+)" aria-describedby="([^"]+)"', b)
        ajuda = re.search(r'<p class="ep-ajuda" id="([^"]+)">', b).group(1)
        assert rot == campo.group(1) and campo.group(2) == ajuda == rot + "-ajuda", b
        assert t.count(f'id="{rot}"') == 1 and t.count(f'id="{ajuda}"') == 1
        vistos.append(rot)
    assert vistos == esperados


@pytest.mark.parametrize("concessao", [True, False], ids=["com-concessao", "sem-concessao"])
def test_nenhum_campo_curto_antigo_na_aba_busca(demo, tmp_path, concessao):  # noqa: F811
    cli = _pagina(demo, tmp_path, concessao=concessao, livres=True)
    for tipo in ORDEM:
        t = cli.get(f"{URL}?aba=busca&tipo={tipo}").text
        assert "ep-campo-curto" not in t, tipo
        for antigo in ("No máximo N", "(obrigatório)", "vazio vale", "Teto de custo da classificação, em US$",
                       "Consultas livres (uma por linha"):
            assert antigo not in t, (tipo, antigo)


# ---------------------------------------------------------------- 2. o resto de cada seção não muda

# Impressão digital de cada seção com os campos trocados por marcadores ("@LIVRES@" no lugar da linha das consultas livres,
# "@GRADE@" no lugar das linhas dos campos curtos, juntas) e o código de proteção do formulário trocado por "{csrf}",
# medida na marcação anterior a esta mudança: o resto da seção (conjuntos de opções, caixas, botões, a ordem deles e a
# posição dos campos) fica igual. As execuções de entrada voltam à marcação anterior (sem o `ep-opcao-corpo` e sem o
# `ep-quando`), conferida à parte na seção 3.
RESIDUO = {
    ('academico', True, False): "d049868abcdd18650b1cf4dc1cfeca06eb05753875d2a2339c7ccf7848ebb4d0",
    ('academico', True, True): "0635e0d069edb8c9b3035db6cf7ef417f47d78f81f551996fb98dfa5284481f5",
    ('academico', False, False): "86f213e386f525c497c44a1bf22ecf5aec0c96f92926101e5462606206cc7760",
    ('academico', False, True): "0f9ddb2e12b6097b003590c0ee8d19f5884cdfcb42967f92782786590a94392f",
    ('buscar-literatura', True, False): "8a270e338883fbdbf60837d246c2bd0fe1a6b31d2c80ffca2811e44d57e25e08",
    ('buscar-literatura', True, True): "dfaf8c02adc4543dd3d4511f1b5fb6c855a71a165565a1879d2ef60d28c5d532",
    ('buscar-literatura', False, False): "2d6f8154bf161abc04401da52adba4bc7dfe349b6c7ac52f0bd92135171dfe99",
    ('buscar-literatura', False, True): "74f3cec5019b049be14596a81f2456b7bd52d7b2f28c1df7d5d99391a3aafbeb",
    ('busca-web', True, False): "5f83341fece5f2afdc0c0d18e1945337e04b00dd14b36f1aca4e78a8f52d281f",
    ('busca-web', True, True): "5f83341fece5f2afdc0c0d18e1945337e04b00dd14b36f1aca4e78a8f52d281f",
    ('busca-web', False, False): "7aed25e9a07a5922a197f2d385ef1b3bf74fa03e4a18bc4e3462991ae3c29f01",
    ('busca-web', False, True): "7aed25e9a07a5922a197f2d385ef1b3bf74fa03e4a18bc4e3462991ae3c29f01",
    ('pipeline-uf', True, False): "9a5b676e718da63eae391766120b030618ac5c9b85f7de1b4a4a6625d573c626",
    ('pipeline-uf', True, True): "9a5b676e718da63eae391766120b030618ac5c9b85f7de1b4a4a6625d573c626",
    ('pipeline-uf', False, False): "f4627e328aeff1d48678f1dc9cc745a586fd03bb0eddc62372de14fdef7b2cce",
    ('pipeline-uf', False, True): "f4627e328aeff1d48678f1dc9cc745a586fd03bb0eddc62372de14fdef7b2cce",
    ('baixar', True, False): "b2f2e0080fbefd5fe401dc03b269a160d6530973ef89de59e9ee1f22267fb6be",
    ('baixar', True, True): "b2f2e0080fbefd5fe401dc03b269a160d6530973ef89de59e9ee1f22267fb6be",
    ('baixar', False, False): "61099c1765fb0cf381f30edadc45bbff043c58b2540dd3f33bb0ab7bd75bd0f8",
    ('baixar', False, True): "61099c1765fb0cf381f30edadc45bbff043c58b2540dd3f33bb0ab7bd75bd0f8",
    ('classificar', True, False): "985c25cdd1afb6da288579c957666abb5ca562e0867a62914e2dea0ad0b288b7",
    ('classificar', True, True): "985c25cdd1afb6da288579c957666abb5ca562e0867a62914e2dea0ad0b288b7",
    ('classificar', False, False): "936e0864b5131bbf87e046b852efe6d8b574539125f0602e44636ea662abde14",
    ('classificar', False, True): "936e0864b5131bbf87e046b852efe6d8b574539125f0602e44636ea662abde14",
}


def _residuo(s, csrf):
    s = s.replace('<fieldset class="ep-opcoes" data-escolha>', '<fieldset class="ep-opcoes">')   # o atributo das listas longas
    s = re.sub(r'    <div class="ep-grade">\n(?:      <div class="ep-entrada">[^\n]*</div>\n)+    </div>\n', "@GRADE@\n", s)
    s = re.sub(r'    <div class="ep-entrada">[^\n]*</div>\n', "@LIVRES@\n", s)
    s = re.sub(r'<span class="ep-quando">([^<]*)</span>', r"\1", s)
    s = re.sub(r'(name="de" value="[^"]*"(?: disabled)?>)<span class="ep-opcao-corpo">(.*?)</span></label>', r"\1\2</label>", s)
    return hashlib.sha256(s.replace(csrf, "{csrf}").encode("utf-8")).hexdigest()


@pytest.mark.parametrize("concessao, livres", VARIANTES, ids=IDS_VAR)
@pytest.mark.parametrize("tipo", ORDEM)
def test_resto_da_secao_igual(demo, tmp_path, tipo, concessao, livres):  # noqa: F811
    cli = _pagina(demo, tmp_path, concessao=concessao, livres=livres)
    _, s = _secao(cli, tipo)
    assert _residuo(s, _csrf(cli)) == RESIDUO[(tipo, concessao, livres)]


# ---------------------------------------------------------------- 3. as execuções de entrada

def _ladrilho(run_id, descricao, d=""):
    """A data e a hora da descrição (o fim dela, `DD/MM/AAAA HH:MM`) ficam num `<span class="ep-quando">`."""
    comeco, quando = descricao[:-16], descricao[-16:]
    return (f'<label class="ep-opcao"><input type="checkbox" name="de" value="{run_id}"{d}><span class="ep-opcao-corpo">'
            f'<span class="ep-termo">{run_id}</span><span>{comeco}<span class="ep-quando">{quando}</span></span></span></label>')


W2 = "20261203_235900_ffeedd"          # busca-web concluída perto da meia-noite: entrada do download
B2 = "20261201_090000_abc123"          # baixar concluída: entrada da classificação
MAIS = ((W2, "busca-web", "concluida", "2026-12-03T23:59:00+00:00", "2026-12-04T00:01:00+00:00"),
        (B2, "baixar", "concluida", "2026-12-01T09:00:00+00:00", "2026-12-01T09:30:00+00:00"))
LADRILHOS = {
    "baixar": [(W1, "busca-web · terminada em 05/12/2026 10:20"), (P1, "pipeline-uf · terminada em 04/12/2026 09:00"),
               (W2, "busca-web · terminada em 04/12/2026 00:01")],
    "classificar": [(B1, "baixar · terminada em 05/12/2026 12:30"), (P1, "pipeline-uf · terminada em 04/12/2026 09:00"),
                    (B2, "baixar · terminada em 01/12/2026 09:30")],
}


@pytest.mark.parametrize("concessao", [True, False], ids=["com-concessao", "sem-concessao"])
@pytest.mark.parametrize("tipo", ["baixar", "classificar"])
def test_ladrilhos_das_execucoes_de_entrada(demo, tmp_path, tipo, concessao):  # noqa: F811
    cli = _pagina(demo, tmp_path, concessao=concessao, execucoes=EXECUCOES + MAIS)
    _, s = _secao(cli, tipo)
    d = "" if concessao else " disabled"
    achados = re.findall(r'<label class="ep-opcao"><input type="checkbox" name="de" .*?</label>', s)
    assert len(achados) == len(LADRILHOS[tipo])
    assert achados == [_ladrilho(r, x, d) for r, x in LADRILHOS[tipo]], achados


# ---------------------------------------------------------------- 4. cada formulário ainda leva à sua prévia

@pytest.mark.parametrize("tipo", ORDEM)
def test_campos_com_id_chegam_a_previa(demo, tmp_path, tipo):  # noqa: F811
    from test_previa_execucao_paga import _estimativa
    cli, *_ = _pagina_estadual(demo, tmp_path, estimar=lambda a: _estimativa(1, 0.01))
    _, s = _secao(cli, tipo)
    for campo_id, _, campo, _ in CAMPOS[tipo]:
        nome = re.search(r'name="([^"]+)"', campo).group(1)
        assert re.search(rf'<input [^>]*name="{nome}"[^>]* id="{campo_id}"', s), campo_id      # o campo do envio tem o id
    [comando] = re.findall(r'<input type="hidden" name="comando" value="([^"]*)">', s)
    r = _postar(cli, [("comando", comando)] + PREENCHER[tipo])
    assert r.status_code == 200, _texto(r)[:400]
    assert f"python main.py {tipo} --banco vies" in _texto(r)


# ---------------------------------------------------------------- no navegador

MEDIR_CAMPOS = """() => { const ESTREITAR = false; const cor = v => { const s = document.createElement('span'); s.style.color = 'var(' + v + ')';
    document.body.appendChild(s); const c = getComputedStyle(s).color; s.remove(); return c; };
  const caixa = el => { const r = el.getBoundingClientRect(); return {top: r.top, bottom: r.bottom, left: r.left, right: r.right,
    width: r.width}; };
  const grade = document.querySelector('.ep-cartao .ep-grade');
  const entradas = [...document.querySelectorAll('.ep-cartao .ep-entrada')].map(e => {
    const l = e.querySelector('label'), c = e.querySelector('input, textarea'), a = e.querySelector('.ep-ajuda');
    const rl = caixa(l), rc = caixa(c), ra = caixa(a);
    return {id: c.id, naGrade: e.parentElement === grade, caixa: caixa(e), campo: rc,
            ordem: rl.bottom <= rc.top + 0.5 && rc.bottom <= ra.top + 0.5,
            fonteRot: parseFloat(getComputedStyle(l).fontSize), fonteAjuda: parseFloat(getComputedStyle(a).fontSize),
            corAjuda: getComputedStyle(a).color, pesoCampo: getComputedStyle(c).fontWeight};
  });
  const form = document.querySelector('.ep-cartao form');
  const re = /\\d\\d\\/\\d\\d\\/\\d{4} \\d\\d:\\d\\d/;
  const ladrilhos = [...document.querySelectorAll('.ep-cartao label.ep-opcao')].filter(l => l.querySelector('input[name="de"]'))
    .map(l => { const codigo = l.querySelector('.ep-termo'), desc = codigo.nextElementSibling;
      const w = document.createTreeWalker(desc, NodeFilter.SHOW_TEXT); let no = null;
      while (w.nextNode()) { if (re.test(w.currentNode.textContent)) { no = w.currentNode; break; } }
      const i = no ? no.textContent.search(re) : -1;
      let topos = [];
      if (no) { const r = document.createRange(); r.setStart(no, i); r.setEnd(no, i + 16);
        if (ESTREITAR) desc.style.width = (0.8 * r.getBoundingClientRect().width) + 'px';
        topos = [...r.getClientRects()].filter(x => x.width > 0).map(x => x.top); }
      return {texto: desc ? desc.textContent : null, topos, codigo: caixa(codigo), desc: desc ? caixa(desc) : null,
              sw: l.scrollWidth, cw: l.clientWidth};
    });
  return {suave: cor('--texto-suave'), rolagem: """ + ROLAGEM + """, form: form ? caixa(form) : null,
          grade: grade ? caixa(grade) : null, entradas, ladrilhos}; }"""


@pytest.mark.parametrize("largura, tema", TELAS)
@pytest.mark.parametrize("tipo", ORDEM)
def test_campos_no_navegador(demo, tmp_path, largura, tema, tipo):  # noqa: F811
    cli = _pagina(demo, tmp_path, livres=True)
    m = _medir(_html(cli, f"{URL}?aba=busca&tipo={tipo}"), largura, tema, MEDIR_CAMPOS)
    es = m["entradas"]
    na_grade = [e for e in es if e["naGrade"]]
    assert [e["id"] for e in na_grade] == [c[0] for c in CAMPOS[tipo]], es
    for e in es:
        assert e["ordem"], e                                                     # rótulo, campo e ajuda abaixo
        assert e["fonteAjuda"] < e["fonteRot"] and e["corAjuda"] == m["suave"], e
        assert e["pesoCampo"] == "400", e                                         # o texto digitado não fica em negrito
        assert e["campo"]["width"] >= 0.9 * e["caixa"]["width"], e
    if len(na_grade) == 1:                                                       # um campo só: uma coluna da grade
        [a] = na_grade
        if largura == 1366:
            assert 0.40 * m["form"]["width"] <= a["caixa"]["width"] <= 0.55 * m["form"]["width"], (a, m["form"])
        else:
            assert abs(a["caixa"]["width"] - m["form"]["width"]) <= 1, (a, m["form"])
    if len(na_grade) == 2:
        a, b = na_grade
        if largura == 1366:                                                      # duas colunas: lado a lado
            assert round(a["caixa"]["top"]) == round(b["caixa"]["top"]) and a["caixa"]["right"] < b["caixa"]["left"], es
        else:                                                                    # uma coluna: um abaixo do outro
            assert round(a["caixa"]["left"]) == round(b["caixa"]["left"]) and b["caixa"]["top"] >= a["caixa"]["bottom"], es
    for e in es:
        if not e["naGrade"]:                                                     # as consultas livres: a largura toda
            assert e["id"] == {"academico": "ac-livres", "buscar-literatura": "li-livres"}[tipo]
            assert abs(e["caixa"]["width"] - m["form"]["width"]) <= 1, (e, m["form"])
    assert m["rolagem"] <= 0, m


@pytest.mark.parametrize("largura, tema", TELAS)
@pytest.mark.parametrize("tipo", ["baixar", "classificar"])
def test_ladrilhos_no_navegador(demo, tmp_path, largura, tema, tipo):  # noqa: F811
    cli = _pagina(demo, tmp_path, execucoes=EXECUCOES + MAIS)
    m = _medir(_html(cli, f"{URL}?aba=busca&tipo={tipo}"), largura, tema, MEDIR_CAMPOS)
    ls = m["ladrilhos"]
    assert [x["texto"] for x in ls] == [d for _, d in LADRILHOS[tipo]], ls
    for x in ls:
        assert x["topos"] and max(x["topos"]) - min(x["topos"]) < 1, x            # data e hora numa linha só
        assert x["codigo"]["bottom"] <= x["desc"]["top"] + 0.5, x                 # o código acima da descrição
        assert x["sw"] <= x["cw"], x                                              # nada rola para o lado
    assert m["rolagem"] <= 0, m


@pytest.mark.parametrize("tema", ["light", "dark"])
@pytest.mark.parametrize("tipo", ["baixar", "classificar"])
def test_data_inteira_mesmo_numa_descricao_estreita(demo, tmp_path, tema, tipo):  # noqa: F811
    """Com a descrição mais estreita que a própria data e hora (80% da largura delas), a data e a hora seguem numa linha:
    nunca se partem no espaço entre a data e a hora."""
    cli = _pagina(demo, tmp_path, execucoes=EXECUCOES + MAIS)
    m = _medir(_html(cli, f"{URL}?aba=busca&tipo={tipo}"), 390, tema,
               MEDIR_CAMPOS.replace("const ESTREITAR = false;", "const ESTREITAR = true;", 1))
    ls = m["ladrilhos"]
    assert [x["texto"] for x in ls] == [d for _, d in LADRILHOS[tipo]], ls
    for x in ls:
        assert x["topos"] and max(x["topos"]) - min(x["topos"]) < 1, x
