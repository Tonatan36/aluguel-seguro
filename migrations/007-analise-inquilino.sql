-- Migração 007 — análise do inquilino (sem consulta paga).
-- Rodar 1 vez no SQL Editor do Neon. Idempotente.
--
-- O app NÃO consulta Serasa/SPC nem inventa score/dado de crédito.
-- O proprietário registra: autorização do inquilino, renda/profissão/
-- garantia/caução/referências e documentos recebidos, o resultado de
-- uma consulta externa que ELE fez (sem restrição / com restrição /
-- não consultado, com data e observação) e a decisão dele (aceitar /
-- aceitar com caução maior / recusar) — inclusive com restrição.
-- Consulta real é etapa futura, paga e com autorização expressa.
-- Análise é interna do proprietário: o inquilino não vê esta tabela.

create table if not exists analises_inquilino (
  id uuid primary key default gen_random_uuid(),
  contrato_id uuid not null unique references contratos(id),
  proprietario_id uuid not null references proprietarios(id),
  inquilino_id uuid not null references inquilinos(id),
  autorizacao_consulta boolean not null default false,
  autorizacao_em date,
  renda_mensal numeric(12,2),
  profissao text,
  garantia_tipo text, -- fiador | seguro_fianca | caucao | sem_garantia
  caucao_valor numeric(12,2),
  referencias text,
  documentos_recebidos text[] not null default '{}',
  consulta_resultado text not null default 'nao_consultado',
    -- nao_consultado | sem_restricao | com_restricao (informado pelo proprietário)
  consulta_data date,
  consulta_observacao text,
  decisao text, -- aceitar | aceitar_caucao_maior | recusar
  decisao_em timestamptz,
  decisao_observacao text,
  criado_em timestamptz not null default now(),
  atualizado_em timestamptz not null default now()
);

create index if not exists idx_analises_contrato on analises_inquilino(contrato_id);
create index if not exists idx_analises_proprietario on analises_inquilino(proprietario_id);
