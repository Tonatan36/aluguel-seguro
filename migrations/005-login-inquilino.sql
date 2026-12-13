-- Migração 005 — login do inquilino.
-- Rodar 1 vez no SQL Editor do Neon. Idempotente (if not exists).
-- O proprietário define e-mail + senha inicial do inquilino na tela de
-- Contratos; a senha fica guardada como hash (werkzeug), nunca em texto puro.
alter table inquilinos add column if not exists email text;
alter table inquilinos add column if not exists senha_hash text;
create unique index if not exists idx_inquilinos_email_login
  on inquilinos (lower(email))
  where email is not null and email <> '';
