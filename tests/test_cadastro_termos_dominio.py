"""Cadastro de termos no dominio (D189, D193): limpeza e validacao do texto de um termo, proximo codigo, proxima letra de
conjunto, texto de um termo composto e versao do cadastro. Tudo puro, sem banco e sem configuracao."""
import dataclasses
import hashlib
import json

import pytest

from config import consultas as C
from dominio import analises_vies, servicos
from dominio import cadastro_termos as CT
from dominio.erros import ErroCadastroTermos

M_OBRIGATORIO = "O texto do termo é obrigatório."
M_TAMANHO = "O texto do termo passa de 300 caracteres."
M_CONTROLE = "O texto do termo não pode ter quebra de linha nem caractere de controle."
M_ASPAS = "O texto do termo não pode ter aspas; o sistema as acrescenta."
M_REPETIDO = "Já existe um termo com este texto."
M_LETRAS = "Não há mais letras livres para um conjunto novo."
M_VARIANTE = "A variante do composto deve ser A ou B."
M_PAI_COMPOSTO = "Um composto não pode ser pai de outro composto."
M_PAI_ARQUIVADO = "O termo-pai está arquivado."
M_SEM_CONTEXTO = "Não há contexto de composto para o idioma do termo-pai."
M_COMPOSTO_LONGO = "O texto do composto passa de 300 caracteres."


def _erro(f, *a, **k):
    with pytest.raises(ErroCadastroTermos) as e:
        f(*a, **k)
    return str(e.value)


# ---------------- entidades ----------------
def test_entidades_com_os_campos_e_os_padroes():
    t = CT.TermoCadastro("LA1", "texto", "pt", "conjunto_A")
    assert (t.id, t.texto, t.idioma, t.grupo, t.conjunto, t.pai, t.variante, t.arquivado) == (
        "LA1", "texto", "pt", "conjunto_A", "", "", "", False)
    c = CT.ConjuntoCadastro("A", "descrição")
    assert (c.nome, c.descricao, c.arquivado) == ("A", "descrição", False)
    assert dataclasses.is_dataclass(t) and dataclasses.is_dataclass(c)
    assert [f.name for f in dataclasses.fields(CT.TermoCadastro)] == [
        "id", "texto", "idioma", "grupo", "conjunto", "pai", "variante", "arquivado"]
    assert [f.name for f in dataclasses.fields(CT.ConjuntoCadastro)] == ["nome", "descricao", "arquivado"]
    for obj in (t, c):
        for f in dataclasses.fields(obj):
            with pytest.raises(dataclasses.FrozenInstanceError):
                setattr(obj, f.name, "outro")                    # congelada em todos os campos
    assert CT.LIMITE_TEXTO == 300 and CT.IDIOMAS == ("pt", "en") and CT.VARIANTES == ("A", "B")
    assert issubclass(ErroCadastroTermos, Exception)


# ---------------- limpar_texto_termo ----------------
LIMPEZA_OK = [
    # (texto, outros, frase_exata, esperado)
    ("viés algorítmico", [], False, "viés algorítmico"),
    ("  viés algorítmico  ", [], False, "viés algorítmico"),                   # pontas aparadas
    ("viés  algorítmico", [], False, "viés  algorítmico"),                     # espaço interno mantido como está
    ("a" * 300, [], False, "a" * 300),                                        # no limite
    ("  " + "a" * 300 + "  ", [], False, "a" * 300),                          # o limite vale depois de aparar
    ("reconhecimento facial", [], True, '"reconhecimento facial"'),          # frase exata: o sistema acrescenta as aspas
    ("a" * 300, [], True, '"' + "a" * 300 + '"'),                             # o limite vale para o texto digitado, sem as aspas
    ("viés algorítmico", ["outro texto", "viés"], False, "viés algorítmico"),
    ("reconhecimento facial", ["reconhecimento facial"], True, '"reconhecimento facial"'),   # sem aspas ≠ entre aspas
    ("viés-algorítmico", ["viés algorítmico"], False, "viés-algorítmico"),   # hífen é outro texto (só caixa, acento e espaços somem)
]


@pytest.mark.parametrize("texto,outros,frase,esperado", LIMPEZA_OK)
def test_limpar_texto_aceita(texto, outros, frase, esperado):
    assert CT.limpar_texto_termo(texto, outros, frase_exata=frase) == esperado


LIMPEZA_ERRO = [
    # (texto, outros, frase_exata, mensagem)
    (None, [], False, M_OBRIGATORIO),
    (12, [], False, M_OBRIGATORIO),
    (["a"], [], False, M_OBRIGATORIO),
    ("", [], False, M_OBRIGATORIO),
    ("   \t ", [], False, M_OBRIGATORIO),                                      # só espaço em branco
    ("a" * 301, [], False, M_TAMANHO),
    ("viés\nalgorítmico", [], False, M_CONTROLE),
    ("viés\talgorítmico", [], False, M_CONTROLE),
    ("viés\x00algorítmico", [], False, M_CONTROLE),
    ("viés\u0085algorítmico", [], False, M_CONTROLE),                          # NEL, categoria Cc
    ("viés\x1balgorítmico", [], False, M_CONTROLE),                            # ESC
    ("viés\x7falgorítmico", [], False, M_CONTROLE),                            # DEL
    ("viés\x9falgorítmico", [], False, M_CONTROLE),                            # último da faixa C1
    ("viés\x01algorítmico", [], False, M_CONTROLE),
    ('"reconhecimento facial"', [], True, M_ASPAS),
    ('meio "aspas" meio', [], True, M_ASPAS),
    ("viés algorítmico", ["viés algorítmico"], False, M_REPETIDO),
    ("Viés Algorítmico", ["viés algorítmico"], False, M_REPETIDO),             # caixa
    ("viés   algorítmico", ["viés algorítmico"], False, M_REPETIDO),           # espaços internos
    ("viés algorítmico", ["viés algorítmico"], False, M_REPETIDO),  # forma Unicode (NFD x NFC)
    ("VIÉS ALGORÍTMICO", ["viés algorítmico"], False, M_REPETIDO),             # maiúscula acentuada
    ("reconhecimento facial", ['"Reconhecimento Facial"'], True, M_REPETIDO),  # comparado já entre aspas
    ("viés algoritmico", ["viés algorítmico"], False, M_REPETIDO),           # D207: acento não distingue (chave_igualdade)
    ("POLICIA PREDITIVA", ["polícia  preditiva"], False, M_REPETIDO),         # D207: caixa, acento e espaços juntos
    # combinações: vale o primeiro erro na ordem obrigatório, tamanho, controle, aspas, repetido
    ("a\n" * 200, [], False, M_TAMANHO),
    ('"a\nb"', [], True, M_CONTROLE),
    ('"' + "a" * 300 + '"', [], True, M_TAMANHO),
    ('"x"', ['"""x"""'], True, M_ASPAS),
]


@pytest.mark.parametrize("texto,outros,frase,mensagem", LIMPEZA_ERRO)
def test_limpar_texto_recusa(texto, outros, frase, mensagem):
    assert _erro(CT.limpar_texto_termo, texto, outros, frase_exata=frase) == mensagem


def test_frase_exata_e_falsa_por_padrao():
    assert CT.limpar_texto_termo('com "aspas"', []) == 'com "aspas"'


def test_repetido_usa_a_chave_de_igualdade(monkeypatch):
    """D207: a comparação de repetidos é a `chave_igualdade` da D201 (chamada pelo módulo), não uma cópia."""
    monkeypatch.setattr(CT, "chave_igualdade", lambda t: "mesma")
    assert _erro(CT.limpar_texto_termo, "alfa", ["beta"]) == M_REPETIDO


def test_outros_vazio_e_qualquer_iteravel():
    assert CT.limpar_texto_termo("alfa", iter(()))  == "alfa"
    assert _erro(CT.limpar_texto_termo, "alfa", (x for x in ["ALFA"])) == M_REPETIDO


# ---------------- proximo_codigo ----------------
CODIGOS = [
    # (prefixo, existentes, largura, esperado)
    ("T", [f"T{n:02d}" for n in range(1, 77)], 2, "T77"),
    ("T", [], 2, "T01"),
    ("T", ["T05"], 2, "T06"),
    ("T", ["T99"], 2, "T100"),                                  # passa da largura sem cortar
    ("LA", ["LA1", "LA2", "LA5"], 1, "LA6"),                    # maior + 1, sem preencher buracos
    ("LA", ["LA9", "LA10"], 1, "LA11"),                         # ordem numérica, não alfabética
    ("LA", ["LA01"], 1, "LA2"),                                 # zero à esquerda conta pelo número
    ("LD", [], 1, "LD1"),
    ("LA", ["LB7", "LAX", "LA", "XLA3", "la4", "LA3a", " LA4"], 1, "LA1"),   # só códigos exatos do prefixo contam
    ("T", ["T1234567890"], 2, "T01"),                           # mais de 9 dígitos não é código do cadastro
    ("T", ["T999999999"], 2, "T1000000000"),
    ("LA", [None, 3, ("LA4",)], 1, "LA1"),                      # itens que não são texto são ignorados
]


@pytest.mark.parametrize("prefixo,existentes,largura,esperado", CODIGOS)
def test_proximo_codigo(prefixo, existentes, largura, esperado):
    assert CT.proximo_codigo(prefixo, existentes, largura) == esperado


@pytest.mark.parametrize("prefixo,largura", [
    (None, 1), (7, 1), ("", 1), ("la", 1), ("LAAA", 1), ("L.", 1), ("Ç", 1),    # prefixo: 1 a 3 letras de A a Z
    ("T", 0), ("T", -1), ("T", 10), pytest.param("T", 10**10000, id="T-largura-enorme"), ("T", "2"), ("T", 2.0), ("T", True), ("T", None),   # largura: inteiro de 1 a 9
])
def test_proximo_codigo_recusa_prefixo_ou_largura_fora_do_dominio(prefixo, largura):
    with pytest.raises(ValueError):
        CT.proximo_codigo(prefixo, ["T01"], largura)


def test_proximo_codigo_limites_do_dominio():
    assert CT.proximo_codigo("ABC", [], 9) == "ABC000000001"
    assert CT.proximo_codigo("Z", ["Z5"], 1) == "Z6"


def test_codigos_do_banco_real_e_da_literatura_hoje():
    real = [t.id for t in C.TERMOS + C.TERMOS_COMPOSTOS]
    assert CT.proximo_codigo("T", real, 2) == "T77"
    for nome, ts in C.CONJUNTOS_LITERATURA.items():
        assert CT.proximo_codigo(CT.prefixo_do_conjunto(nome), [t.id for t in ts], 1) == f"L{nome}6"


def test_prefixo_do_conjunto():
    assert [CT.prefixo_do_conjunto(n) for n in ("A", "D", "Z")] == ["LA", "LD", "LZ"]


# ---------------- proxima_letra ----------------
LETRAS = [
    (["A", "B", "C"], "D"),
    ([], "A"),
    (["A", "C"], "D"),                                          # maior + 1, sem preencher buracos
    (["C", "A"], "D"),                                          # ordem da entrada não importa
    (["a", "Z1", "", " B", "Ç", None, 7], "A"),                 # só uma letra maiúscula de A a Z conta
    (["Y"], "Z"),
    (["W"], "Y"),                                               # a X é reservada às consultas livres
    (["A", "W"], "Y"),
    (["X"], "Y"),
]


@pytest.mark.parametrize("nomes,esperado", LETRAS)
def test_proxima_letra(nomes, esperado):
    assert CT.proxima_letra(nomes) == esperado


def test_proxima_letra_esgotada():
    assert _erro(CT.proxima_letra, ["Z"]) == M_LETRAS
    assert _erro(CT.proxima_letra, [chr(c) for c in range(65, 91)]) == M_LETRAS


# ---------------- texto_composto ----------------
CONTEXTOS = {"pt": {"A": '"segurança pública" OR polícia', "B": '"segurança pública"'},
             "en": {"A": "police OR policing", "B": "Brazil police"}}
PAI = CT.TermoCadastro("T01", '"reconhecimento facial"', "pt", "reconhecimento_identificacao")


def test_texto_composto_variantes():
    assert CT.texto_composto(PAI, "A", CONTEXTOS) == '"reconhecimento facial" AND ("segurança pública" OR polícia)'
    assert CT.texto_composto(PAI, "B", CONTEXTOS) == '"reconhecimento facial" "segurança pública"'
    en = CT.TermoCadastro("T41", '"link analysis"', "en", "dados_automacao")
    assert CT.texto_composto(en, "B", CONTEXTOS) == '"link analysis" Brazil police'


def test_texto_composto_igual_aos_compostos_da_configuracao():
    """Os 30 compostos de hoje saem iguais quando montados pelo domínio com os contextos da configuração."""
    pais = {t.id: CT.TermoCadastro(t.id, t.query, t.idioma, t.grupo) for t in C.TERMOS}
    trios = C._COMPOSTOS_PILOTO + C._COMPOSTOS_AMPLIACAO
    assert len(trios) == len(C.TERMOS_COMPOSTOS) == 30
    for (tid, pid, var), t in zip(trios, C.TERMOS_COMPOSTOS):
        assert t.id == tid
        assert CT.texto_composto(pais[pid], var, C._CONTEXTOS_COMPOSTOS) == t.query


def test_variante_a_reusa_termo_composto(monkeypatch):
    """A variante A chama `servicos.termo_composto` (pelo módulo), não uma cópia da regra."""
    chamadas = []

    def falso(id, pai, contexto, operador="AND"):
        chamadas.append((type(pai), pai.id, pai.query, pai.idioma, pai.grupo, pai.pai, contexto))
        return servicos.Termo(id, "MARCA", pai.idioma, pai.grupo, pai.id)
    monkeypatch.setattr(servicos, "termo_composto", falso)
    assert CT.texto_composto(PAI, "A", CONTEXTOS) == "MARCA"
    assert chamadas == [(servicos.Termo, "T01", '"reconhecimento facial"', "pt", "reconhecimento_identificacao", "",
                         '"segurança pública" OR polícia')]


COMPOSTO_ERRO = [
    # (pai, variante, contextos, mensagem) — ordem dos testes: variante, pai composto, pai arquivado, contexto
    (PAI, "C", CONTEXTOS, M_VARIANTE),
    (PAI, "a", CONTEXTOS, M_VARIANTE),
    (PAI, "", CONTEXTOS, M_VARIANTE),
    (PAI, None, CONTEXTOS, M_VARIANTE),
    (PAI, ["A"], CONTEXTOS, M_VARIANTE),
    (CT.TermoCadastro("T47", "x", "pt", "g", pai="T15", variante="A"), "B", CONTEXTOS, M_PAI_COMPOSTO),
    (CT.TermoCadastro("T01", "x", "pt", "g", arquivado=True), "B", CONTEXTOS, M_PAI_ARQUIVADO),
    (CT.TermoCadastro("T01", "x", "es", "g"), "B", CONTEXTOS, M_SEM_CONTEXTO),
    (PAI, "B", {"pt": {"A": "x"}}, M_SEM_CONTEXTO),                       # idioma sem a variante pedida
    (PAI, "B", {"pt": {"A": "x", "B": ""}}, M_SEM_CONTEXTO),              # contexto vazio conta como ausente
    (PAI, "A", {"pt": {"A": "  ", "B": "x"}}, M_SEM_CONTEXTO),            # só espaços também
    (PAI, "A", {"pt": {"A": None, "B": "x"}}, M_SEM_CONTEXTO),            # não é texto
    (PAI, "B", {"pt": {"A": "x", "B": 5}}, M_SEM_CONTEXTO),
    (PAI, "B", {"pt": None}, M_SEM_CONTEXTO),                             # o idioma não tem um dicionário
    (PAI, "B", {}, M_SEM_CONTEXTO),
    (CT.TermoCadastro("T01", "a" * 290, "pt", "g"), "B", {"pt": {"B": "b" * 10}}, M_COMPOSTO_LONGO),   # 301 caracteres
    (CT.TermoCadastro("T01", "a" * 300, "pt", "g"), "A", {"pt": {"A": "x"}}, M_COMPOSTO_LONGO),
    # combinações
    (CT.TermoCadastro("T47", "x", "es", "g", pai="T15", arquivado=True), "C", CONTEXTOS, M_VARIANTE),
    (CT.TermoCadastro("T47", "x", "es", "g", pai="T15", arquivado=True), "A", CONTEXTOS, M_PAI_COMPOSTO),
    (CT.TermoCadastro("T01", "x", "es", "g", arquivado=True), "A", CONTEXTOS, M_PAI_ARQUIVADO),
    (CT.TermoCadastro("T01", "a" * 300, "es", "g"), "B", {"es": {"B": ""}}, M_SEM_CONTEXTO),   # contexto antes do tamanho
]


def test_composto_no_limite_de_300():
    pai = CT.TermoCadastro("T01", "a" * 289, "pt", "g")
    assert len(CT.texto_composto(pai, "B", {"pt": {"B": "b" * 10}})) == 300
    pai_a = CT.TermoCadastro("T01", "a" * 292, "pt", "g")               # 292 + len(" AND (x)") = 300
    assert len(CT.texto_composto(pai_a, "A", {"pt": {"A": "x"}})) == 300


@pytest.mark.parametrize("pai,variante,contextos,mensagem", COMPOSTO_ERRO)
def test_texto_composto_recusa(pai, variante, contextos, mensagem):
    assert _erro(CT.texto_composto, pai, variante, contextos) == mensagem


# ---------------- versao_cadastro ----------------
T1 = CT.TermoCadastro("LA1", "um", "pt", "conjunto_A", conjunto="A")
T2 = CT.TermoCadastro("LA2", "dois", "pt", "conjunto_A", conjunto="A")
CA = CT.ConjuntoCadastro("A", "Conjunto A")


def test_versao_formato_e_valor_conhecido():
    v = CT.versao_cadastro([T1, T2], [CA])
    assert len(v) == 12 and all(c in "0123456789abcdef" for c in v)
    canon = json.dumps({"conjuntos": [{"arquivado": False, "descricao": "Conjunto A", "nome": "A"}],
                        "termos": [{"arquivado": False, "conjunto": "A", "grupo": "conjunto_A", "id": "LA1", "idioma": "pt",
                                    "pai": "", "texto": "um", "variante": ""},
                                   {"arquivado": False, "conjunto": "A", "grupo": "conjunto_A", "id": "LA2", "idioma": "pt",
                                    "pai": "", "texto": "dois", "variante": ""}]},
                       sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    assert v == hashlib.sha256(canon.encode("utf-8")).hexdigest()[:12]


def test_versao_vazia():
    canon = json.dumps({"conjuntos": [], "termos": []}, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    assert CT.versao_cadastro([], []) == hashlib.sha256(canon.encode("utf-8")).hexdigest()[:12]


def test_versao_nao_depende_da_ordem_da_entrada():
    assert CT.versao_cadastro([T1, T2], [CA]) == CT.versao_cadastro([T2, T1], [CA])
    cb = CT.ConjuntoCadastro("B", "Conjunto B")
    assert CT.versao_cadastro([T1], [CA, cb]) == CT.versao_cadastro([T1], [cb, CA])
    assert CT.versao_cadastro(iter([T1]), (c for c in [CA])) == CT.versao_cadastro([T1], [CA])


MUDANCAS = [
    CT.TermoCadastro("LA1", "um ", "pt", "conjunto_A", conjunto="A"),           # um espaço
    CT.TermoCadastro("LA1", "Um", "pt", "conjunto_A", conjunto="A"),            # só a caixa
    CT.TermoCadastro("LA1", "um", "en", "conjunto_A", conjunto="A"),
    CT.TermoCadastro("LA1", "um", "pt", "conjunto_B", conjunto="A"),
    CT.TermoCadastro("LA1", "um", "pt", "conjunto_A", conjunto="B"),
    CT.TermoCadastro("LA1", "um", "pt", "conjunto_A", conjunto="A", pai="T01"),
    CT.TermoCadastro("LA1", "um", "pt", "conjunto_A", conjunto="A", variante="A"),
    CT.TermoCadastro("LA1", "um", "pt", "conjunto_A", conjunto="A", arquivado=True),   # arquivar muda a versão
    CT.TermoCadastro("LX1", "um", "pt", "conjunto_A", conjunto="A"),
]


@pytest.mark.parametrize("mudado", MUDANCAS)
def test_qualquer_campo_de_termo_muda_a_versao(mudado):
    assert CT.versao_cadastro([mudado, T2], [CA]) != CT.versao_cadastro([T1, T2], [CA])


def test_conjunto_muda_a_versao():
    base = CT.versao_cadastro([T1], [CA])
    assert CT.versao_cadastro([T1], [CT.ConjuntoCadastro("A", "Conjunto A", arquivado=True)]) != base
    assert CT.versao_cadastro([T1], [CT.ConjuntoCadastro("A", "Outra")]) != base
    assert CT.versao_cadastro([T1], []) != base


def test_texto_nao_ascii_na_versao():
    a = CT.TermoCadastro("LA1", "viés", "pt", "g")
    b = CT.TermoCadastro("LA1", "viés", "pt", "g")                     # NFD: outro texto gravado, outra versão
    assert CT.versao_cadastro([a], []) != CT.versao_cadastro([b], [])


@pytest.mark.parametrize("termos,conjuntos", [
    ([T1, CT.TermoCadastro("LA1", "outro", "pt", "conjunto_A", conjunto="A")], [CA]),     # código repetido
    ([T1, T1], [CA]),                                                                    # mesmo termo duas vezes
    ([T1], [CA, CT.ConjuntoCadastro("A", "Outra descrição")]),                           # nome de conjunto repetido
])
def test_versao_recusa_chave_repetida(termos, conjuntos):
    with pytest.raises(ValueError):
        CT.versao_cadastro(termos, conjuntos)
