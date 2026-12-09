"""Palavras aposentadas pelo vocabulário único (UX-67): textos que não voltam às telas do grupo Análises. A lista cresce a cada
fatia; a definição de um termo no glossário e na legenda continua podendo usá-lo."""
import pathlib

import pytest

RAIZ = pathlib.Path(__file__).resolve().parent.parent
APOSENTADAS = [
    ("eixo de exploração", [RAIZ / "painel" / "observatorio_blocos.py", RAIZ / "painel" / "analises_blocos_vies.py"]),
    ("Origem da busca", [RAIZ / "painel" / "observatorio_blocos.py"]),
    ("taxonomia tx1", [RAIZ / "painel" / "observatorio_blocos.py"]),
    ("Fase 2", [RAIZ / "painel" / "observatorio_blocos.py"]),
    ("triagem v2", [RAIZ / "painel" / "observatorio_blocos.py", RAIZ / "painel" / "templates" / "observatorio.html"]),
    ("existe só no banco vies", [RAIZ / "painel" / "rotas_extras" / "observatorio.py"]),
    ("Membros divergem", [RAIZ / "painel" / "rotas_extras" / "observatorio.py"]),
    ("Ângulo predominante", [RAIZ / "painel" / "templates" / "_filtros_observatorio.html"]),
    ("(D104)", [RAIZ / "painel" / "analises_blocos_vies.py"]),
    ("(D110)", [RAIZ / "painel" / "analises_blocos_vies.py"]),
    ("mutuamente exclusivo", [RAIZ / "painel" / "analises_blocos_vies.py"]),
    ("deve ser conferida", [RAIZ / "painel" / "analises_blocos_vies.py"]),
    ("pesos ordinais", [RAIZ / "painel" / "analises_blocos.py"]),
    ("evidencia_cita_lgpd", [RAIZ / "painel" / "analises_blocos.py"]),
    ("Modelo marcou menciona_lgpd", [RAIZ / "painel" / "analises_blocos.py"]),
    ("fase 3", [RAIZ / "painel" / "analises_blocos.py"]),
    ("então não dá para cruzar", [RAIZ / "painel" / "analises_blocos_vies.py", RAIZ / "painel" / "observatorio_blocos.py"]),
]
PRESENTES = [("painel/analises_blocos.py", "estágios do mais avançado (em uso) ao menos avançado (apenas citado)"),
             ("painel/analises_blocos.py", "mede se o trecho da página cita a LGPD, não o que o modelo marcou"),
             ("painel/analises_blocos.py", '"Modelo marcou que cita a LGPD"'),
             ("painel/analises_blocos_vies.py", "vocabulario.INTERSECAO_SEM_DADOS"),
             ("painel/observatorio_blocos.py", "vocabulario.INTERSECAO_SEM_DADOS"),
             ("painel/analises_blocos_vies.py", "Identidade: juntar pela URL ou só pelo título é automático e deve ser conferido, porque"),
             ("painel/analises_blocos_vies.py", "O modelo escreve o tipo de fonte e o programa acrescenta o grupo: "),
             ("painel/observatorio_blocos.py", "Conjunto de consultas × ângulo predominante"),
             ("painel/templates/observatorio.html", "<dt>Versão da triagem do modelo</dt>"),("dominio/observatorio_vies.py", '("integrada", "Visão geral")'),
             ("painel/rotas_extras/observatorio.py", "Os itens da obra têm rótulos diferentes em: ")]


@pytest.mark.parametrize("texto, arquivos", APOSENTADAS)
def test_texto_aposentado_nao_aparece(texto, arquivos):
    for arq in arquivos:
        assert texto not in arq.read_text(encoding="utf-8"), (texto, arq)


@pytest.mark.parametrize("arquivo, texto", PRESENTES)
def test_texto_novo_esta_na_tela(arquivo, texto):
    assert texto in (RAIZ / arquivo).read_text(encoding="utf-8")
