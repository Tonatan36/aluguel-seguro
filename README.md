# Aluguel Seguro — MVP

SaaS de gestão de aluguel com foco na segurança do proprietário: contrato,
vistoria, pagamentos e avisos registrados numa linha do tempo única.
Desenho aprovado em 07/12/2026; kickoff do MVP em 08/12/2026.

## Stack do MVP (leve, para notebook Linux Mint)

- Frontend/backend simples: HTML/CSS/JS (sem servidor pesado local)
- Banco: Neon (Postgres grátis) — projeto separado do Supabase do CRM Aço Forte e do Casal Finanças
- Cobrança: Asaas em teste (Pix/boleto R$ 2,15; cartão à vista R$ 0,49 + 2,99%; sem mensalidade — conferir em 05/12/2026, reconferir no checkout)
- Split para o proprietário via `walletId` (ex.: 95% proprietário / 5% plataforma sobre o valor líquido)
- Assinatura: PDF gerado pelo app, assinatura no gov.br, PDF assinado guardado com código de validação

## Arquivos

- `schema.sql` — 7 tabelas do MVP: `proprietarios`, `imoveis`, `inquilinos`, `contratos`, `pagamentos`, `vistorias`, `eventos_timeline`. Rodar no SQL Editor do Neon após criar o projeto.
- `.env.example` — modelo de variáveis de ambiente (sem segredos reais)
- `cadastro-imovel.html` — primeira tela, ligada ao Neon pelo backend local
- `cadastro-inquilino.html` — segunda tela, ligada ao Neon pelo backend local
- `cadastro-contrato.html` — terceira tela, ligada ao Neon pelo backend local (status inicial `rascunho`)
- `backend/server.py` — backend local em Flask: `GET /api/proprietarios`, `POST /api/imoveis` (grava em `imoveis` e em `eventos_timeline`), `GET /api/inquilinos`, `POST /api/inquilinos` (grava em `inquilinos` e em `eventos_timeline`), `GET /api/contratos`, `POST /api/contratos` (grava em `contratos` e em `eventos_timeline`). A connection string fica só no `.env` local.

## Primeiro dia (passo a passo)

1. Criar conta grátis no Neon e projeto novo `aluguel-seguro`.
2. Rodar `schema.sql` no SQL Editor e conferir as 7 tabelas.
3. Guardar a connection string só em `.env` local (ignorado pelo git) — nunca no frontend público nem em print.
4. Telas mínimas: cadastro de proprietário, imóvel e inquilino, cada um gravando evento em `eventos_timeline`.
5. Contrato + cobrança só em teste (sandbox Asaas, split via walletId) antes de qualquer valor real.

## Ligar a tela ao Neon (no notebook)

Não mande a connection string no chat. Ela fica só no `.env` local:

1. No Neon, copie a connection string do projeto `aluguel-seguro`.
2. Na pasta do repo, copie `.env.example` para `.env` e cole a string em `DATABASE_URL=`.
3. Cadastre ao menos 1 proprietário no SQL Editor do Neon, ex.:
   `insert into proprietarios (nome, email) values ('Ewerton Natan', 'ewertonataneloa@gmail.com');`
4. Instale e rode o backend:
   ```
   cd backend
   pip install -r requirements.txt
   python3 server.py
   ```
5. Abra http://127.0.0.1:5000/ e cadastre o imóvel. O backend grava em `imoveis` e em `eventos_timeline`.
6. Confira no Neon: `select * from imoveis;` e `select * from eventos_timeline;`

## O que NÃO fazer no MVP

- Não usar o Supabase do CRM/Casal Finanças para o aluguel.
- Não expor a connection string do Neon no navegador.
- Não prometer negativação automática: Serasa/Juizado entram como dossiê (contrato + timeline + comprovantes), com revisão caso a caso.
