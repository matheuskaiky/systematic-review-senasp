"""A rota DSpace de item (bundles e bitstreams) baixa o conteúdo pelo mesmo AM._baixar_conteudo_dspace da rota de
bitstream: um só passo de download do conteúdo, nunca uma cópia."""
import aplicacao.matriz as AM
from test_documentos_dspace import BITS, BUNDLES, C1, OK_BITS, OK_BUNDLES, OK_PDF, PAG, U, _obter, amb  # noqa: F401


def test_rota_de_item_usa_o_mesmo_baixador_de_conteudo(amb, monkeypatch):  # noqa: F811
    vistos = []
    monkeypatch.setattr(AM, "_baixar_conteudo_dspace", lambda *a, **k: vistos.append(a) or ("marcado", None))
    link = f"https://repo.exemplo.br/items/{U}"
    r, f = _obter(amb, {link: PAG, BUNDLES: OK_BUNDLES, BITS: OK_BITS, C1: OK_PDF}, link)
    assert r == [{"artigo_id": 1, "situacao": "marcado"}] and len(vistos) == 1 and C1 in vistos[0]
    assert C1 not in f.pedidos                                       # o próprio helper (trocado aqui) é quem baixaria
