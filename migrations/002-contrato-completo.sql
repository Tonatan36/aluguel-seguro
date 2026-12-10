-- Migração contrato completo — rodar no SQL Editor do Neon, 1 vez.
-- Campos do checklist do contrato (VivaReal / Lei 8.245/1991).
alter table proprietarios add column if not exists rg text;
alter table proprietarios add column if not exists estado_civil text;
alter table proprietarios add column if not exists profissao text;
alter table proprietarios add column if not exists endereco text;
alter table inquilinos add column if not exists rg text;
alter table inquilinos add column if not exists estado_civil text;
alter table inquilinos add column if not exists profissao text;
alter table inquilinos add column if not exists endereco text;
alter table imoveis add column if not exists matricula text;
alter table imoveis add column if not exists inscricao_iptu text;
alter table imoveis add column if not exists metragem_m2 numeric(8,2);
alter table imoveis add column if not exists finalidade text default 'residencial';
alter table imoveis add column if not exists comodos text;
alter table contratos add column if not exists fiador_nome text;
alter table contratos add column if not exists fiador_cpf text;
alter table contratos add column if not exists fiador_rg text;
alter table contratos add column if not exists despesas text;
alter table contratos add column if not exists indice_reajuste text default 'IPCA';
alter table contratos add column if not exists dia_vencimento int default 10;
alter table contratos add column if not exists multa_atraso_pct numeric(5,2) default 2;
