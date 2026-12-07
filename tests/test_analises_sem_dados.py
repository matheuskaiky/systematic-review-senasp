"""Análises: os blocos de maturidade e de LGPD sem achados, e o de calibração sem verificação humana, mostram só o título e o
aviso, sem o gráfico vazio e sem os pares zerados (UX-58 C)."""
from painel import analises_blocos as AB

AVISO = "Sem achados classificados ainda."


def test_maturidade_sem_achados():
    b = AB.bloco_maturidade({"n_achados": 0, "celulas": [], "ufs": [], "regioes": {}})
    assert b == AB._bloco("maturidade", "Ainda não há achados para mapear", aviso=AVISO)


def test_lgpd_sem_achados():
    b = AB.bloco_lgpd({"n_achados": 0, "n_cita_lgpd": 0, "por_tecnologia": []})
    assert b == AB._bloco("lgpd", "Sem achados para medir a citação da LGPD", aviso=AVISO)


def test_calibracao_sem_verificacao_humana():
    b = AB.bloco_calibracao({"tem_dados_humanos": False, "n_achados": 12,
                             "por_confianca": [{"confianca": "alta", "n_verificados": 0, "n_confirmados": 0}]})
    assert b == AB._bloco("calibracao", "A IA sabe quando tem certeza? Ainda não dá para medir", aviso=AB.AVISO_SEM_HUMANOS,
                          texto=["Compara a confiança que o modelo declarou com o que a pessoa confirmou."],
                          pares=[("Achados no total", "12")])


def test_com_dados_os_blocos_continuam_com_grafico():
    lgpd = AB.bloco_lgpd({"n_achados": 4, "n_cita_lgpd": 1, "tem_dados_humanos": True,
                          "por_tecnologia": [{"tecnologia": "reconhecimento_facial", "n_achados": 4, "n_cita_lgpd": 1}]})
    assert lgpd["grafico"] and lgpd["pares"]
    cal = AB.bloco_calibracao({"tem_dados_humanos": True, "n_achados": 40, "n_verificados": 40,
                               "por_confianca": [{"confianca": "alta", "n_achados": 40, "n_verificados": 40, "n_confirmados": 30,
                                                  "n_descartados": 10}]})
    assert cal["grafico"]
