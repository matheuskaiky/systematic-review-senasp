"""Regras puras da matriz de revisão de literatura: colunas personalizadas, texto por página e validação."""
import json
import re
import unicodedata

from dominio import analises_vies, servicos, servicos_painel

ESTADOS = ("ia", "revisada", "rejeitada")

TIPOS_ADMITIDOS_MATRIZ = (
    "Artigo científico",
    "Artigo jurídico",
    "Artigo técnico",
    "Revisão sistemática",
    "Revisão de escopo",
    "Revisão narrativa",
    "Revisão bibliométrica",
    "Dissertação",
    "TCC",
)

MIN_CARACTERES_COMPACTO = 20

_LIMITE_ROTULO = 60
_LIMITE_SLUG = 40
_LIMITE_INSTRUCAO = 600
_LIMITE_VALOR = 2000
_LIMITE_EVIDENCIA = 400
_RESERVADOS_MATRIZ = frozenset({"artigo_id", "titulo", "resumo_abstract"})


def validar_nova_coluna(rotulo, instrucao, ids_existentes):
    """Valida nome e instrução de uma coluna personalizada. Devolve `(coluna_id | None, erros)`."""
    erros = []
    slug = None
    rotulo_limpo = rotulo.strip() if isinstance(rotulo, str) else ""
    if rotulo_limpo:
        if any(unicodedata.category(ch) in ("Cc", "Cf") for ch in rotulo_limpo):
            erros.append("O nome da coluna não pode ter caracteres de controle.")
        if rotulo_limpo[0] in ("=", "+", "-", "@"):
            erros.append("O nome da coluna não pode começar com =, +, - ou @.")
        ascii_txt = unicodedata.normalize("NFKD", rotulo_limpo).encode("ascii", "ignore").decode("ascii").lower()
        candidato = re.sub(r"[^a-z0-9]+", "_", ascii_txt).strip("_")[:_LIMITE_SLUG].strip("_")
        if candidato in _RESERVADOS_MATRIZ:
            erros.append("Esse nome é reservado pela planilha da matriz.")
        if len(rotulo_limpo) > _LIMITE_ROTULO:
            erros.append("O nome da coluna tem no máximo 60 caracteres.")
        elif not candidato:
            erros.append("O nome da coluna precisa ter letras ou números.")
        else:
            slug = candidato
    else:
        erros.append("Informe o nome da coluna.")

    inst_limpa = instrucao.strip() if isinstance(instrucao, str) else ""
    if not inst_limpa:
        erros.append("Informe a instrução para o modelo.")
    elif len(inst_limpa) > _LIMITE_INSTRUCAO:
        erros.append("A instrução tem no máximo 600 caracteres.")

    if slug is not None and slug in ids_existentes:
        erros.append("Já existe uma coluna com esse nome.")

    if erros:
        return None, erros
    return slug, []


def montar_texto_paginas(paginas, limite):
    """Monta o texto por página dentro de `limite` caracteres, sem cortar páginas após a primeira.

    Devolve `(texto, numeros_enviados)`.
    """
    if isinstance(limite, bool) or not isinstance(limite, int) or limite < 1:
        raise ValueError("O limite de caracteres deve ser um inteiro positivo.")

    partes = []
    numeros = []
    tamanho = 0
    for numero, texto in paginas:
        limpo = texto.strip() if isinstance(texto, str) else ""
        if not limpo:
            continue
        bloco = f"[página {numero}]\n{limpo}\n"
        if not partes:
            if len(bloco) > limite:
                return bloco[:limite], [numero]
            partes.append(bloco)
            numeros.append(numero)
            tamanho = len(bloco)
        else:
            novo_tamanho = tamanho + 1 + len(bloco)
            if novo_tamanho > limite:
                break
            partes.append(bloco)
            numeros.append(numero)
            tamanho = novo_tamanho

    return "\n".join(partes), numeros


def _lista_de_celulas(resposta):
    """Aceita texto JSON, bytes ou objeto já lido; a lista pode estar na raiz ou em `celulas`."""
    if isinstance(resposta, (str, bytes)):
        try:
            resposta = json.loads(resposta)
        except (ValueError, TypeError):
            return None
    if isinstance(resposta, dict):
        resposta = resposta.get("celulas")
    return resposta if isinstance(resposta, list) else None


def _nao_informado(valor):
    return valor is None or (isinstance(valor, str) and valor.strip().lower() in ("", "null", "none"))


def _conferir_celula(cid, obj, paginas):
    """Confere uma célula individual da resposta do modelo."""
    problemas = []
    raw_valor = obj.get("valor")
    evidencia = None
    pagina = None
    evidencia_confere = False

    if raw_valor is not None and not isinstance(raw_valor, str):
        valor = None
        problemas.append("valor_tipo_invalido")
    elif _nao_informado(raw_valor):
        valor = None
        raw_ev = obj.get("evidencia")
        raw_pg = obj.get("pagina")
        ev_vazia = raw_ev is None or (isinstance(raw_ev, str) and raw_ev.strip() == "")
        if not ev_vazia or raw_pg is not None:
            problemas.append("evidencia_sem_valor")
    else:
        valor = raw_valor.strip()
        if len(valor) > _LIMITE_VALOR:
            problemas.append("valor_longo")

        raw_ev = obj.get("evidencia")
        ev_limpa = raw_ev.strip() if isinstance(raw_ev, str) else ""
        if not ev_limpa:
            problemas.append("evidencia_ausente")
            ev_valida = False
        elif len(ev_limpa) > _LIMITE_EVIDENCIA:
            problemas.append("evidencia_longa")
            ev_valida = False
        else:
            evidencia = ev_limpa
            ev_valida = True

        raw_pg = obj.get("pagina")
        if isinstance(raw_pg, bool) or not isinstance(raw_pg, int) or raw_pg not in paginas:
            problemas.append("pagina_invalida")
            pg_valida = False
        else:
            pagina = raw_pg
            pg_valida = True

        if ev_valida and pg_valida:
            evidencia_confere = bool(evidencia_confere_matriz(evidencia, paginas[pagina]))
            if not evidencia_confere:
                problemas.append("evidencia_nao_literal")
            elif len(compactar(evidencia)) < MIN_CARACTERES_COMPACTO:
                evidencia_confere = False
                problemas.append("evidencia_curta")

    return {
        "coluna_id": cid,
        "valor": valor,
        "evidencia": evidencia,
        "pagina": pagina,
        "evidencia_confere": evidencia_confere,
        "valido": not problemas,
        "problemas": problemas,
    }


def validar_resposta_matriz(colunas, paginas, resposta):
    """Confere a resposta JSON do modelo para as colunas da matriz. Nunca lança exceção.

    Devolve `(celulas, extras)` na ordem de `colunas`.
    """
    objs = _lista_de_celulas(resposta)
    json_valido = objs is not None
    extras = {
        "json_valido": json_valido,
        "colunas_ausentes": [],
        "colunas_duplicadas": [],
        "colunas_desconhecidas": [],
    }
    ids_colunas = [c["id"] for c in colunas]
    conjunto_colunas = set(ids_colunas)
    por_id = {}

    for o in objs or []:
        if not isinstance(o, dict):
            continue
        bruto = o.get("coluna")
        if isinstance(bruto, str):
            cid = bruto.strip()
        elif bruto is None:
            cid = ""
        else:
            cid = str(bruto)

        if cid not in conjunto_colunas:
            extras["colunas_desconhecidas"].append(cid)
        elif cid in por_id:
            if cid not in extras["colunas_duplicadas"]:
                extras["colunas_duplicadas"].append(cid)
        else:
            por_id[cid] = o

    duplicadas = set(extras["colunas_duplicadas"])
    celulas = []
    for cid in ids_colunas:
        if cid not in por_id:
            extras["colunas_ausentes"].append(cid)
            problema = "resposta_json_invalida" if not json_valido else "coluna_ausente_na_resposta"
            celulas.append({
                "coluna_id": cid,
                "valor": None,
                "evidencia": None,
                "pagina": None,
                "evidencia_confere": False,
                "valido": False,
                "problemas": [problema],
            })
        else:
            cel = _conferir_celula(cid, por_id[cid], paginas)
            if cid in duplicadas:
                cel["problemas"].append("coluna_duplicada_na_resposta")
                cel["valido"] = False
            celulas.append(cel)

    return celulas, extras


def aplicar_revisao(celula, acao, valor=None):
    """Aplica uma ação humana (`aceitar`, `rejeitar`, `editar`) sem mutar `celula`."""
    if acao == "aceitar":
        return {**celula, "estado": "revisada"}, []
    if acao == "rejeitar":
        return {**celula, "estado": "rejeitada"}, []
    if acao == "editar":
        v = valor.strip() if isinstance(valor, str) else ""
        if not v:
            return None, ["Escreva o novo valor da célula."]
        if len(v) > _LIMITE_VALOR:
            return None, ["O valor tem no máximo 2000 caracteres."]
        return {**celula, "valor": v, "estado": "revisada"}, []
    return None, ["Ação desconhecida."]


def compactar(texto):
    """Normaliza o texto e mantém apenas letras ASCII minúsculas e dígitos (`[a-z0-9]`)."""
    return re.sub(r"[^a-z0-9]", "", servicos.normalizar_texto(texto))


def evidencia_confere_matriz(evidencia, texto):
    """Confere a evidência primeiro pela regra estrita; depois, pela forma compacta (`>= 20` chars)."""
    if not isinstance(evidencia, str) or not isinstance(texto, str) or not evidencia.strip() or not texto.strip():
        return False
    if servicos.evidencia_confere(evidencia, texto):
        return True
    comp_e = compactar(evidencia)
    if len(comp_e) < MIN_CARACTERES_COMPACTO:
        return False
    return comp_e in compactar(texto)


def _compactar_com_mapa(texto):
    saida, mapa = [], []
    for i, ch_orig in enumerate(texto or ""):
        pedaco = unicodedata.normalize("NFKD", ch_orig).encode("ascii", "ignore").decode("ascii").lower()
        for ch in pedaco:
            if "a" <= ch <= "z" or "0" <= ch <= "9":
                saida.append(ch)
                mapa.append(i)
    return "".join(saida), mapa


def localizar_evidencia_matriz(evidencia, texto):
    """Localiza a evidência pela regra do painel ou, se falhar, pela forma compacta (`>= 20` chars)."""
    if not isinstance(evidencia, str) or not isinstance(texto, str) or not evidencia.strip() or not texto.strip():
        return None
    trecho = servicos_painel.localizar_evidencia(evidencia, texto)
    if trecho is not None:
        return trecho
    comp_e = compactar(evidencia)
    if len(comp_e) < MIN_CARACTERES_COMPACTO:
        return None
    comp_t, mapa = _compactar_com_mapa(texto)
    pos = comp_t.find(comp_e)
    if pos < 0:
        return None
    return mapa[pos], mapa[pos + len(comp_e) - 1] + 1


def tipo_base(tipo_fonte):
    """Devolve o tipo de fonte sem o sufixo de literatura cinzenta/primária, ou `None`."""
    if not isinstance(tipo_fonte, str):
        return None
    limpo = tipo_fonte.strip()
    if not limpo:
        return None
    for sufixo in (analises_vies.SUFIXO_CINZENTA, analises_vies.SUFIXO_PRIMARIA):
        if sufixo and limpo.endswith(sufixo):
            limpo = limpo[:-len(sufixo)].strip()
            break
    return limpo or None


def admitido_na_matriz(tipo_fonte, tem_resumo):
    """Informa se o item entra na matriz de revisão (tipo admitido ou outro tipo com resumo literal)."""
    base = tipo_base(tipo_fonte)
    if base is None:
        return False
    if base in TIPOS_ADMITIDOS_MATRIZ:
        return True
    return tem_resumo is True
