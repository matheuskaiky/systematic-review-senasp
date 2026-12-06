"""Lista e página da execução em linguagem simples (/acompanhar e /acompanhar/{run_id}), ao lado da página técnica da auditoria."""
import json

from fastapi import Request
from fastapi.responses import HTMLResponse

from painel import execucao_visual
from painel.rotulos import TECNOLOGIAS


def _metricas(bruto):
    """O dicionário de métricas da execução; o que não for um JSON de objeto (ou for fundo demais) vira vazio."""
    if not isinstance(bruto, str):
        return {}
    try:
        valor = json.loads(bruto)
    except (ValueError, RecursionError):
        return {}
    return valor if isinstance(valor, dict) else {}


def registrar(c):
    """Registra GET /acompanhar/{run_id} em c.app."""

    @c.app.get("/acompanhar", response_class=HTMLResponse)
    def acompanhar_lista(request: Request):
        if not c.leitura.existe():
            return c.sem_banco(request)
        itens = [{"run_id": e["run_id"], "nome": execucao_visual.nome_do_tipo(e["comando"]),
                  "situacao": execucao_visual.situacao(e["status"], e["iniciado_em"], e["finalizado_em"])}
                 for e in c.leitura.execucoes()]
        return c.pagina(request, "acompanhar_lista.html", itens=itens)

    @c.app.get("/acompanhar/{run_id}", response_class=HTMLResponse)
    def acompanhar_execucao(request: Request, run_id: str):
        if not c.leitura.existe():
            return c.sem_banco(request)
        e = c.leitura.execucao(run_id)
        if e is None:
            return c.erro(request, 404, "Execução não encontrada", f"Não existe a execução “{run_id[:60]}”.")
        fam = execucao_visual.familia(e["comando"])
        h = execucao_visual.historia(e["comando"], e["status"], e["funil"], c.leitura.resumo_visual(run_id), _metricas(e["metricas_json"]))
        lista = c.leitura.encontrados(run_id, fam, 50)
        if lista is not None:
            for item in lista["itens"]:
                if item["tipo"] == "achado":
                    item["detalhe"] = TECNOLOGIAS.get(item["detalhe"], item["detalhe"])
        situacao = execucao_visual.situacao(e["status"], e["iniciado_em"], e["finalizado_em"])
        return c.pagina(request, "acompanhar.html", e=e, h=h, lista=lista, situacao=situacao)
