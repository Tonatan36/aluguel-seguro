-- Migração 006 — assinatura/mensalidade do proprietário (modo de teste).
-- Rodar 1 vez no SQL Editor do Neon. Idempotente (if not exists).
--
-- Planos (15/12/2026, sem plano grátis permanente): essencial
-- (R$ 39,90/mês, até 3 imóveis) | profissional (R$ 69/mês, até 10) |
-- premium (R$ 119/mês, até 20). Preço/limite vivem no código
-- (backend/assinatura.py); esta migração não precisa ser refeita.
-- Status: teste | ativo | inadimplente (teste vencido sem assinar vira
-- bloqueio leve no código, sem apagar dados).
-- Contas existentes e novas começam com 30 dias de teste no Essencial
-- (teste_ate = hoje + 30).
-- Cobrança: Pix direto para a chave configurada no ambiente do servidor
-- (ASSINATURA_CHAVE_PIX / ASSINATURA_NOME / ASSINATURA_CIDADE), sem
-- gateway. O proprietário envia o comprovante e o admin confirma
-- manualmente, ativando 30 dias. Sem as variáveis, a tela mostra que a
-- cobrança ainda não foi ativada e nenhum Pix é gerado.

alter table proprietarios add column if not exists plano text default 'essencial';
alter table proprietarios add column if not exists assinatura_status text default 'teste';
alter table proprietarios add column if not exists teste_ate date default (current_date + 30);
alter table proprietarios add column if not exists proximo_vencimento date;
alter table proprietarios add column if not exists plano_pendente text;
alter table proprietarios add column if not exists assinatura_txid text;
alter table proprietarios add column if not exists assinatura_comprovante_hash text;
alter table proprietarios add column if not exists assinatura_comprovante_nome text;
alter table proprietarios add column if not exists assinatura_comprovante_em timestamptz;
alter table proprietarios add column if not exists assinatura_confirmada_em timestamptz;

-- Contas que já existiam antes da migração: teste de 30 dias a partir de hoje.
update proprietarios set plano = 'essencial' where plano is null;
update proprietarios set assinatura_status = 'teste' where assinatura_status is null;
update proprietarios set teste_ate = current_date + 30
  where teste_ate is null and assinatura_status = 'teste';

-- Cadastros novos já nascem em teste (defaults das colunas).
alter table proprietarios alter column plano set default 'essencial';
alter table proprietarios alter column assinatura_status set default 'teste';
alter table proprietarios alter column teste_ate set default (current_date + 30);
