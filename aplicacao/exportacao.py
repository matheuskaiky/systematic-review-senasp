from collections import OrderedDict
from io import BytesIO
import re
import pandas as pd

from aplicacao import rotulagem as RT
from dominio import casos_estaduais as CE, referencias_busca as RB
from dominio import auditoria_negativos as AN
from dominio.planilha import celula_segura
from dominio.catalogo import SIGNIFICADO_COLUNAS, STATUS_LEITURA_PADRAO, validar_leitura


def montar_tabelas(repo, ufs):
    return _com_resumo_uf(repo.tabelas_para_exportacao(), ufs)


def montar_tabelas_painel(leitura, ufs):
    """As mesmas abas de `montar_tabelas`, lidas pelo painel (SQLite ou PostgreSQL) para o download pelo navegador."""
    brutas = leitura.tabelas_para_exportacao()
    return _com_resumo_uf({aba: pd.DataFrame.from_records(linhas, columns=colunas, coerce_float=True)
                           for aba, (colunas, linhas) in brutas.items()}, ufs)


def _com_resumo_uf(tabelas, ufs):
    resumo = tabelas.pop("Resumo_UF_bruto")
    todas = pd.DataFrame({"uf": list(ufs), "nome": list(ufs.values())})
    tabelas["Resumo_UF"] = todas.merge(resumo, on="uf", how="left").fillna(0)   # includes states with no findings
    return tabelas


def tabelas_rotulagem(plano, status_validos):
    """Planilhas da rotulagem mínima: {nome do arquivo .xlsx: {aba: DataFrame}} (aba de dados mais a aba LEIA-ME) para o exportador,
    e {nome do .csv: DataFrame} da auditoria em `csvs`. Só as partes com linhas aparecem. Devolve (planilhas, csvs)."""
    leiame = lambda linhas: pd.DataFrame({"LEIA-ME": linhas})
    planilhas, csvs = {}, {}
    if plano["achados"]["linhas"]:
        planilhas[RT.ARQ_ACHADOS] = {"Achados": pd.DataFrame(plano["achados"]["linhas"]),
                                     "LEIA-ME": leiame(RT.leiame_achados(plano, status_validos))}
    if plano["triagem"]["linhas"]:
        planilhas[RT.ARQ_TRIAGEM] = {"Triagem": pd.DataFrame(plano["triagem"]["linhas"]), "LEIA-ME": leiame(RT.leiame_triagem(plano))}
    h4 = plano["triagem"]["h4"]
    if h4 and h4["linhas"]:
        planilhas[RT.ARQ_TRIAGEM_H4] = {"Triagem": pd.DataFrame(h4["linhas"]), "LEIA-ME": leiame(RT.leiame_triagem(plano, h4=True))}
    if plano["auditoria"]["linhas"]:
        csvs[RT.ARQ_AUDITORIA] = pd.DataFrame(plano["auditoria"]["linhas"], columns=list(AN.COLUNAS_AMOSTRA))
    return planilhas, csvs


def planilhas_referencias(catalogo, modelo, categorias, eixos):
    """Retorna um OrderedDict aba -> DataFrame com as abas do modelo informado."""
    abas = OrderedDict()
    headers = [c for c, _ in modelo.colunas]

    for nome_aba, filtro in modelo.abas:
        if filtro == "brasil":
            filtrados = [r for r in catalogo if r["pais_escopo"] == "Brasil"]
        elif filtro == "internacional":
            filtrados = [r for r in catalogo if r["pais_escopo"] == "Internacional"]
        elif isinstance(filtro, tuple) and filtro[0] == "categoria":
            filtrados = [r for r in catalogo if r["categoria"] == filtro[1]]
        else:
            filtrados = list(catalogo)

        linhas_aba = [{cabecalho: r[campo] for cabecalho, campo in modelo.colunas} for r in filtrados]
        abas[nome_aba] = pd.DataFrame(linhas_aba, columns=headers)

    abas["Legenda"] = pd.DataFrame(
        [{"Categoria": k, "Descricao": v} for k, v in categorias.items()],
        columns=["Categoria", "Descricao"],
    )

    abas["Indice_Tematico"] = pd.DataFrame(
        [{"Eixo tematico": k, "Topicos relacionados": v} for k, v in eixos.items()],
        columns=["Eixo tematico", "Topicos relacionados"],
    )

    if modelo.explicar_colunas:
        abas["Colunas"] = pd.DataFrame(
            [{"Coluna": c, "Significado": SIGNIFICADO_COLUNAS.get(c, "")} for c in headers],
            columns=["Coluna", "Significado"],
        )

    return abas


_ESTILO_CABECALHO = "background-color: #4472C4; color: #FFFFFF; font-weight: bold; vertical-align: top"
# cabecalho do modelo ampliado de referencias: negrito, centralizado no topo, borda fina, sem fundo
ESTILO_CABECALHO_REFERENCIAS = "font-weight: bold; text-align: center; vertical-align: top; border-style: solid; border-width: 1px"


def _letra_da_coluna(n):
    """1 -> A, 26 -> Z, 27 -> AA (o nome da coluna no Excel)."""
    letras = ""
    while n:
        n, resto = divmod(n - 1, 26)
        letras = chr(65 + resto) + letras
    return letras


def planilha_xlsx(abas, larguras=None, estilo_cabecalho=_ESTILO_CABECALHO):
    """As abas (nome -> DataFrame) num arquivo .xlsx em memoria, na ordem recebida, com as celulas de texto pela regra C3
    (download pelo painel e comando exportar-referencias: o mesmo arquivo). `larguras` (aba -> larguras das colunas, na
    ordem) formata a aba como os modelos de planilha: o cabecalho (`estilo_cabecalho`, em CSS; por padrao azul com letra
    branca em negrito), as larguras, a primeira linha congelada e o filtro automatico."""
    saida = BytesIO()
    with pd.ExcelWriter(saida) as w:
        for nome_aba, df in abas.items():
            if larguras and nome_aba in larguras:      # cabecalho como no modelo de planilha
                df.map(celula_segura).style.map_index(lambda _: estilo_cabecalho, axis=1).to_excel(w, sheet_name=nome_aba, index=False)
            else:
                df.map(celula_segura).to_excel(w, sheet_name=nome_aba, index=False)
            if larguras and nome_aba in larguras:
                folha = w.sheets[nome_aba]
                for i, largura in enumerate(larguras[nome_aba], start=1):
                    folha.column_dimensions[_letra_da_coluna(i)].width = largura
                folha.freeze_panes = "A2"
                folha.auto_filter.ref = f"A1:{_letra_da_coluna(len(df.columns))}{len(df) + 1}"
    return saida.getvalue()


def planilha_referencias_busca(linhas, eixos):
    """O arquivo no formato do modelo ampliado de referencias: a aba "Referências ampliadas" (as 11 colunas do modelo, o
    ano como texto) e a aba "Esquema de exploração" com os eixos e as perguntas, com o cabecalho, as larguras, a primeira
    linha congelada e o filtro do modelo."""
    abas = OrderedDict()
    abas[RB.ABA_REFERENCIAS] = pd.DataFrame([{**l, "Ano": None if l["Ano"] is None else str(l["Ano"])} for l in linhas],
                                            columns=list(RB.COLUNAS))
    abas[RB.ABA_ESQUEMA] = pd.DataFrame(list(eixos.items()), columns=list(RB.COLUNAS_ESQUEMA))
    return planilha_xlsx(abas, {RB.ABA_REFERENCIAS: RB.LARGURAS, RB.ABA_ESQUEMA: RB.LARGURAS_ESQUEMA},
                         ESTILO_CABECALHO_REFERENCIAS)


def planilha_referencias_colunas(linhas, colunas, textos_consultas):
    """O download "Colunas selecionadas": a aba "Referências" com as `colunas` escolhidas na tela, na ordem dela, cada
    celula como texto (`referencias_busca.valor_texto`), com o cabecalho, as larguras, a primeira linha congelada e o
    filtro."""
    abas = OrderedDict()
    abas[RB.ABA_COLUNAS] = pd.DataFrame([[RB.valor_texto(l, c, textos_consultas) for c in colunas] for l in linhas],
                                        columns=list(colunas))
    return planilha_xlsx(abas, {RB.ABA_COLUNAS: tuple(RB.LARGURA_DA_COLUNA[c] for c in colunas)}, ESTILO_CABECALHO_REFERENCIAS)


def planilha_casos_estaduais(linhas, ufs, tecnologias, status):
    """O arquivo no modelo "Casos Estaduais" (D112): a aba dos casos e a do resumo por UF, formatadas como o modelo."""
    abas = OrderedDict()
    abas[CE.ABA_CASOS] = pd.DataFrame(CE.casos(linhas, ufs, tecnologias, status), columns=list(CE.COLUNAS))
    abas[CE.ABA_RESUMO] = pd.DataFrame(CE.resumo(linhas, ufs, tecnologias), columns=list(CE.COLUNAS_RESUMO))
    return planilha_xlsx(abas, {CE.ABA_CASOS: CE.LARGURAS, CE.ABA_RESUMO: CE.LARGURAS_RESUMO})


def _celula_para_texto(v):
    if v is None or pd.isna(v):
        return ""
    if isinstance(v, str):
        return v
    if type(v) is int:
        return str(v)
    if isinstance(v, float):
        if v.is_integer():
            return str(int(v))
        return str(v)
    return str(v)


def ler_leituras(caminho, modelo, categorias, eixos):
    """Le a primeira aba da planilha e extrai os campos preenchidos pelo pesquisador."""
    df = pd.read_excel(caminho, sheet_name=modelo.abas[0][0], dtype=object)
    campo_para_cabecalho = {campo: cabecalho for cabecalho, campo in modelo.colunas}

    erros = []
    campos_obrigatorios = ("id", "categoria", "eixo", "prioridade", "status_leitura", "notas")
    for campo in campos_obrigatorios:
        cabecalho = campo_para_cabecalho.get(campo)
        if cabecalho is not None and cabecalho not in df.columns:
            erros.append(f"Coluna '{cabecalho}' nao encontrada na planilha")

    col_id = campo_para_cabecalho.get("id")
    col_cat = campo_para_cabecalho.get("categoria")
    col_eixo = campo_para_cabecalho.get("eixo")
    col_prio = campo_para_cabecalho.get("prioridade")
    col_st = campo_para_cabecalho.get("status_leitura")
    col_notas = campo_para_cabecalho.get("notas")

    ids_vistos = set()
    ids_ordem = []
    ids_repetidos = set()
    linhas_validas = []

    for idx, row in df.iterrows():
        linha = idx + 2

        id_txt = _celula_para_texto(row.get(col_id)) if (col_id and col_id in df.columns) else ""
        cat_txt = _celula_para_texto(row.get(col_cat)) if (col_cat and col_cat in df.columns) else ""
        eixo_txt = _celula_para_texto(row.get(col_eixo)) if (col_eixo and col_eixo in df.columns) else ""
        prio_txt = _celula_para_texto(row.get(col_prio)) if (col_prio and col_prio in df.columns) else ""
        st_txt = _celula_para_texto(row.get(col_st)) if (col_st and col_st in df.columns) else ""
        notas_txt = _celula_para_texto(row.get(col_notas)) if (col_notas and col_notas in df.columns) else ""

        if (id_txt.strip() == "" and
            cat_txt.strip() == "" and
            eixo_txt.strip() == "" and
            prio_txt.strip() == "" and
            st_txt.strip() == "" and
            notas_txt.strip() == ""):
            continue

        t = id_txt.strip()
        if not (re.fullmatch(r"[0-9]+", t) and len(t.lstrip("0")) <= 19 and int(t.lstrip("0") or "0") <= 9223372036854775807):
            erros.append(f"Linha {linha}: ID invalido: '{id_txt}'")
            continue

        artigo_id = int(t.lstrip("0") or "0")

        if artigo_id in ids_vistos:
            ids_repetidos.add(artigo_id)
        else:
            ids_vistos.add(artigo_id)
            ids_ordem.append(artigo_id)

        cat = cat_txt.strip()
        eixo = eixo_txt.strip()
        prio = prio_txt.strip()
        st = st_txt.strip()
        notas = notas_txt

        linha_val = {
            "id": artigo_id,
            "categoria": cat,
            "eixo": eixo,
            "prioridade": prio,
            "status_leitura": st,
        }
        erros_val = validar_leitura(linha_val, categorias, eixos)
        if erros_val:
            erros.extend(erros_val)

        linhas_validas.append({
            "artigo_id": artigo_id,
            "categoria": cat if cat != "" else None,
            "eixo": eixo if eixo != "" else None,
            "prioridade": prio if prio != "" else None,
            "status_leitura": st if st != "" else STATUS_LEITURA_PADRAO,
            "notas": notas if notas != "" else None,
        })

    erros_repeticao = [f"ID {artigo_id}: repetido na planilha" for artigo_id in ids_ordem if artigo_id in ids_repetidos]
    todos_erros = erros + erros_repeticao
    if todos_erros:
        raise ValueError("\n".join(todos_erros))

    return linhas_validas


_COLUNAS_CELULAS_MATRIZ = [
    "artigo_id", "titulo", "coluna", "valor", "situacao", "evidencia",
    "pagina", "evidencia_localizada", "problemas", "revisor", "prompt_versao",
]


def planilha_matriz(colunas, linhas, ver_nomes, selo_celula):
    """Planilha .xlsx da matriz de revisão com as abas `Matriz` e `Celulas`."""
    fixos = [celula_segura(h) for h in ("artigo_id", "titulo", "Resumo (abstract)")]
    usados = set(fixos)
    cab_colunas = []
    for c in colunas:
        cab = celula_segura(c["rotulo"])
        if cab in usados:
            base = celula_segura(f"{cab} [{c['coluna_id']}]")
            cab = base
            n = 2
            while cab in usados:
                cab = celula_segura(f"{base} ({n})")
                n += 1
        usados.add(cab)
        cab_colunas.append(cab)
    cols_matriz = fixos + cab_colunas
    dados_matriz = []
    dados_celulas = []
    for linha in linhas:
        resumo = (linha.get("documento") or {}).get("resumo")
        item = {
            "artigo_id": linha["artigo_id"],
            "titulo": linha["titulo"],
            "Resumo (abstract)": resumo["texto"] if resumo else "Resumo não localizado no documento",
        }
        for col, cab in zip(colunas, cab_colunas):
            cel = linha["celulas"].get(col["coluna_id"])
            if cel is None:
                item[cab] = ""
                continue
            valor_texto = "Não informado no texto" if cel["valor"] is None else cel["valor"]
            estado = cel.get("estado")
            if estado == "rejeitada":
                item[cab] = ""
            elif estado == "ia" and not cel.get("valido"):
                item[cab] = f"[conferir] {valor_texto}"
            else:
                item[cab] = valor_texto
            evidencia_loc = (
                "revisada por pessoa"
                if estado in ("revisada", "rejeitada")
                else ("sim" if (cel["evidencia"] and cel["evidencia_confere"]) else "não")
            )
            dados_celulas.append({
                "artigo_id": linha["artigo_id"],
                "titulo": linha["titulo"],
                "coluna": col["rotulo"],
                "valor": valor_texto,
                "situacao": selo_celula(cel),
                "evidencia": cel["evidencia"] or "",
                "pagina": cel["pagina"],
                "evidencia_localizada": evidencia_loc,
                "problemas": ", ".join(cel["problemas"]),
                "revisor": (cel["revisor"] or "") if ver_nomes else "",
                "prompt_versao": cel["prompt_versao"] or "",
            })
        dados_matriz.append(item)

    abas = OrderedDict()
    abas["Matriz"] = pd.DataFrame(dados_matriz, columns=cols_matriz)
    df_celulas = pd.DataFrame(dados_celulas, columns=_COLUNAS_CELULAS_MATRIZ)
    df_celulas.columns = [celula_segura(c) for c in df_celulas.columns]
    abas["Celulas"] = df_celulas
    return planilha_xlsx(abas)


_COLUNAS_PENDENTES = ["artigo_id", "titulo", "link", "ultima_tentativa", "resultado", "salvar_como"]


def planilha_pendentes(linhas):
    """Planilha .xlsx dos artigos da matriz ainda sem documento, para download manual e envio em lote."""
    registros = []
    for linha in linhas:
        artigo_id = linha["artigo_id"]
        tent = linha["tentativa"]
        quando = tent.get("requisitado_em") if isinstance(tent, dict) else None
        ultima = quando if isinstance(quando, str) and quando else ""
        if tent is None:
            resultado = "não tentado"
        else:
            erro = tent.get("erro")
            resultado = erro if isinstance(erro, str) and erro else "a página abriu, mas não rendeu o documento"
        registros.append({
            "artigo_id": artigo_id,
            "titulo": linha["titulo"],
            "link": "" if linha["link"] is None else linha["link"],
            "ultima_tentativa": ultima,
            "resultado": resultado,
            "salvar_como": f"{artigo_id}.pdf",
        })
    abas = OrderedDict()
    abas["Pendentes"] = pd.DataFrame(registros, columns=_COLUNAS_PENDENTES)
    return planilha_xlsx(abas)
