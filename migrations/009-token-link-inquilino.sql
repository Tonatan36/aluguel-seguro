-- Aluguel Seguro — migração 009: token do link do inquilino
-- Idempotente: pode rodar mais de uma vez no SQL Editor do Neon.
--
-- Antes, o link da área do inquilino era só o ID do contrato
-- (inquilino.html?contrato=ID), sem expiração e sem revogação.
-- Agora o proprietário gera um token (POST
-- /api/contratos/<id>/link-inquilino); o banco guarda só o hash
-- SHA-256, com validade (expira_em) e revogação (revogado_em).
-- Sem esta migração, gerar link responde 503 pedindo a 009 e o
-- acesso por link fica fechado (login do inquilino continua).

create table if not exists tokens_link_inquilino (
  id uuid primary key default gen_random_uuid(),
  contrato_id uuid not null references contratos(id) on delete cascade,
  token_hash text not null unique, -- SHA-256 do token; nunca o token em claro
  expira_em timestamptz not null,
  revogado_em timestamptz,
  criado_em timestamptz not null default now()
);

create index if not exists idx_tokens_link_contrato
  on tokens_link_inquilino(contrato_id, revogado_em, expira_em);
