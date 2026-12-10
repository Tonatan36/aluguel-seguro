-- Migração Pix direto — rodar no SQL Editor do Neon, 1 vez.
-- Não apaga nada; só adiciona colunas ao banco que já existe.
alter table proprietarios add column if not exists chave_pix text;
alter table proprietarios add column if not exists cidade text;
alter table pagamentos add column if not exists txid text;
alter table pagamentos add column if not exists comprovante_hash text;
alter table pagamentos add column if not exists comprovante_nome text;
create unique index if not exists idx_pagamentos_txid on pagamentos(txid);
