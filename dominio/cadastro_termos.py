"""Regras puras do catálogo de termos e conjuntos editável no painel."""

from dataclasses import asdict, dataclass
import hashlib
import json
import re
import unicodedata

from dominio import analises_vies, modelos, servicos
from dominio.erros import ErroCadastroTermos

LIMITE_TEXTO = 300
IDIOMAS = ("pt", "en")
VARIANTES = ("A", "B")
PREFIXO_TEMPORARIO_VIES = "LX"

_PADRAO_PREFIXO = re.compile(r"[A-Z]{1,3}")
_PADRAO_LETRA = re.compile(r"[A-Z]")


@dataclass(frozen=True)
class TermoCadastro:
    """Termo do catálogo editável no painel."""

    id: str
    texto: str
    idioma: str
    grupo: str
    conjunto: str = ""
    pai: str = ""
    variante: str = ""
    arquivado: bool = False


@dataclass(frozen=True)
class ConjuntoCadastro:
    """Conjunto de consultas editável no painel."""

    nome: str
    descricao: str
    arquivado: bool = False


def limpar_texto_termo(texto, outros, frase_exata=False) -> str:
    """Valida e normaliza o texto de um termo antes de gravá-lo no catálogo."""
    if not isinstance(texto, str) or not texto.strip():
        raise ErroCadastroTermos("O texto do termo é obrigatório.")
    t = texto.strip()
    if len(t) > LIMITE_TEXTO:
        raise ErroCadastroTermos("O texto do termo passa de 300 caracteres.")
    if any(unicodedata.category(c) == "Cc" for c in t):
        raise ErroCadastroTermos("O texto do termo não pode ter quebra de linha nem caractere de controle.")
    if frase_exata:
        if '"' in t:
            raise ErroCadastroTermos("O texto do termo não pode ter aspas; o sistema as acrescenta.")
        t = '"' + t + '"'
    chave = chave_igualdade(t)
    if any(chave_igualdade(outro) == chave for outro in outros):
        raise ErroCadastroTermos("Já existe um termo com este texto.")
    return t


def proximo_codigo(prefixo, existentes, largura) -> str:
    """Gera o próximo código sequencial após o maior existente para o prefixo."""
    if not isinstance(prefixo, str) or not _PADRAO_PREFIXO.fullmatch(prefixo):
        raise ValueError("Prefixo inválido.")
    if isinstance(largura, bool) or not isinstance(largura, int) or not (1 <= largura <= 9):
        raise ValueError("Largura inválida.")
    padrao = re.compile(re.escape(prefixo) + r"([0-9]{1,9})")
    maior = 0
    for item in existentes:
        if isinstance(item, str):
            m = padrao.fullmatch(item)
            if m:
                n = int(m.group(1))
                if n > maior:
                    maior = n
    return f"{prefixo}{maior + 1:0{largura}d}"


def chave_igualdade(texto) -> str:
    """Chave canônica de igualdade de termos (D201): NFD sem combinantes, casefold e espaços colapsados."""
    if not isinstance(texto, str):
        raise ValueError("Texto inválido.")
    sem_acento = "".join(c for c in unicodedata.normalize("NFD", texto) if not unicodedata.combining(c))
    return " ".join(sem_acento.casefold().split())


def proximo_codigo_temporario(existentes) -> str:
    """Gera o próximo código `LX<n>` sem reutilizar códigos anteriores; esgota após `LX999999999`."""
    codigo = proximo_codigo(PREFIXO_TEMPORARIO_VIES, existentes, 1)
    if len(codigo) > len(PREFIXO_TEMPORARIO_VIES) + 9:
        raise ValueError("Códigos temporários esgotados.")
    return codigo


def prefixo_do_conjunto(nome) -> str:
    """Prefixo dos códigos de termos pertencentes ao conjunto `nome`."""
    return "L" + nome


def proxima_letra(nomes) -> str:
    """Retorna a próxima letra maiúscula disponível após a maior existente (pulando `X`)."""
    letras = [item for item in nomes if isinstance(item, str) and _PADRAO_LETRA.fullmatch(item)]
    if not letras:
        return "A"
    maior = max(letras)
    if maior == "Z":
        raise ErroCadastroTermos("Não há mais letras livres para um conjunto novo.")
    if maior in ("W", "X"):
        return "Y"
    return chr(ord(maior) + 1)


def limpar_descricao_conjunto(texto) -> str:
    """Valida e apara as pontas da descrição de um conjunto novo."""
    if not isinstance(texto, str) or not texto.strip():
        raise ErroCadastroTermos("A descrição do conjunto é obrigatória.")
    t = texto.strip()
    if len(t) > 200:
        raise ErroCadastroTermos("A descrição do conjunto passa de 200 caracteres.")
    if any(unicodedata.category(c) == "Cc" for c in t):
        raise ErroCadastroTermos("A descrição do conjunto não pode ter quebra de linha nem caractere de controle.")
    return t


def texto_composto(pai, variante, contextos) -> str:
    """Monta o texto de um termo composto (variante A ou B) a partir do termo-pai."""
    if not isinstance(variante, str) or variante not in VARIANTES:
        raise ErroCadastroTermos("A variante do composto deve ser A ou B.")
    if pai.pai:
        raise ErroCadastroTermos("Um composto não pode ser pai de outro composto.")
    if pai.arquivado:
        raise ErroCadastroTermos("O termo-pai está arquivado.")
    por_idioma = contextos.get(pai.idioma) if isinstance(contextos, dict) else None
    ctx = por_idioma.get(variante) if isinstance(por_idioma, dict) else None
    if not isinstance(ctx, str) or not ctx.strip():
        raise ErroCadastroTermos("Não há contexto de composto para o idioma do termo-pai.")
    if variante == "A":
        termo_pai = modelos.Termo(pai.id, pai.texto, pai.idioma, pai.grupo, pai.pai)
        texto = servicos.termo_composto("", termo_pai, ctx).query
    else:
        texto = f"{pai.texto} {ctx}"
    if len(texto) > LIMITE_TEXTO:
        raise ErroCadastroTermos("O texto do composto passa de 300 caracteres.")
    return texto


def versao_cadastro(termos, conjuntos) -> str:
    """Calcula a versão canônica (12 caracteres hex do SHA-256) do catálogo."""
    termos_lista = sorted(termos, key=lambda t: t.id)
    if len({t.id for t in termos_lista}) != len(termos_lista):
        raise ValueError("Termo repetido no catálogo.")
    conjuntos_lista = sorted(conjuntos, key=lambda c: c.nome)
    if len({c.nome for c in conjuntos_lista}) != len(conjuntos_lista):
        raise ValueError("Conjunto repetido no catálogo.")
    canonico = json.dumps(
        {
            "termos": [asdict(t) for t in termos_lista],
            "conjuntos": [asdict(c) for c in conjuntos_lista],
        },
        sort_keys=True,
        ensure_ascii=False,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonico.encode("utf-8")).hexdigest()[:12]


def _numero_do_codigo(codigo: str) -> int:
    m = re.search(r"([0-9]+)$", codigo)
    return int(m.group(1)) if m else 0


def cadastro_de_linhas(linhas_termos, linhas_conjuntos) -> tuple[list[TermoCadastro], list[ConjuntoCadastro]]:
    """Mapeia e ordena linhas do banco em `(termos, conjuntos)` do cadastro."""
    conjuntos = [
        ConjuntoCadastro(
            nome=r["nome"],
            descricao=r["descricao"],
            arquivado=bool(r["arquivado"]),
        )
        for r in sorted(linhas_conjuntos, key=lambda r: r["nome"])
    ]
    termos = [
        TermoCadastro(
            id=r["codigo"],
            texto=r["texto"],
            idioma=r["idioma"],
            grupo=r["grupo"],
            conjunto=r["conjunto"],
            pai=r["pai"],
            variante=r["variante"],
            arquivado=bool(r["arquivado"]),
        )
        for r in sorted(linhas_termos, key=lambda r: (r["conjunto"], _numero_do_codigo(r["codigo"]), r["codigo"]))
    ]
    return termos, conjuntos


def opcoes_do_cadastro(termos, conjuntos) -> dict | None:
    """Converte `(termos, conjuntos)` do cadastro nas opções ativas do painel, ou `None` se `termos` estiver vazio."""
    if not termos:
        return None
    conjuntos_ativos = {c.nome for c in conjuntos if not c.arquivado}
    ativos = [t for t in termos if not t.arquivado and t.conjunto in conjuntos_ativos]
    return {
        "termos": {t.id: t.texto for t in ativos},
        "conjunto_da_consulta": {t.id: t.conjunto for t in ativos},
        "conjuntos": tuple(c.nome for c in conjuntos if not c.arquivado),
    }


def vigente_do_cadastro(termos, conjuntos) -> tuple[list[modelos.Termo], dict[str, tuple[modelos.Termo, ...]], str]:
    """Converte `(termos, conjuntos)` do cadastro em `(lista_termos, por_conjunto, versao)` para buscas e estimativa."""
    conjuntos_ativos = {c.nome for c in conjuntos if not c.arquivado}
    ativos = [t for t in termos if not t.arquivado and t.conjunto in conjuntos_ativos]
    lista = [modelos.Termo(t.id, t.texto, t.idioma, f"conjunto_{t.conjunto}", t.pai) for t in ativos]
    agrupados: dict[str, list[modelos.Termo]] = {c.nome: [] for c in conjuntos if not c.arquivado}
    for t, modelo in zip(ativos, lista):
        agrupados[t.conjunto].append(modelo)
    por_conjunto = {nome: tuple(itens) for nome, itens in agrupados.items() if itens}
    return lista, por_conjunto, versao_cadastro(termos, conjuntos)
