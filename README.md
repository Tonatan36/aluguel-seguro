# Aluguel Seguro — MVP

SaaS de gestão de aluguel com foco na segurança do proprietário: contrato,
vistoria, pagamentos e avisos registrados numa linha do tempo única.
Desenho aprovado em 07/12/2026; kickoff do MVP em 08/12/2026.

## Stack do MVP (leve, para notebook Linux Mint)

- Frontend/backend simples: HTML/CSS/JS (sem servidor pesado local)
- Banco: Neon (Postgres grátis) — projeto separado do Supabase do CRM Aço Forte e do Casal Finanças
- Cobrança (principal no MVP): Pix direto para o proprietário — backend gera o BR Code / Pix Copia e Cola com a chave Pix do proprietário, sem gateway e sem taxa; o dinheiro cai direto na conta dele. Confirmação manual pelo proprietário após o comprovante (hash SHA-256 guardado, evento `pagamento_confirmado` na timeline).
- Cobrança do aluguel (opcional): Asaas em sandbox, só quando `ASAAS_API_KEY` está no `.env` e o proprietário não tem chave Pix — Pix/boleto R$ 2,15; cartão à vista R$ 0,49 + 2,99%; sem mensalidade (05/12/2026, reconferir no checkout). Split 95/5 via `walletId` só com `ASAAS_WALLET_ID`.
- Monetização: mensalidade fixa do proprietário por Pix direto (Grátis 1 imóvel, Essencial R$ 49/mês até 10, Profissional R$ 99/mês até 20; 30 dias de teste), não % sobre o aluguel — ver seção Assinatura abaixo.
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

## Login, área do inquilino e assinatura gov.br

- Login do proprietário: `APP_PASSWORD` no `.env`; sem ela, o modo local fica aberto. Tela `login.html`.
- Área do inquilino por link: `inquilino.html?contrato=ID` — vê contrato e cobranças, paga o Pix pelo QR Code e envia o comprovante, sem login. Continua funcionando.
- Login do inquilino (migração 005): o proprietário, na tela de Contratos, define o e-mail + senha inicial de cada inquilino (`POST /api/inquilinos/<id>/acesso`, só inquilino de contrato dele). O inquilino entra em `login-inquilino.html` (`POST /api/inquilino/login`), vê só os contratos dele em `area-inquilino.html` (`GET /api/inquilino/me`), abre pagamentos/Pix/comprovante/recibo/manutenção pela área do contrato e pode trocar a senha (`POST /api/inquilino/me/senha`). Sessão do inquilino é separada da do proprietário (chaves próprias; entrar num papel sai do outro). Senha guardada como hash werkzeug.
- Assinatura gov.br: em `contratos.html`, envie o PDF assinado + código de validação; o contrato vira `assinado` e o evento fica na timeline.
- Vistoria com fotos: em `vistoria.html`, envie fotos do aparelho (salvas em `backend/uploads/`, ignorado pelo git) ou cole URLs.
- Webhook Asaas (opcional): `POST /api/webhooks/asaas` marca `pago` quando o Asaas avisa `PAYMENT_RECEIVED`/`PAYMENT_CONFIRMED`. No Pix direto não há confirmação automática — o proprietário confirma após o comprovante.

## Colocar no ar (deploy)

O app já está pronto para deploy com `Procfile`, `render.yaml` e `Dockerfile` (gunicorn). No Render/Railway, configure as variáveis `DATABASE_URL` (Neon), `APP_PASSWORD` e `APP_SECRET`. Atenção: `backend/uploads/` é disco local — em deploy, use um storage (ex.: S3/Cloudflare R2) para fotos e comprovantes não se perderem a cada deploy.

## Job diário: cobranças em atraso

`POST /api/jobs/atualizar-atrasos` muda cobranças `pendente` vencidas para `atrasado` e registra um evento na timeline por cobrança. Para agendar no Render (Cron Jobs, plano pago):
1. Crie um Cron Job apontando para `https://SEU-APP.onrender.com/api/jobs/atualizar-atrasos`, método POST, todo dia de manhã (ex.: `0 9 * * *`).
2. Defina `CRON_TOKEN` nas variáveis do Web Service com uma senha longa e aleatória, e no Cron Job envie o header `X-Cron-Token: <mesmo valor>`.
3. Sem `CRON_TOKEN` no ambiente, o endpoint aceita sem token (só use assim no modo local).

## Dossiê e recibo

- Dossiê probatório: `GET /api/contratos/<id>/dossie.pdf` (proprietário logado) — capa, contrato, gov.br, vistorias, tabela de pagamentos (vencimento, txid, baixa e hash SHA-256 do comprovante) e timeline completa.
- Recibo de quitação: liberado quando o pagamento é confirmado. Na área do inquilino aparece "Baixar recibo"; para o proprietário, `GET /api/pagamentos/<id>/recibo.pdf`.

## O que NÃO fazer no MVP

- Não usar o Supabase do CRM/Casal Finanças para o aluguel.
- Não expor a connection string do Neon no navegador.
- Não prometer negativação automática: Serasa/Juizado entram como dossiê (contrato + timeline + comprovantes), com revisão caso a caso.

## Lembretes de vencimento

Hoje os lembretes são manuais: na tela de Pagamentos, cada cobrança pendente tem botões de WhatsApp ("Lembrar 3 dias antes", "Lembrar no dia" e "Lembrar atraso") com a mensagem pronta (valor, vencimento e link da área do inquilino) — o proprietário só toca e envia. O envio automático por e-mail (Brevo ou Resend, grátis) é o próximo passo: precisa de uma conta no provedor e da chave no `.env`.

## Migrações

- `migrations/004-manutencao.sql` — tabela `manutencoes` (chamados abertos pelo inquilino). Rodar no SQL Editor do Neon.
- `migrations/005-login-inquilino.sql` — `senha_hash` em `inquilinos` + índice único de e-mail de login. Rodar no SQL Editor do Neon antes de criar login de inquilino.
- Multa e juros: quando a cobrança está vencida, o Pix Copia e Cola e o QR já saem com o valor atualizado (multa de 2% — ou `multa_atraso_pct` do contrato — + juros de 1% ao mês pro-rata). O valor da cobrança no banco não muda, só o valor cobrado no Pix.

## Senha, alertas e rate limit

- Trocar senha: proprietário logado em Painel > Minha senha (`POST /api/me/senha`); inquilino em `POST /api/inquilino/me/senha`.
- Esqueceu a senha (sem e-mail externo): o proprietário redefine a do inquilino na tela de Contratos (Criar/redefinir login, ou `POST /api/inquilinos/<id>/redefinir-senha` mantendo o e-mail); o admin (login `APP_PASSWORD`) redefine a de um proprietário em `POST /api/proprietarios/<id>/redefinir-senha`. Proprietário com conta própria não redefine a de outro (403).
- Recuperação por e-mail: preparada e **desligada sem provedor**. `POST /api/recuperar-senha` responde sempre genérico (não revela se o e-mail existe) e só envia quando houver conta Brevo/Resend com `BREVO_API_KEY` ou `RESEND_API_KEY` + `EMAIL_FROM` no ambiente — falta ainda a tabela de token para o link, então hoje nenhum e-mail sai.
- Alertas no Painel: vencidos, vencendo em até 3 dias (com link de WhatsApp pronto), contratos vencendo em 60 dias e reajuste anual próximo (`alertas` em `GET /api/dashboard`). Sem envio automático.
- Menu simples (14/12): Painel, Novo aluguel, Contratos e Pagamentos na frente; Cadastrar imóvel, Inquilinos, Novo contrato, Meus dados, Vistoria com fotos e Minha assinatura dentro de "Mais", em todas as telas do proprietário. Painel com atalhos grandes, os 3 números principais (entrou no mês, em atraso, próximo vencimento) e alertas com botão direto "Cobrar no WhatsApp"/"Ver contrato". Nenhuma funcionalidade removida; sem migração.
- Contratos: botões Área do inquilino, Copiar link do inquilino e Baixar dossiê em cada contrato.
- Rate limit em memória por IP: login proprietário/inquilino 20 tentativas/15 min, cadastro e recuperar-senha 10/15 min (429 ao estourar). Conta por processo — com várias instâncias, cada uma conta separado.
- Sem migração nova neste lote.

## Página inicial de vendas (landing)

- Raiz `/` sem login: `index.html` — promessa, benefícios (contrato gov.br, Pix direto sem taxa, vistoria com fotos, login do inquilino, alertas, dossiê), como funciona em 3 passos, planos (Grátis 1 imóvel, R$ 49/mês até 10, R$ 99/mês até 20, 30 dias de teste grátis e mensalidade por Pix direto após confirmação) e botões Criar conta grátis / Entrar (proprietário e inquilino).
- Raiz `/` com sessão de proprietário: painel (`dashboard.html`); com sessão de inquilino: área dele (`area-inquilino.html`). Login/cadastro/área por link não mudam.
- `termos.html` e `privacidade.html`: textos simples e honestos de MVP, linkados no rodapé da landing. Sem promessa jurídica; revisar antes de vender para desconhecidos.
- Sem migração SQL neste lote.

## Assinatura / mensalidade do proprietário (Pix direto, sem gateway)

Desenho aprovado em 14/12/2026, começando em modo de teste:

- Planos: **Grátis** R$ 0 (1 imóvel), **Essencial** R$ 49/mês (até 10 imóveis), **Profissional** R$ 99/mês (até 20 imóveis).
- Quem chega ganha **30 dias de teste no Essencial**. Vencido o teste sem assinar, volta ao Grátis sozinho — nada é apagado, só não cadastra imóvel acima do limite.
- Cobrança por **Pix direto para o Ewerton, sem Asaas e sem gateway**: em Minha assinatura (`assinatura.html`), o proprietário escolhe o plano, paga pelo QR Code ou Pix Copia e Cola (BR Code gerado no backend) e envia o comprovante (PDF/imagem, hash SHA-256 guardado).
- O admin (login `APP_PASSWORD`) vê as pendências na mesma tela e clica **Confirmar recebimento** (`POST /api/admin/assinaturas/<id>/confirmar`): o plano ativa por **30 dias** (renovação antecipada soma ao vencimento futuro). **Recusar** limpa a pendência para gerar um Pix novo.
- **Bloqueio leve** na inadimplência: o proprietário entra e vê tudo, o Pix do inquilino continua funcionando, mas cadastrar imóvel ou contrato novo fica pausado até regularizar. Limite do plano também barra imóvel novo com mensagem de upgrade.
- Migração: `migrations/006-assinatura.sql` (idempotente) — rodar 1 vez no SQL Editor do Neon. Contas existentes ganham 30 dias de teste a partir da migração; cadastros novos já nascem em teste pelos defaults. **Sem a migração, nada bloqueia** (o app não trava).

### Ativar a cobrança (passo único do Ewerton)

Configure **só no ambiente do servidor** (variáveis do Render, ou `.env` local) — nunca no código nem no chat:

- `ASSINATURA_CHAVE_PIX` — chave Pix que recebe a mensalidade
- `ASSINATURA_NOME` — nome do recebedor (como aparece no Pix)
- `ASSINATURA_CIDADE` — cidade do recebedor

Sem as três variáveis, Minha assinatura mostra **“a cobrança ainda não foi ativada”**, nenhum Pix é gerado e o teste grátis continua valendo.

### O que falta para produção (depois do teste)

1. Rodar a migração 006 no Neon e configurar as três variáveis acima no Render.
2. Testar com um proprietário conhecido: assinar, pagar o Pix, enviar comprovante, confirmar no admin e conferir o limite/bloqueio leve.
3. Definir a rotina de conferência: olhar as pendências em Minha assinatura (admin) e confirmar só com o dinheiro na conta, conferindo valor e txid.
4. Só depois pensar em gateway/recorrência automática (ex.: Asaas em produção, com conta, chave e webhook próprios) — hoje a confirmação é manual, de propósito.

## Análise do inquilino (sem consulta paga)

- Em Contratos, botão **Análise do inquilino** (`analise-inquilino.html?contrato=ID`, também no menu "Mais"): registra autorização do inquilino, renda/profissão/garantia/caução/referências e documentos recebidos, o resultado de uma consulta externa feita pelo próprio proprietário (não consultado / sem restrição / com restrição, com data e observação) e a **decisão do proprietário** — aceitar, aceitar com caução maior ou recusar. **Restrição informada não bloqueia nada: quem decide é o proprietário.**
- Resumo simples em linguagem clara (renda x aluguel, garantia, restrição informada, documentos), **sem score e sem dado de crédito inventado**. O app não consulta Serasa/SPC sozinho; consulta real é etapa futura, paga e com autorização expressa do inquilino.
- Decisão registrada com data na linha do tempo do contrato e no dossiê PDF. Análise é interna: o inquilino não vê análise nem decisão; checagem de dono nas rotas `GET/POST /api/contratos/<id>/analise-inquilino`.
- Migração: `migrations/007-analise-inquilino.sql` (idempotente, tabela `analises_inquilino`) — rodar 1 vez no SQL Editor do Neon. Sem ela, a tela avisa e não salva.
