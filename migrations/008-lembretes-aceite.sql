-- Aluguel Seguro — migração 008: lembretes automáticos + aceite no app
-- Idempotente: pode rodar mais de uma vez no SQL Editor do Neon.
-- Sem ela: o job de atrasos continua funcionando (só não gera lembrete)
-- e o aceite no app avisa que falta a migração.

-- Fila de lembretes de cobrança gerados pelo job diário.
-- canal email = enviado de verdade pelo provedor configurado;
-- canal whatsapp = link wa.me pronto aguardando o proprietário tocar
-- (NÃO é envio automático de WhatsApp).
create table if not exists lembretes_cobranca (
  id uuid primary key default gen_random_uuid(),
  pagamento_id uuid not null references pagamentos(id),
  contrato_id uuid not null references contratos(id),
  proprietario_id uuid references proprietarios(id),
  inquilino_id uuid references inquilinos(id),
  tipo text not null, -- 3_dias_antes | vencimento | atraso
  canal text not null default 'whatsapp', -- email | whatsapp | nenhum
  status text not null default 'aguardando_whatsapp',
  -- enviado_email | aguardando_whatsapp | sem_contato | erro_email
  mensagem text not null,
  whatsapp_url text,
  email_destino text,
  detalhe text, -- provedor/erro, sem segredo
  criado_em timestamptz not null default now(),
  enviado_em timestamptz,
  unique (pagamento_id, tipo)
);

create index if not exists idx_lembretes_proprietario
  on lembretes_cobranca(proprietario_id, status, criado_em desc);
create index if not exists idx_lembretes_contrato
  on lembretes_cobranca(contrato_id);

-- Aceite eletrônico registrado no app (além do gov.br).
-- Registro interno complementar: não substitui a assinatura gov.br.
create table if not exists aceites_contrato (
  id uuid primary key default gen_random_uuid(),
  contrato_id uuid not null references contratos(id),
  proprietario_id uuid references proprietarios(id),
  inquilino_id uuid references inquilinos(id),
  papel text not null, -- proprietario | inquilino
  nome text not null,
  cpf_mascarado text,
  ip text,
  user_agent text,
  hash_contrato text not null,
  texto_aceite text not null,
  aceito_em timestamptz not null default now(),
  unique (contrato_id, papel, hash_contrato)
);

create index if not exists idx_aceites_contrato
  on aceites_contrato(contrato_id);
