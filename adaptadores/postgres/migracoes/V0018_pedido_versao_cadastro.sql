-- Registra a versão do cadastro de termos usada na prévia do pedido de execução paga.

ALTER TABLE pedidos_execucao_paga ADD COLUMN IF NOT EXISTS versao_cadastro TEXT COLLATE "C";
