"""Executor de coleta no Cloud Run: dispara uma execução do Job com argumentos substituídos."""
import math
import re

from adaptadores import bruto_gcs
from adaptadores.executor_processo_local import validar_argumentos_coleta
from dominio.erros import ErroArmazenamento, ErroDisparo
from infra.http import chamar, limpar_segredos

URL = "https://run.googleapis.com/v2/projects/{projeto}/locations/{regiao}/jobs/{job}:run"
_RE_IDENT = re.compile(r"[a-z][a-z0-9-]{0,62}")


class ExecutorCloudRun:
    """Dispara uma coleta no Job do Cloud Run pela API REST v2 (sem retentativa automática)."""

    nome = "cloud_run"

    def __init__(self, projeto, regiao, job, obter_token=None, timeout=30):
        if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or not math.isfinite(timeout) or timeout <= 0:
            raise ValueError("timeout inválido")
        for campo, valor in (("projeto", projeto), ("regiao", regiao), ("job", job)):
            if not isinstance(valor, str) or _RE_IDENT.fullmatch(valor) is None:
                raise ValueError(f"{campo} do Cloud Run inválido")
        self.projeto = projeto
        self.regiao = regiao
        self.job = job
        self.obter_token = obter_token
        self.timeout = timeout

    def disparar(self, argumentos: list[str]) -> str:
        """Dispara o Job com `argumentos` (nunca repete nem segue redirecionamentos) e devolve o nome da operação."""
        validar_argumentos_coleta(argumentos)
        try:
            token_bruto = (self.obter_token or bruto_gcs.token_do_cloud_run)()
            token = bruto_gcs.validar_token(token_bruto)
        except ErroArmazenamento:
            raise ErroDisparo("Falha ao disparar a coleta no Cloud Run: token indisponível", False) from None

        # TODO(verificar): com imagem sem ENTRYPOINT, os args substituídos são o comando inteiro (confirmar no primeiro disparo real)
        url = URL.format(projeto=self.projeto, regiao=self.regiao, job=self.job)
        r = chamar(
            "POST",
            url,
            json_body={
                "overrides": {
                    "containerOverrides": [{"args": ["python", "main.py", *argumentos]}],
                    "taskCount": 1,
                }
            },
            headers={"Authorization": f"Bearer {token}"},
            timeout=self.timeout,
            max_tentativas=1,
            allow_redirects=False,
        )
        status = r["http_status"]
        if r["erro"] is None and status is not None and 200 <= status < 300 and r["resp"] is not None:
            try:
                dados = r["resp"].json()
            except ValueError:
                dados = None
            nome_op = dados.get("name") if isinstance(dados, dict) else None
            if isinstance(nome_op, str) and nome_op:
                return nome_op
            raise ErroDisparo("Falha ao disparar a coleta no Cloud Run: resposta sem o nome da operação", True)

        erro = r["erro"] if r["erro"] is not None else f"HTTP {status}"
        erro = limpar_segredos(str(erro), {token})
        talvez = status is None or status >= 500
        raise ErroDisparo(f"Falha ao disparar a coleta no Cloud Run: {erro}", talvez)
