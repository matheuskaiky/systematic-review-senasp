"""Menu lateral do painel: três grupos de links, na ordem em que o pesquisador trabalha.

Só apresentação: nenhuma rota é criada ou removida aqui. `grupos(caminho, em_fila)` devolve, para o caminho da página atual, os
grupos com cada link marcado como atual (vira `aria-current="page"`) e o grupo que contém a página atual marcado como aberto.
Um achado ou um artigo aberto pela fila de revisão (`?fila=1`) marca a fila ("Revisar achados", "Triar artigos"), não a lista.
"""
from urllib.parse import unquote, urlsplit

# (endereço, texto, prefixo que também marca o link como atual, prefixos de outro link que NÃO contam)
_GRUPOS = (
    ("inicio", "Início", (
        ("/", "Início", None, ()),
    )),
    ("secretarias", "Secretarias estaduais", (
        ("/estados", "Estados", "/estados", ()),
        ("/achados", "Achados", "/achados", ()),
        ("/solucoes", "Soluções conhecidas", "/solucoes", ()),
        ("/buscar-texto", "Buscar no texto", "/buscar-texto", ()),
    )),
    ("literatura", "Literatura", (
        ("/literatura/artigos", "Obras", "/literatura/artigos", ()),
        ("/literatura/buscar", "Buscar", "/literatura/buscar", ()),
        ("/literatura/prisma", "PRISMA", "/literatura/prisma", ()),
        ("/termos", "Termos", "/termos", ()),
        ("/literatura", "Visão da literatura", None, ()),
    )),
    ("analises", "Análises", (
        ("/observatorio", "Observatório", "/observatorio", ()),
        ("/analises", "Análises", "/analises", ()),
        ("/triagem-escopo", "Qualidade do modelo", "/triagem-escopo", ()),
        ("/acompanhar", "Acompanhar execuções", "/acompanhar", ()),
    )),
    ("auditoria", "Auditoria", (
        ("/execucoes", "Execuções", "/execucoes", ("/execucoes/comparar",)),
        ("/metodologia", "Metodologia", "/metodologia", ()),
        ("/sobre", "Glossário", "/sobre", ()),
    )),
)


def _sob(caminho, prefixo):
    return caminho == prefixo or caminho.startswith(prefixo + "/")


def _atual(caminho, href, prefixo, excecoes):
    if caminho == href:
        return True
    return bool(prefixo) and _sob(caminho, prefixo) and not any(_sob(caminho, e) for e in excecoes)


# só para administradores: as telas de administração (antes só pelo link "Administração" do topo)
_ADMIN = ("administracao", "Administração", (
    ("/admin/usuarios", "Usuários", "/admin/usuarios", ()),
    ("/admin/grupos", "Permissões por grupo", "/admin/grupos", ()),
    ("/admin/divulgacao", "Divulgação pública", "/admin/divulgacao", ()),
    ("/admin/auditoria", "Registro de administração", "/admin/auditoria", ()),
    ("/estatisticas-usuarios", "Atividade dos revisores", "/estatisticas-usuarios", ()),
))

# as telas só da Tarefa 1 (secretarias, páginas baixadas e achados): no banco `vies` sem dados estaduais (nenhuma linha em resultados_web) saem do menu e, exceto /buscar-texto, não existem nele (SO_TAREFA_1_FORA_DO_VIES); com dados estaduais, aparecem como nos outros bancos
SO_TAREFA_1 = frozenset({"/estados", "/achados", "/revisao/achados", "/classificadores", "/execucoes/comparar", "/solucoes",
                         "/buscar-texto"})
SO_TAREFA_1_FORA_DO_VIES = SO_TAREFA_1 - {"/buscar-texto"}
CAMINHO_SEM_ROTA = "/__sem_rota__"


def fora_do_vies(caminho: str) -> bool:
    """Indica se o caminho pertence às telas da Tarefa 1 que não existem no banco vies."""
    c = unquote(urlsplit(str(caminho or "")).path)
    c = c[:-1] if c.endswith("/") and len(c) > 1 else c
    return any(_sob(c, h) for h in SO_TAREFA_1_FORA_DO_VIES)

# as telas só do banco `vies`: saem do menu nos outros bancos
SO_VIES = frozenset({"/validacao", "/observatorio", "/termos"})

# na fila de revisão, a página de um item conta como a página da fila
_FILAS = (("/achados", "/revisao/achados"), ("/literatura/artigos", "/literatura/triagem"))

# ações que cada fila exige além de abrir a página (decisão de triagem ou de revisão)
ACOES_DOS_ITENS = {
    "/literatura/triagem": ("POST", "/literatura/artigos/1/triar"),
    "/revisao/achados": ("POST", "/achados/1/verificar"),
}


def pode_seguir(href, pode):
    """Informa se o usuário tem permissão para seguir o endereço dado.

    Aceita apenas caminhos internos absolutos (começando com `/` e não `//`). Decodifica percent-escapes
    e ignora parâmetros ou âncoras. Consulta primeiro o método GET e, para filas de decisão, a ação
    exigida em ACOES_DOS_ITENS.
    """
    if not isinstance(href, str) or not href.startswith("/") or href.startswith("//"):
        return False
    caminho = unquote(urlsplit(href).path)
    if not pode("GET", caminho):
        return False
    if caminho in ACOES_DOS_ITENS:
        return bool(pode(*ACOES_DOS_ITENS[caminho]))
    return True


VISTAS = (
    ("Execuções", (("/execucoes", "Execuções"), ("/chamadas", "Chamadas"), ("/execucoes/comparar", "Comparar"))),
    ("Qualidade do modelo", (("/triagem-escopo", "Triagem de escopo pelo modelo"), ("/validacao", "Validação humana da triagem"), ("/classificadores", "Comparação de classificadores"))),
    ("Achados", (("/achados", "Achados"), ("/revisao/achados", "Revisar achados"))),
    ("Obras", (("/literatura/artigos", "Artigos"), ("/literatura/triagem", "Triar artigos"), ("/literatura/matriz", "Matriz de revisão"), ("/literatura/referencias", "Referências"))),
)
_OUTRAS_VISTAS = {
    grupo_vistas[0][0]: tuple(h for h, _ in grupo_vistas[1:])
    for _, grupo_vistas in VISTAS
    if len(grupo_vistas) > 1
}


def _visivel_no_banco(href, banco, dados_estaduais=False):
    if banco == "vies" and not dados_estaduais and href in SO_TAREFA_1:
        return False
    if banco != "vies" and href in SO_VIES:
        return False
    return True


def _visivel(href, banco, pode, dados_estaduais=False):
    if not _visivel_no_banco(href, banco, dados_estaduais):
        return False
    if pode is not None and not pode_seguir(href, pode):
        return False
    return True


def vistas(caminho, banco="real", pode=None, dados_estaduais=False):
    """Devolve `{nome, itens}` com as vistas visíveis da página atual, ou `None` se não houver barra."""
    caminho = (caminho.rstrip("/") or "/") if caminho else ""
    if not caminho:
        return None
    for nome, grupo_vistas in VISTAS:
        hrefs = {h for h, _ in grupo_vistas}
        if caminho not in hrefs:
            continue
        if not _visivel(caminho, banco, pode, dados_estaduais):
            return None
        itens = [
            {"href": h, "texto": t, "atual": h == caminho}
            for h, t in grupo_vistas
            if _visivel(h, banco, pode, dados_estaduais)
        ]
        return {"nome": nome, "itens": itens} if len(itens) >= 2 else None
    return None


def grupos(caminho, em_fila=False, admin=False, banco="real", pode=None, dados_estaduais=False, execucao_paga=False):
    """Lista de {id, nome, aberto, itens: [{href, texto, atual}]} para o `caminho` (ex.: `/estados/SP`) da página atual.
    No banco `vies` sem dados estaduais (`dados_estaduais` falso), sem as telas de `SO_TAREFA_1`; nos outros, sem as de `SO_VIES`. Com `pode`, filtra por permissão."""
    caminho = (caminho.rstrip("/") or "/") if caminho else ""          # sem caminho conhecido: nenhum link atual
    if em_fila:
        caminho = next((fila for lista, fila in _FILAS if _sob(caminho, lista)), caminho)
    saida = []
    for id_, nome, itens in _GRUPOS + ((_ADMIN,) if admin else ()):
        if execucao_paga and id_ == "literatura":
            itens_iter = []
            for item in itens:
                itens_iter.append(item)
                if item[0] == "/termos":
                    itens_iter.append(("/nova-execucao", "Nova execução", "/nova-execucao", ()))
        else:
            itens_iter = itens
        marcados = []
        for h, t, p, ex in itens_iter:
            if not _visivel(h, banco, pode, dados_estaduais):
                continue
            atual = _atual(caminho, h, p, ex) or any(
                _visivel_no_banco(outro, banco, dados_estaduais) and _sob(caminho, outro)
                for outro in _OUTRAS_VISTAS.get(h, ())
            )
            marcados.append({"href": h, "texto": t, "atual": atual})
        if not marcados:
            continue
        saida.append({"id": id_, "nome": nome, "aberto": any(i["atual"] for i in marcados), "itens": marcados})
    return saida


def enderecos():
    """Todos os endereços linkados no menu (para os testes conferirem que nenhuma rota ficou de fora)."""
    return [h for _, _, itens in _GRUPOS for h, *_ in itens]
