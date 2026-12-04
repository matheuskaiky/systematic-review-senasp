"""Dados das seções da literatura (anos, artigos mais citados, buscas manuais, termos em comum), usados pela página Literatura e pela aba Literatura de Análises."""
from painel.graficos import colunas, mapa_de_calor


def montar(leitura, termos) -> dict:
    """Lê os dados da literatura uma vez e monta o gráfico anual e o mapa de calor entre termos."""
    d = leitura.literatura()
    anos = [(str(l["ano"]), l["n_artigos"]) for l in d["por_ano"]]
    grafico_anos = colunas(
        anos,
        "Artigos por ano",
        "Quantidade de artigos únicos encontrados, por ano de publicação",
        "ano",
        "artigos",
    )
    lista_termos = [l["termo_id"] for l in d["por_termo"]]
    valores = {(l["termo_a"], l["termo_b"]): l["n_em_comum"] for l in d["sobreposicao"]}
    valores.update({(l["termo_id"], l["termo_id"]): l["n_artigos"] for l in d["por_termo"]})
    calor = mapa_de_calor(
        lista_termos,
        valores,
        "Artigos em comum entre termos",
        "Cada célula é o número de artigos encontrados pelos dois termos",
        {t: termos.get(t, "") for t in lista_termos},
    )
    return {"d": d, "grafico_anos": grafico_anos, "calor": calor}
