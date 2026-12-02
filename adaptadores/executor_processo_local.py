"""Executor local de coleta: dispara um comando em processo em segundo plano no computador."""
from pathlib import Path
import subprocess
import sys

from dominio import execucao_paga, parametros_coleta
from dominio.erros import ErroDisparo

_RAIZ_PADRAO = object()


def validar_argumentos_coleta(argumentos) -> None:
    """Garante que `argumentos` é uma lista válida de comando disparável sem itens vazios nem NUL."""
    try:
        execucao_paga.comando_sha256(argumentos)
    except ValueError:
        raise ValueError("argumentos da coleta inválidos") from None
    if any(a == "" for a in argumentos) or argumentos[0] not in parametros_coleta.COMANDOS_DISPARAVEIS:
        raise ValueError("argumentos da coleta inválidos")


class ExecutorProcessoLocal:
    """Dispara um comando de coleta como processo independente em segundo plano."""

    nome = "processo_local"

    def __init__(self, raiz=_RAIZ_PADRAO, python=None):
        if raiz is _RAIZ_PADRAO:
            raiz = str(Path(__file__).resolve().parents[1])
        elif not isinstance(raiz, str) or not raiz or "\x00" in raiz:
            raise ValueError("raiz do projeto inválida")
        if python is not None and (not isinstance(python, str) or not python or "\x00" in python):
            raise ValueError("python inválido")
        self.raiz = raiz
        self.python = sys.executable if python is None else python

    def disparar(self, argumentos: list[str]) -> str:
        """Inicia `main.py` com `argumentos` em segundo plano e devolve `local:<pid>`."""
        validar_argumentos_coleta(argumentos)
        try:
            proc = subprocess.Popen(
                [self.python, "main.py", *argumentos],
                cwd=self.raiz,
                start_new_session=True,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except (OSError, ValueError) as e:
            raise ErroDisparo(f"Falha ao disparar a coleta no computador: {type(e).__name__}", False) from None
        return f"local:{proc.pid}"
