"""Busca por frase: transforma a frase num vetor por uma chamada paga ao provedor de embeddings, registrada como execução
(RB48-06b). Antes de pagar, confere o cache de vetores e o limite diário da pessoa usuária."""
import logging

from aplicacao.comum import item_gravado
from dominio import busca_sentido as DB
from dominio import embeddings as E
from dominio.erros import ErroBuscaSentido

T_FALHA = "A busca por sentido não respondeu agora; tente de novo em instantes."


def vetor_da_frase(repo, bruto, gerador, frase, usuario_id, agora, limite_diario, config_hash, config_json, segredos=()):
    """Devolve o vetor da frase. Frase no cache: devolve sem chamada, sem execução e sem reserva do limite."""
    texto = DB.limpar_frase(frase)
    chave = DB.chave_consulta(texto, gerador.nome, gerador.modelo, gerador.dimensao)

    em_cache = repo.vetor_em_cache(chave, gerador.nome, gerador.modelo, gerador.dimensao)
    if em_cache is not None:
        return em_cache

    if repo.reservar_busca_sentido(usuario_id, agora, limite_diario) is None:
        raise ErroBuscaSentido(f"Você já fez {limite_diario} buscas por sentido hoje; o limite volta amanhã.")

    run_id = repo.iniciar_execucao("buscar-por-sentido", config_hash, config_json, None)
    repo.registrar_metrica(run_id, "busca_sentido_limite_diario", limite_diario)
    try:
        vetor = _chamar_provedor(repo, bruto, run_id, gerador, texto, chave, agora, segredos)
    except BaseException:
        _encerrar(repo, run_id, "falhou")
        raise
    repo.finalizar_execucao(run_id, "concluida")
    return vetor


def _chamar_provedor(repo, bruto, run_id, gerador, texto, chave, agora, segredos):
    try:
        vetores, reg = gerador.gerar([(None, texto)], "consulta")
    except Exception:
        raise ErroBuscaSentido(T_FALHA) from None

    with item_gravado(repo, bruto, run_id, "busca_sentido", "frase", chave[:16], chave, reg, segredos):
        pass

    if not reg.sucesso or not isinstance(vetores, (list, tuple)) or len(vetores) != 1:
        raise ErroBuscaSentido(T_FALHA)
    try:
        vetor = E.floats_do_vetor(vetores[0], gerador.dimensao, "vetor inválido")
    except ValueError:
        raise ErroBuscaSentido(T_FALHA) from None

    try:
        repo.guardar_vetor_consulta(chave, gerador.nome, gerador.modelo, gerador.dimensao, vetor, agora)
    except Exception:
        logging.error("O vetor da consulta não entrou no cache; a chamada paga já está registrada. chave=%s", chave[:16])
    return vetor


def _encerrar(repo, run_id, status):
    """Fecha a execução sem esconder o erro original de quem chamou."""
    try:
        repo.finalizar_execucao(run_id, status)
    except Exception:
        logging.error("A execução %s não foi fechada como %s; segue o erro original.", run_id, status)
