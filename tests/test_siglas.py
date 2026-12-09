"""Siglas na busca (D228): uma sigla escrita em MAIÚSCULAS ("SP", "IA") vale também pelo nome por extenso ("São Paulo",
"inteligência artificial"), na busca por palavras (como alternativa) e na frase da busca por sentido (o nome entre parênteses).
Em minúsculas não expande ("ia" é uma palavra comum), nem entre aspas, nem depois de um sinal de menos."""
import pytest

from dominio import busca_base as B
from dominio import siglas as G
from dominio import solucoes as S

UFS = {"SP": "São Paulo", "RJ": "Rio de Janeiro", "SE": "Sergipe", "DF": "Distrito Federal"}


def _obra(i, titulo="", autores=None, snippet=None):
    return {"artigo_id": i, "titulo": titulo, "ano": 2020, "autores_publicacao": autores, "snippet": snippet}


# ---------------------------------------------------------------- a tabela
def test_tabela_junta_as_do_dominio_e_as_ufs():
    t = G.tabela(UFS)
    assert t["sp"] == ("são paulo",) and t["se"] == ("sergipe",) and t["df"] == ("distrito federal",)
    assert t["ia"] == ("inteligência artificial",) and t["lgpd"] == ("lei geral de proteção de dados",)
    assert set(G.SIGLAS) == {"ia", "lgpd", "pm", "pc", "pf", "prf", "gcm", "ssp", "senasp", "vant", "cftv"}
    assert all(isinstance(v, tuple) and v and all(isinstance(x, str) and x.strip() for x in v) for v in t.values())


@pytest.mark.parametrize("ufs", [None, {}, {"": "x"}, {"S": "x"}, {"SPP": "x"}, {"SP": ""}, {"SP": "  "}, {"SP": 3}, {5: "x"},
                                  {"SP": None}, [("SP", "São Paulo")], "SP"])
def test_ufs_invalidas_sao_ignoradas(ufs):
    t = G.tabela(ufs)
    assert "sp" not in t and t["ia"] == ("inteligência artificial",)            # nada quebra; a do domínio continua


def test_uf_nao_sobrescreve_a_do_dominio():
    assert G.tabela({"IA": "Iá"})["ia"] == ("inteligência artificial",)


# ---------------------------------------------------------------- uma palavra: é sigla?
@pytest.mark.parametrize("item, esperado", [
    ("SP", ("são paulo",)), ("IA", ("inteligência artificial",)), ("LGPD", ("lei geral de proteção de dados",)),
    ("sp", None), ("Sp", None), ("ia", None), ("S", None), ("XYZ", None), ("SP ", ("são paulo",)), (" IA", ("inteligência artificial",)),
    ("SP IA", None), ("São", None), ("", None), (None, None), (5, None), ("SP-IA", None),
])
def test_expansao_de_um_item(item, esperado):
    assert G.expansao_do_item(item, G.tabela(UFS)) == esperado


# ---------------------------------------------------------------- busca por palavras
OBRAS = [_obra(1, "Policiamento em São Paulo"), _obra(2, "Câmeras no Rio de Janeiro"), _obra(3, "SP na literatura"),
         _obra(4, "Uso de inteligência artificial"), _obra(5, "A IA chegou"), _obra(6, "ela ia sempre")]


def _ids(q, ufs=UFS, inteira=True):
    return [o["artigo_id"] for o in B.buscar_palavras(q, list(OBRAS), [], inteira, siglas=G.tabela(ufs))["obras"]]


@pytest.mark.parametrize("q, esperado", [
    ("SP", [1, 3]),                       # a sigla (obra 3) e o nome por extenso (obra 1); empate: pelo número
    ("IA", [4, 5, 6]),                    # "ia" também casa o verbo da obra 6: a regra de sempre da palavra inteira
    ("sp", [3]),                          # minúsculas: só o texto digitado
    ("ia", [5, 6]),
    ('"SP"', [3]),                        # entre aspas: exato
    ("-SP", [1, 2, 4, 5, 6]),             # exclusão: não expande; só a obra com "SP" literal sai
    ("SP câmeras", []),                   # grupos [SP|são paulo] e [câmeras]: nenhuma obra tem os dois
    ("IA OR câmeras", [2, 4, 5, 6]),      # a expansão vale para o item dentro do OR
])
def test_busca_com_sigla(q, esperado):
    assert sorted(_ids(q)) == esperado


def test_sem_tabela_nada_muda():
    r = B.buscar_palavras("SP", list(OBRAS), [], True)["obras"]
    assert [o["artigo_id"] for o in r] == [3]
    assert [o["artigo_id"] for o in B.buscar_palavras("SP", list(OBRAS), [], True, siglas=None)["obras"]] == [3]


def test_marcas_cobrem_a_sigla_e_o_nome():
    r = B.buscar_palavras("SP", [_obra(1, "SP e São Paulo")], [], True, siglas=G.tabela(UFS))["obras"][0]
    assert [p for p, m in r["titulo_marcado"] if m] == ["SP", "São Paulo"]


# ---------------------------------------------------------------- frase da busca por sentido
@pytest.mark.parametrize("frase, esperada", [
    ("câmeras em SP", "câmeras em SP (são paulo)"),
    ("IA e LGPD", "IA (inteligência artificial) e LGPD (lei geral de proteção de dados)"),
    ("câmeras em sp", "câmeras em sp"),
    ('"SP" câmeras', '"SP" câmeras'),                   # entre aspas, intacta
    ("SP SP", "SP (são paulo) SP (são paulo)"),
    ("sem sigla alguma", "sem sigla alguma"),
    ("-SP câmeras", "-SP câmeras"),
])
def test_frase_para_o_vetor(frase, esperada):
    assert G.frase_para_o_vetor(frase, G.tabela(UFS)) == esperada


def test_frase_para_o_vetor_com_tabela_vazia_ou_texto_invalido():
    assert G.frase_para_o_vetor("SP", {}) == "SP" and G.frase_para_o_vetor("SP", None) == "SP"
    assert G.frase_para_o_vetor(None, G.tabela(UFS)) == "" and G.frase_para_o_vetor(5, G.tabela(UFS)) == ""


def test_pureza_do_dominio():
    import ast, pathlib
    fonte = (pathlib.Path(G.__file__)).read_text(encoding="utf-8")
    nomes = {n.module for n in ast.walk(ast.parse(fonte)) if isinstance(n, ast.ImportFrom) and n.module} | \
            {a.name for n in ast.walk(ast.parse(fonte)) if isinstance(n, ast.Import) for a in n.names}
    assert not any(n.split(".")[0] in ("config", "adaptadores", "aplicacao", "painel") for n in nomes)
