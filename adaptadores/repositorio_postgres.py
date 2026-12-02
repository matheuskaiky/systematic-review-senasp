"""Gravacoes do painel no PostgreSQL (painel na nuvem, D96): os mesmos metodos do RepositorioSQLite (herdados), sobre a
conexao compativel. Nao aplica esquema (as migracoes fazem isso) e nao copia arquivo de banco: a recuperacao fica com o
historico e as branches do Neon. A coleta e a classificacao continuam no SQLite local."""
from contextlib import contextmanager
import logging

from adaptadores.postgres.conexao import ConexaoPostgres
from adaptadores.repositorio_sqlite import RepositorioSQLite
from dominio.erros import ColetaEmAndamento


class RepositorioPostgres(RepositorioSQLite):
    def __init__(self, pool, chaves):
        self.conn = ConexaoPostgres(pool, chaves)

    @contextmanager
    def trava_de_coleta(self):
        """Trava consultiva de sessao da coleta no esquema atual; recusa coleta paralela no mesmo banco."""
        if not self.conn.tentar_trava_de_coleta():
            raise ColetaEmAndamento()
        try:
            yield
        finally:
            try:
                self.conn.liberar_trava_de_coleta()
            except Exception as e:
                logging.warning("Trava de coleta não liberada: %s", type(e).__name__)
                self.conn.descartar()

    def copia_de_seguranca(self, pasta, manter=10, sufixo="painel"):
        """Nada a copiar: o Neon guarda o historico do banco (restauracao por ponto no tempo e branches)."""
        return ""
