-- Aluguel Seguro — migração 010: inquilino amarrado ao proprietário
-- Idempotente: pode rodar mais de uma vez no SQL Editor do Neon.
--
-- Antes, cadastrar inquilino não gravava de quem ele era (órfão) e o
-- e-mail era único no sistema inteiro: um proprietário podia reservar
-- o e-mail do inquilino de outro, e o dono legítimo levava 409 depois.
-- Agora inquilinos.proprietario_id guarda o dono do cadastro e o
-- e-mail é único POR proprietário.
--
-- proprietario_id fica NULLABLE de propósito: inquilino antigo sem
-- contrato (órfão) e cadastro feito pelo admin não têm dono conhecido;
-- NOT NULL quebraria essas linhas. O app amarra o órfão ao dono quando
-- o contrato é criado. Quem já tem contrato é preenchido abaixo.
--
-- Ordem: rode esta migração ANTES ou logo depois do merge/deploy.
-- Sem ela, proprietário logado cadastrar inquilino responde 503
-- pedindo a 010 (não cria órfão, não quebra com 500); login do
-- inquilino, contratos e o resto seguem funcionando.

alter table inquilinos
  add column if not exists proprietario_id uuid references proprietarios(id);

-- Preenche quem já tem contrato: dono do contrato mais antigo.
update inquilinos i
set proprietario_id = c.proprietario_id
from (
  select distinct on (inquilino_id) inquilino_id, proprietario_id
  from contratos
  order by inquilino_id, criado_em
) c
where c.inquilino_id = i.id
  and i.proprietario_id is null;

create index if not exists idx_inquilinos_proprietario
  on inquilinos(proprietario_id);

-- E-mail único por proprietário (substitui o índice global da 005).
-- Criado antes de derrubar o global: se houver duplicado do mesmo
-- dono, a criação falha aqui e o índice global continua protegendo.
create unique index if not exists idx_inquilinos_proprietario_email
  on inquilinos(proprietario_id, lower(email))
  where proprietario_id is not null
    and email is not null and email <> '';

drop index if exists idx_inquilinos_email_login;
