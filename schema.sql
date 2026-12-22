-- Aluguel Seguro — schema MVP para Neon (Postgres)
-- Rodar no SQL Editor do Neon, projeto novo separado do Supabase.
-- Não roda sozinho: execute manualmente após criar o projeto.

create extension if not exists pgcrypto;

create table if not exists proprietarios (
  id uuid primary key default gen_random_uuid(),
  nome text not null,
  email text not null unique,
  telefone text,
  cpf_cnpj text,
  rg text,
  estado_civil text,
  profissao text,
  endereco text,
  chave_pix text, -- chave Pix do proprietário: CPF, e-mail, telefone ou aleatória
  cidade text, -- cidade do recebedor, usada no BR Code do Pix
  asaas_wallet_id text, -- opcional, só se usar Asaas com split
  senha_hash text, -- hash da senha do cadastro (nunca em texto puro)
  plano text default 'essencial', -- essencial | profissional | premium (sem plano gratis permanente)
  assinatura_status text default 'teste', -- teste | ativo | inadimplente
  teste_ate date default (current_date + 30), -- 30 dias de teste no Essencial
  proximo_vencimento date,
  plano_pendente text, -- plano aguardando confirmação do Pix da mensalidade
  assinatura_txid text,
  assinatura_comprovante_hash text,
  assinatura_comprovante_nome text,
  assinatura_comprovante_em timestamptz,
  assinatura_confirmada_em timestamptz,
  criado_em timestamptz not null default now()
);

create table if not exists imoveis (
  id uuid primary key default gen_random_uuid(),
  proprietario_id uuid not null references proprietarios(id),
  endereco text not null,
  cidade text,
  uf text,
  valor_aluguel numeric(12,2) not null,
  quartos int,
  vagas int,
  metragem_m2 numeric(8,2),
  comodos text,
  matricula text,
  inscricao_iptu text,
  finalidade text default 'residencial', -- residencial | comercial
  fotos_url text[],
  disponivel boolean not null default true,
  criado_em timestamptz not null default now()
);

create table if not exists inquilinos (
  id uuid primary key default gen_random_uuid(),
  nome text not null,
  email text,
  telefone text,
  cpf text,
  rg text,
  estado_civil text,
  profissao text,
  endereco text,
  renda_mensal numeric(12,2),
  garantia_tipo text, -- fiador | seguro_fianca | caucao | sem_garantia
  garantia_detalhe text,
  senha_hash text, -- login do inquilino (hash werkzeug, definido pelo proprietário)
  proprietario_id uuid references proprietarios(id), -- dono do cadastro (migração 010; null = órfão antigo/admin)
  criado_em timestamptz not null default now()
);

-- E-mail único por proprietário (migração 010), não no sistema inteiro.
create index if not exists idx_inquilinos_proprietario on inquilinos(proprietario_id);
create unique index if not exists idx_inquilinos_proprietario_email
  on inquilinos(proprietario_id, lower(email))
  where proprietario_id is not null and email is not null and email <> '';

create table if not exists contratos (
  id uuid primary key default gen_random_uuid(),
  imovel_id uuid not null references imoveis(id),
  inquilino_id uuid not null references inquilinos(id),
  proprietario_id uuid not null references proprietarios(id),
  valor numeric(12,2) not null,
  inicio date not null,
  fim date not null,
  multa_pct numeric(5,2),
  multa_atraso_pct numeric(5,2) default 2,
  dia_vencimento int default 10,
  indice_reajuste text default 'IPCA',
  despesas text,
  fiador_nome text,
  fiador_cpf text,
  fiador_rg text,
  reajuste_regra text,
  pdf_url text,
  govbr_codigo_validacao text,
  assinado_em timestamptz,
  status text not null default 'rascunho', -- rascunho | assinado | encerrado
  criado_em timestamptz not null default now()
);

create table if not exists pagamentos (
  id uuid primary key default gen_random_uuid(),
  contrato_id uuid not null references contratos(id),
  vencimento date not null,
  valor numeric(12,2) not null,
  meio text, -- pix | boleto | cartao
  asaas_charge_id text, -- opcional, só se usar Asaas
  txid text unique, -- identificador Pix direto, ex.: ALUGUEL20261267977E3D
  comprovante_hash text, -- SHA-256 do comprovante enviado
  comprovante_nome text,
  status text not null default 'pendente', -- pendente | pago | atrasado | cancelado
  pago_em timestamptz,
  split_proprietario_pct numeric(5,2) default 95,
  criado_em timestamptz not null default now()
);

create table if not exists vistorias (
  id uuid primary key default gen_random_uuid(),
  contrato_id uuid not null references contratos(id),
  tipo text not null, -- entrada | saida
  fotos_url text[],
  observacoes text,
  realizada_em timestamptz,
  criada_em timestamptz not null default now()
);

create table if not exists manutencoes (
  id uuid primary key default gen_random_uuid(),
  contrato_id uuid not null references contratos(id),
  titulo text not null,
  descricao text,
  foto_url text,
  status text not null default 'aberto', -- aberto | em_andamento | resolvido
  criado_em timestamptz not null default now()
);

create table if not exists eventos_timeline (
  id uuid primary key default gen_random_uuid(),
  contrato_id uuid references contratos(id),
  imovel_id uuid references imoveis(id),
  tipo text not null, -- cadastro | contrato_assinado | pagamento | atraso | vistoria | aviso
  descricao text not null,
  ator text,
  criado_em timestamptz not null default now()
);


create table if not exists analises_inquilino (
  id uuid primary key default gen_random_uuid(),
  contrato_id uuid not null unique references contratos(id),
  proprietario_id uuid not null references proprietarios(id),
  inquilino_id uuid not null references inquilinos(id),
  autorizacao_consulta boolean not null default false,
  autorizacao_em date,
  renda_mensal numeric(12,2),
  profissao text,
  garantia_tipo text,
  caucao_valor numeric(12,2),
  referencias text,
  documentos_recebidos text[] not null default '{}',
  consulta_resultado text not null default 'nao_consultado', -- nao_consultado | sem_restricao | com_restricao
  consulta_data date,
  consulta_observacao text,
  decisao text, -- aceitar | aceitar_caucao_maior | recusar
  decisao_em timestamptz,
  decisao_observacao text,
  criado_em timestamptz not null default now(),
  atualizado_em timestamptz not null default now()
);

create index if not exists idx_pagamentos_contrato on pagamentos(contrato_id);
create index if not exists idx_eventos_contrato on eventos_timeline(contrato_id);
create index if not exists idx_imoveis_proprietario on imoveis(proprietario_id);
create index if not exists idx_manutencoes_contrato on manutencoes(contrato_id);
create index if not exists idx_analises_contrato on analises_inquilino(contrato_id);
create index if not exists idx_analises_proprietario on analises_inquilino(proprietario_id);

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
  detalhe text,
  criado_em timestamptz not null default now(),
  enviado_em timestamptz,
  unique (pagamento_id, tipo)
);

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

create index if not exists idx_lembretes_proprietario on lembretes_cobranca(proprietario_id, status, criado_em desc);
create index if not exists idx_lembretes_contrato on lembretes_cobranca(contrato_id);
create index if not exists idx_aceites_contrato on aceites_contrato(contrato_id);

-- Token do link do inquilino (migração 009): hash, expiração e revogação.
create table if not exists tokens_link_inquilino (
  id uuid primary key default gen_random_uuid(),
  contrato_id uuid not null references contratos(id) on delete cascade,
  token_hash text not null unique,
  expira_em timestamptz not null,
  revogado_em timestamptz,
  criado_em timestamptz not null default now()
);
create index if not exists idx_tokens_link_contrato
  on tokens_link_inquilino(contrato_id, revogado_em, expira_em);
