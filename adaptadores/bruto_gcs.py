"""Armazenamento bruto no Cloud Storage pela API JSON (sem SDK)."""
import hashlib
import math
import re
import uuid
from urllib.parse import quote

from dominio.erros import ErroArmazenamento
from infra.http import chamar, limpar_segredos

METADADOS_TOKEN_URL = (
    "http://metadata.google.internal/computeMetadata/v1/instance/service-accounts/default/token"
)
UPLOAD_URL = "https://storage.googleapis.com/upload/storage/v1/b/{bucket}/o"
DOWNLOAD_URL = "https://storage.googleapis.com/storage/v1/b/{bucket}/o/"

_TOKEN_MIN_CHARS = 16
_RE_BUCKET = re.compile(r"[a-z0-9][a-z0-9._-]{1,61}[a-z0-9]")
_RE_PREFIXO = re.compile(r"(?:[a-z0-9_-]+/)+")
_RE_CAMINHO_RELATIVO = re.compile(r"[A-Za-z0-9._/-]+")


def validar_token(token) -> str:
    if not isinstance(token, str) or len(token.strip()) < _TOKEN_MIN_CHARS:
        raise ErroArmazenamento("Token do Cloud Run indisponível.")
    return token


def token_do_cloud_run() -> str:
    """Obtém o token de acesso do servidor de metadados do Cloud Run."""
    r = chamar("GET", METADADOS_TOKEN_URL, headers={"Metadata-Flavor": "Google"}, timeout=10)
    if r["erro"] is not None or not (200 <= (r["http_status"] or 0) < 300) or r["resp"] is None:
        raise ErroArmazenamento("Token do Cloud Run indisponível.")
    try:
        dados = r["resp"].json()
    except ValueError:
        raise ErroArmazenamento("Token do Cloud Run indisponível.") from None
    if not isinstance(dados, dict):
        raise ErroArmazenamento("Token do Cloud Run indisponível.")
    return validar_token(dados.get("access_token"))


def _erro_gcs(prefixo_msg: str, r: dict, token: str) -> ErroArmazenamento:
    erro = r["erro"] if r["erro"] is not None else f"HTTP {r['http_status']}"
    erro = limpar_segredos(str(erro), {token})
    return ErroArmazenamento(f"{prefixo_msg}: {erro}")


class BrutoGCS:
    """Armazenamento de arquivos brutos no Cloud Storage com o mesmo contrato de BrutoLocal."""

    nome = "gcs"

    def __init__(self, bucket, prefixo="", prefixo_relativos=None, obter_token=None, timeout=60):
        if not isinstance(bucket, str) or _RE_BUCKET.fullmatch(bucket) is None:
            raise ValueError("bucket do Cloud Storage inválido")
        if not isinstance(prefixo, str) or (prefixo != "" and _RE_PREFIXO.fullmatch(prefixo) is None):
            raise ValueError("prefixo do Cloud Storage inválido")
        if prefixo_relativos is not None and (
            not isinstance(prefixo_relativos, str) or _RE_PREFIXO.fullmatch(prefixo_relativos) is None
        ):
            raise ValueError("prefixo dos caminhos relativos do Cloud Storage inválido")
        if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or not math.isfinite(timeout) or timeout <= 0:
            raise ValueError("timeout inválido")
        self.bucket = bucket
        self.prefixo = prefixo
        self.prefixo_relativos = prefixo_relativos
        self.obter_token = obter_token
        self.timeout = timeout

    def _token(self) -> str:
        return validar_token((self.obter_token or token_do_cloud_run)())

    def _nome_relativo(self, caminho) -> str:
        """Nome do objeto de um caminho relativo à pasta `prefixo_relativos`; recusa o que sai dela."""
        partes = caminho.split("/") if isinstance(caminho, str) else []
        valido = (
            self.prefixo_relativos is not None
            and isinstance(caminho, str)
            and _RE_CAMINHO_RELATIVO.fullmatch(caminho) is not None
            and not caminho.startswith("/")
            and all(p not in ("", ".", "..") for p in partes)
        )
        if not valido:
            raise ValueError(f"Caminho fora do bucket de arquivos brutos: {caminho!r}")
        return self.prefixo_relativos + caminho

    def _nome_gs(self, caminho) -> str:
        """Nome do objeto de um caminho `gs://` do bucket e do prefixo deste armazenamento."""
        base = f"gs://{self.bucket}/"
        if not isinstance(caminho, str) or not caminho.startswith(base):
            raise ValueError(f"Caminho fora do bucket de arquivos brutos: {caminho!r}")
        nome = caminho[len(base):]
        partes = nome.split("/")
        if not nome or not nome.startswith(self.prefixo) or "" in partes or ".." in partes:
            raise ValueError(f"Caminho fora do bucket de arquivos brutos: {caminho!r}")
        return nome

    def salvar(self, categoria, run_id, chave, dados, ext):
        """Envia `dados` sem sobrescrever objetos existentes e devolve `(gs://..., sha256)`."""
        nome = f"{self.prefixo}{categoria}/{run_id}/{chave[:16]}_{uuid.uuid4().hex[:6]}.{ext}"
        token = self._token()
        r = chamar(
            "POST",
            UPLOAD_URL.format(bucket=self.bucket),
            params={"uploadType": "media", "name": nome, "ifGenerationMatch": "0"},
            headers={"Authorization": f"Bearer {token}", "Content-Type": "application/octet-stream"},
            corpo=dados,
            timeout=self.timeout,
            max_tentativas=1,
        )
        # TODO(verificar): código de sucesso do upload simples (a documentação não o fixa; aceitamos qualquer 2xx)
        if r["erro"] is None and 200 <= (r["http_status"] or 0) < 300:
            return f"gs://{self.bucket}/{nome}", hashlib.sha256(dados).hexdigest()
        if r["http_status"] == 412:
            raise ErroArmazenamento("Falha ao gravar no Cloud Storage: o objeto já existe")
        raise _erro_gcs("Falha ao gravar no Cloud Storage", r, token)

    def ler(self, caminho):
        """Baixa os bytes de `caminho` (gs:// do bucket ou relativo à pasta `prefixo_relativos`), recusando o que sai deles."""
        if isinstance(caminho, str) and not caminho.startswith("gs://"):
            nome = self._nome_relativo(caminho)
        else:
            nome = self._nome_gs(caminho)
        token = self._token()
        r = chamar(
            "GET",
            DOWNLOAD_URL.format(bucket=self.bucket) + quote(nome, safe=""),
            params={"alt": "media"},
            headers={"Authorization": f"Bearer {token}"},
            timeout=self.timeout,
        )
        if r["erro"] is None and 200 <= (r["http_status"] or 0) < 300 and r["resp"] is not None:
            return r["resp"].content
        raise _erro_gcs("Falha ao ler do Cloud Storage", r, token)
