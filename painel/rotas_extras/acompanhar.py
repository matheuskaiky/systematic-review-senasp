"""Lista e página da execução em linguagem simples (/acompanhar e /acompanhar/{run_id}), ao lado da página técnica da auditoria."""
import json

from fastapi import Request
from fastapi.responses import HTMLResponse
from markupsafe import Markup

from painel import analises_blocos_vies, execucao_visual, formatacao as fmt, graficos, mapa_ufs
from painel.rotulos import TECNOLOGIAS

LEITURA_FAMILIAS = ("classificar", "pipeline-uf", "tudo")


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
        metricas = _metricas(e["metricas_json"])
        situacao = execucao_visual.situacao(e["status"], e["iniciado_em"], e["finalizado_em"])
        if fam == "triar-escopo":
            rt = c.leitura.resumo_triagem(run_id, 5)
            destinos = rt["destinos"]
            resumo = {"triados": sum(destinos.values()), "elegiveis": destinos["elegivel"],
                      "quarentena": destinos["quarentena"], "excluidos": destinos["excluido"]}
            h = execucao_visual.historia(e["comando"], e["status"], e["funil"], resumo, metricas)
            t = execucao_visual.triagem(rt, c.contexto.recortes_vies)
            barra = Markup(graficos.barra_empilhada(t["barra"], t["total"], "Destino dos itens lidos pela triagem"))
            return c.pagina(request, "acompanhar.html", e=e, h=h, lista=None, situacao=situacao, triagem=t, barra=barra)
        h = execucao_visual.historia(e["comando"], e["status"], e["funil"], c.leitura.resumo_visual(run_id), metricas)
        if fam in LEITURA_FAMILIAS:
            l = execucao_visual.leitura(c.leitura.resumo_leitura(run_id, 3), c.contexto.ufs, TECNOLOGIAS)
            mapa = Markup(graficos.mapa_do_brasil(l["mapa"], "Estados lidos nesta execução",
                                                  "Mapa do Brasil: cada estado lido é pintado conforme tenha achado confirmado, só classificado ou nenhum"))
            barras = (Markup(graficos.barras_horizontais(l["tecnologias"], "Sinais por tecnologia",
                                                         "Quantos sinais de uso de IA de cada tecnologia", fmt.numero,
                                                         analises_blocos_vies.MARGEM_ROTULOS, analises_blocos_vies.MAX_ROTULO))
                      if l["tecnologias"] else "")
            return c.pagina(request, "acompanhar.html", e=e, h=h, lista=None, situacao=situacao, leitura_pg=l, mapa=mapa,
                            barras=barras, credito_mapa=mapa_ufs.CREDITO)
        busca = None
        barras_busca = ""
        if fam in ("academico", "buscar-literatura"):
            rb = c.leitura.resumo_busca(run_id, fam)
            textos = {**c.contexto.termos, **c.leitura.textos_dos_termos([t["codigo"] for t in rb["termos"]])}
            busca = execucao_visual.busca(rb, textos)
            if busca["barras"]:
                barras_busca = Markup(graficos.barras_horizontais(
                    busca["barras"], "Obras por termo", "Obras distintas que cada termo trouxe nesta execução", fmt.numero,
                    analises_blocos_vies.MARGEM_ROTULOS, analises_blocos_vies.MAX_ROTULO))
        lista = c.leitura.encontrados(run_id, fam, 50)
        if lista is not None:
            for item in lista["itens"]:
                if item["tipo"] == "achado":
                    item["detalhe"] = TECNOLOGIAS.get(item["detalhe"], item["detalhe"])
        return c.pagina(request, "acompanhar.html", e=e, h=h, lista=lista, situacao=situacao, busca=busca, barras=barras_busca)
