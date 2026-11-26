"""Resumo (abstract) do artigo copiado literalmente do documento, sem modelo de linguagem: o trecho entre o título
"Resumo", "Abstract" ou "Resumen" e o próximo marcador (palavras-chave, outro resumo, sumário ou introdução), nas três
primeiras páginas ou seções. Sem marcador claro, nada é devolvido."""
import pytest

from dominio import documentos as D

CORPO = ("Este trabalho reflete sobre o uso de tecnologias preditivas como ferramenta de orientação para políticas "
         "públicas, examinando como as forças de segurança tratam os dados.")          # 170 caracteres
CORPO_EN = ("This article addresses the use of predictive technologies as a guidance tool for public policies, "
            "examining how security forces handle the data.")                         # 144 caracteres


@pytest.mark.parametrize("caso, paginas, esperado", [
    ("html_titulo_sozinho", [(1, f"Título\n\nResumo\n\n{CORPO}\n\nPalavras-chave\n\nA; B")], (CORPO, 1)),
    ("pdf_dois_pontos", [(1, f"Autor\nResumo: {CORPO} \nPalavras-chaves: a; b\nAbstract: x")], (CORPO, 1)),
    ("maiusculas", [(1, f"RESUMO\n\n{CORPO}\n\nPALAVRAS-CHAVE:\n\nA")], (CORPO, 1)),
    ("so_abstract", [(1, f"Abstract\n\n{CORPO_EN}\n\nKeywords: a")], (CORPO_EN, 1)),
    ("resumo_antes_do_abstract", [(1, f"Resumo\n{CORPO}\nAbstract\n{CORPO_EN}\nKeywords: a")], (CORPO, 1)),
    ("abstract_antes_do_resumo", [(1, f"Abstract\n{CORPO_EN}\nResumo\n{CORPO}\nPalavras-chave: a")], (CORPO_EN, 1)),
    ("resumen", [(1, f"Resumen: {CORPO}\nPalabras clave: a")], (CORPO, 1)),
    ("travessao", [(1, f"Resumo — {CORPO}\nPalavras chave: a")], (CORPO, 1)),
    ("hifen", [(1, f"Resumo - {CORPO}\nKey words: a")], (CORPO, 1)),
    ("ponto", [(1, f"Resumo. {CORPO}\nDescritores: a")], (CORPO, 1)),
    ("espacos_antes_do_titulo", [(1, f"   Resumo\n{CORPO}\n  Palavras-chave: a")], (CORPO, 1)),
    ("termina_na_introducao", [(1, f"Resumo\n{CORPO}\nIntrodução\nTexto")], (CORPO, 1)),
    ("termina_na_introducao_numerada", [(1, f"Resumo\n{CORPO}\n1. Introdução\nTexto")], (CORPO, 1)),
    ("termina_na_introducao_maiuscula", [(1, f"Resumo\n{CORPO}\nINTRODUÇÃO\nTexto")], (CORPO, 1)),
    ("termina_na_introduction", [(1, f"Abstract\n{CORPO_EN}\nIntroduction\nText")], (CORPO_EN, 1)),
    ("termina_no_sumario", [(1, f"Resumo\n{CORPO}\nSumário: introdução; 1. A")], (CORPO, 1)),
    ("quebras_de_linha_do_pdf_mantidas", [(1, "Resumo: " + CORPO.replace(" como ", " como \n") + "\nPalavras-chave: a")],
     (CORPO.replace(" como ", " como \n"), 1)),
    ("na_segunda_pagina", [(1, "Capa do periódico"), (2, f"Resumo\n{CORPO}\nPalavras-chave: a")], (CORPO, 2)),
    ("paginas_fora_de_ordem", [(3, f"Resumo\n{CORPO_EN}\nKeywords: a"), (2, f"Resumo\n{CORPO}\nPalavras-chave: a")], (CORPO, 2)),
    ("na_quarta_pagina", [(1, "a"), (2, "b"), (3, "c"), (4, f"Resumo\n{CORPO}\nPalavras-chave: a")], None),
    ("sem_marcador_de_fim", [(1, f"Resumo\n{CORPO}\nO texto continua sem marcador.")], None),
    ("fim_so_na_pagina_seguinte", [(1, f"Resumo\n{CORPO}"), (2, "Palavras-chave: a")], None),
    ("titulo_com_mais_palavras", [(1, f"Resumo do artigo\n{CORPO}\nPalavras-chave: a")], None),
    ("palavra_no_meio_da_frase", [(1, f"Em resumo: {CORPO}\nPalavras-chave: a")], None),
    ("curto_demais", [(1, "Resumo\nTexto curto.\nPalavras-chave: a")], None),
    ("curto_e_depois_valido", [(1, f"Resumo\nTexto curto.\nAbstract\n{CORPO_EN}\nKeywords: a")], (CORPO_EN, 1)),
    ("longo_demais", [(1, "Resumo\n" + "x" * 5001 + "\nPalavras-chave: a")], None),
    ("no_limite", [(1, "Resumo\n" + "x" * 5000 + "\nPalavras-chave: a")], ("x" * 5000, 1)),
    ("no_minimo", [(1, "Resumo\n" + "y" * 100 + "\nPalavras-chave: a")], ("y" * 100, 1)),
    ("abaixo_do_minimo", [(1, "Resumo\n" + "y" * 99 + "\nPalavras-chave: a")], None),
    ("vazio", [], None),
    ("texto_nulo", [(1, None)], None),
    ("so_espacos", [(1, "   \n  ")], None),
    ("titulo_sem_texto", [(1, "Resumo\n\nPalavras-chave: a")], None),
    ("espaco_antes_dos_dois_pontos", [(1, f"Resumo : {CORPO}\nPalavras-chave: a")], (CORPO, 1)),
    ("dois_pontos_sem_espaco", [(1, f"Resumo:{CORPO}\nPalavras-chave: a")], (CORPO, 1)),
    ("hifen_sem_espaco_depois", [(1, f"Resumo -{CORPO}\nPalavras-chave: a")], (CORPO, 1)),
    ("dois_pontos_e_texto_na_linha_seguinte", [(1, f"Resumo:\n{CORPO}\nPalavras-chave: a")], (CORPO, 1)),
    ("fim_de_linha_windows", [(1, f"Resumo\r\n{CORPO}\r\nPalavras-chave: a")], (CORPO, 1)),
    ("espaco_inseparavel", [(1, f"\xa0Resumo\xa0\n{CORPO}\n\xa0Palavras-chave: a")], (CORPO, 1)),
    ("quebra_de_pagina_do_pdf", [(1, f"Resumo\n{CORPO}\x0c\nPalavras-chave: a")], (CORPO, 1)),
    ("linha_do_corpo_comeca_com_introducao_minuscula",
     [(1, f"Resumo\n{CORPO}\nintrodução de câmeras corporais.\nPalavras-chave: a")], (f"{CORPO}\nintrodução de câmeras corporais.", 1)),
    ("palavras_chave_na_mesma_linha", [(1, f"Resumo: {CORPO} Palavras-chave: a; b\nAbstract: x")], (CORPO, 1)),
    ("palavras_chave_na_mesma_linha_sem_linha_de_fim", [(1, f"Resumo: {CORPO} Palavras-chave: a; b")], (CORPO, 1)),
    ("keywords_no_meio_da_linha", [(1, f"Abstract: {CORPO_EN} Keywords: a")], (CORPO_EN, 1)),
    ("introducao_numerada_sem_ponto", [(1, f"Resumo\n{CORPO}\n1 Introdução")], (CORPO, 1)),
    ("introducao_numerada_colada", [(1, f"Resumo\n{CORPO}\n1.Introdução")], (CORPO, 1)),
    ("introducao_numerada_parentese", [(1, f"Resumo\n{CORPO}\n1) Introdução")], (CORPO, 1)),
    ("introducao_romana", [(1, f"Resumo\n{CORPO}\nI. Introdução")], (CORPO, 1)),
    ("introducao_romana_travessao", [(1, f"Resumo\n{CORPO}\nI – INTRODUÇÃO")], (CORPO, 1)),
    ("introducao_subnumerada", [(1, f"Resumo\n{CORPO}\n1.1 Introdução")], (CORPO, 1)),
    ("sumario_maiusculo", [(1, f"Resumo\n{CORPO}\nSUMÁRIO")], (CORPO, 1)),
    ("resumos_no_plural_nao_encerra", [(1, f"Resumo\n{CORPO}\nResumos de outros autores")], None),
    ("introductory_nao_encerra", [(1, f"Abstract\n{CORPO_EN}\nIntroductory remarks follow")], None),
    ("titulo_repetido", [(1, f"Resumo\nResumo\n{CORPO}\nPalavras-chave: a")], (CORPO, 1)),
    ("titulo_bilingue_nao_e_titulo", [(1, f"Resumo/Abstract\n{CORPO}\nPalavras-chave: a")], None),
    ("texto_vazio", [(1, "")], None),
])
def test_extrair_resumo_literal(caso, paginas, esperado):
    r = D.extrair_resumo_literal(paginas)
    if esperado is None:
        assert r is None, caso
    else:
        assert r == {"texto": esperado[0], "pagina": esperado[1]}, caso


@pytest.mark.parametrize("paginas", [
    [(1, f"Resumo\n{CORPO}\nPalavras-chave: a")],
    [(1, f"Autor\nResumo: {CORPO} \nPalavras-chaves: a")],
    [(2, "x"), (1, f"RESUMO\n\n{CORPO}\n\nPALAVRAS-CHAVE:")],
])
def test_o_resumo_e_trecho_literal_da_pagina(paginas):
    r = D.extrair_resumo_literal(paginas)
    assert r["texto"] in dict(paginas)[r["pagina"]]


def test_constantes():
    assert (D.PAGINAS_RESUMO, D.MIN_CARACTERES_RESUMO, D.MAX_CARACTERES_RESUMO) == (3, 100, 5000)


def test_os_limites_vem_das_constantes(monkeypatch):
    quarta = [(1, "a"), (2, "b"), (3, "c"), (4, f"Resumo\n{CORPO}\nPalavras-chave: a")]
    assert D.extrair_resumo_literal(quarta) is None
    monkeypatch.setattr(D, "PAGINAS_RESUMO", 4)
    assert D.extrair_resumo_literal(quarta) == {"texto": CORPO, "pagina": 4}
    curto = [(1, "Resumo\n" + "y" * 60 + "\nPalavras-chave: a")]
    assert D.extrair_resumo_literal(curto) is None
    monkeypatch.setattr(D, "MIN_CARACTERES_RESUMO", 50)
    assert D.extrair_resumo_literal(curto) == {"texto": "y" * 60, "pagina": 1}
    monkeypatch.setattr(D, "MAX_CARACTERES_RESUMO", 160)
    assert D.extrair_resumo_literal([(1, f"Resumo\n{CORPO}\nPalavras-chave: a")]) is None
