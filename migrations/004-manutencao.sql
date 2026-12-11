-- 004-manutencao.sql — chamados de manutenção abertos pelo inquilino.
-- Rodar no SQL Editor do Neon (uma vez).

create table if not exists manutencoes (
  id uuid primary key default gen_random_uuid(),
  contrato_id uuid not null references contratos(id),
  titulo text not null,
  descricao text,
  foto_url text,
  status text not null default 'aberto', -- aberto | em_andamento | resolvido
  criado_em timestamptz not null default now()
);

create index if not exists idx_manutencoes_contrato on manutencoes(contrato_id);
create index if not exists idx_manutencoes_status on manutencoes(status);
