-- Migração 003 — cadastro de proprietário com senha própria.
-- Rodar 1 vez no SQL Editor do Neon.
-- A senha fica guardada como hash (werkzeug), nunca em texto puro.
alter table proprietarios add column if not exists senha_hash text;
