# Aluguel Seguro

SaaS de gestão de aluguel para o pequeno proprietário que aluga por conta
própria — sem imobiliária e sem planilha solta. Contrato, vistoria,
cobrança e avisos ficam registrados num só lugar, e o aluguel cai direto
na conta do proprietário via Pix, sem taxa de gateway.

**Demo em produção:** https://aluguel-seguro-urvj.onrender.com

> As telas do produto podem ser vistas na demo acima. Este repositório
> não traz capturas de tela versionadas.

## O problema

Quem tem poucos imóveis para alugar costuma controlar tudo em conversa de
mensagem, caderno e planilha: contrato assinado guardado em foto, vistoria
sem registro, cobrança feita na mão todo mês, comprovante perdido na
galeria do celular e nenhuma prova organizada se der disputa. As
alternativas costumam ser caras ou pensadas para imobiliárias: sistemas
com mensalidade alta, taxa sobre cada aluguel recebido e cadastro
complexo demais para quem tem 1, 3 ou 10 imóveis.

O Aluguel Seguro resolve isso com um fluxo direto:

- o proprietário cadastra imóvel, inquilino e contrato;
- o contrato é gerado em PDF e assinado no **gov.br**;
- a vistoria é registrada com fotos;
- a cobrança mensal é gerada com **Pix direto** (QR Code e copia e cola
  com a chave do próprio proprietário — sem intermediário e sem taxa
  sobre o aluguel);
- o inquilino acessa a área dele por login ou link, paga e envia o
  comprovante;
- lembretes de vencimento e atraso são gerados automaticamente;
- tudo fica registrado numa linha do tempo por contrato.

## Funcionalidades

### Para o proprietário

- Cadastro de proprietários, imóveis, inquilinos e contratos, com conta
  própria (e-mail e senha guardada como hash).
- Painel com indicadores: imóveis ocupados/vagos, cobranças do mês,
  vencidos e recebidos.
- Geração das cobranças mensais do contrato e controle de pagamentos
  (pendente, pago, atrasado), com multa/atualização de atraso.
- **Pix direto sem taxa:** QR Code e Pix copia e cola gerados com a
  chave Pix do proprietário; o valor cai direto na conta dele. A
  confirmação é manual, após o comprovante enviado pelo inquilino
  (hash do comprovante guardado para conferência).
- Recibo em PDF para pagamento confirmado e dossiê do contrato em PDF
  (contrato, vistoria, pagamentos e histórico reunidos).
- Contrato em PDF gerado pelo app, pronto para assinatura no **gov.br**;
  o PDF assinado é enviado de volta e guardado junto ao contrato. Há
  também aceite registrado no app, complementar à assinatura gov.br.
- **Vistoria com fotos** de entrada e saída, vinculadas ao contrato.
- Análise do inquilino registrada pelo proprietário (renda, garantia,
  referências, documentos recebidos e resultado de consulta externa
  feita por ele). O app **não** consulta birô de crédito nem inventa
  score: ele organiza a informação e a decisão de aceitar é sempre do
  proprietário.
- Histórico do inquilino (pagamentos, atrasos e manutenções) e linha do
  tempo de eventos por contrato.
- Reajuste anual com prévia por índice oficial (IPCA/IGP-M), aplicado
  somente após confirmação do proprietário.
- Chamados de manutenção abertos pelo inquilino e acompanhados no
  painel.
- Relatório anual de recebimentos.
- Assinatura do plano paga por Pix direto, com envio de comprovante e
  confirmação manual — sem gateway de pagamento.

### Para o inquilino

- Área do inquilino com acesso por login (e-mail e senha definidos pelo
  proprietário) ou por **link com token** (ver Segurança).
- Visualização das cobranças, QR Code/copia e cola Pix para pagar
  direto ao proprietário e envio do comprovante.
- Recibo dos pagamentos confirmados.
- Abertura de chamados de manutenção e acesso aos documentos do
  contrato que o proprietário disponibiliza.

### Automação e avisos

- Job diário que marca cobranças vencidas como atrasadas e gera
  lembretes 3 dias antes do vencimento, no vencimento e em atraso.
- Lembrete por e-mail quando um provedor (Brevo ou Resend) está
  configurado; sem provedor, o lembrete fica na fila do painel com link
  de WhatsApp pronto para o proprietário enviar. Nenhum envio é
  simulado: sem provedor configurado, nada é marcado como enviado.
- E-mails do sistema (boas-vindas, vencimento/atraso, comprovante
  recebido, assinatura) somente com provedor configurado.

## Planos

30 dias de teste grátis em qualquer plano. Não há plano grátis
permanente. A mensalidade é fixa por plano — **não** é percentual sobre
o aluguel, e o Pix do aluguel não tem taxa.

| Plano        | Preço        | Imóveis incluídos |
|--------------|--------------|-------------------|
| Essencial    | R$ 39,90/mês | até 3             |
| Profissional | R$ 69/mês    | até 10            |
| Premium      | R$ 119/mês   | até 20            |

## Stack

- **Backend:** Python 3.12 + Flask, servido com Gunicorn.
- **Frontend:** HTML, CSS e JavaScript (sem framework), servido pelo
  próprio backend.
- **Banco de dados:** PostgreSQL (Neon).
- **PDFs:** ReportLab (contrato, recibo e dossiê).
- **Deploy:** Render (ver `render.yaml`).
- **Testes:** pytest.

## Como rodar localmente

Pré-requisitos: Python 3.12 e um banco PostgreSQL (o projeto usa o
[Neon](https://neon.tech), que tem plano gratuito).

### 1. Clonar e criar o ambiente virtual

```bash
git clone <url-do-repositorio>
cd aluguel-seguro
python3.12 -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r backend/requirements.txt
pip install -r backend/requirements-dev.txt   # só para rodar os testes
```

### 2. Configurar as variáveis de ambiente

```bash
cp .env.example .env
```

Edite o `.env` e preencha os valores do seu ambiente (no mínimo
`DATABASE_URL`). O `.env.example` traz apenas os nomes e comentários —
nenhum valor real. O arquivo `.env` é ignorado pelo git e **nunca** deve
ser commitado nem exposto no frontend. A lista completa de variáveis
está na seção [Variáveis de ambiente](#variáveis-de-ambiente).

### 3. Preparar o banco no Neon

1. Crie um projeto no Neon e copie a connection string para
   `DATABASE_URL` no `.env` (ela fica só no servidor).
2. No SQL Editor do Neon, rode o `schema.sql` (banco novo).
3. Rode as migrações de `migrations/` **em ordem numérica**
   (`001` … `010`). As migrações são idempotentes
   (`if not exists`), então rodar de novo não duplica nada. Num banco
   que já existe, rode apenas as migrações ainda não aplicadas.

### 4. Subir o servidor

```bash
python backend/server.py
```

O app sobe em http://127.0.0.1:5000. Sem `DATABASE_URL`, o servidor
sobe, mas os endpoints que usam o banco retornam erro explicando o que
falta. Sem `APP_PASSWORD`, o modo local fica aberto (sem login) — isso é
apenas para desenvolvimento local; em produção a senha é obrigatória
(ver Segurança).

Para rodar do mesmo jeito que em produção:

```bash
gunicorn --chdir backend server:app --bind 127.0.0.1:5000
```

Confira se está tudo de pé com `GET /api/health`.

## Deploy no Render

O repositório traz um `render.yaml` (Blueprint) com um serviço web
Python:

- **Build:** `pip install -r backend/requirements.txt`
- **Start:** `gunicorn --chdir backend server:app --bind 0.0.0.0:$PORT`

Passo a passo:

1. No Render, crie o serviço a partir deste repositório (Blueprint ou
   Web Service manual com os comandos acima). A porta é injetada pelo
   Render na variável `PORT`.
2. Configure as variáveis de ambiente no painel do Render (nunca no
   código). Obrigatórias em produção: `DATABASE_URL`, `APP_PASSWORD`,
   `APP_SECRET` e `CRON_TOKEN`. Configure também `APP_BASE_URL` com a
   URL pública do serviço, para os links dos e-mails e lembretes
   funcionarem. As demais variáveis (assinatura, e-mail, integrações
   opcionais) estão listadas na seção seguinte.
3. Aplique `schema.sql` e as migrações no banco de produção (Neon)
   antes do primeiro acesso, na ordem descrita acima.
4. Agende o job diário (ver [Jobs agendados](#jobs-agendados)).

Observação sobre arquivos: sem armazenamento externo configurado, os
uploads ficam no disco local do serviço, que no Render é efêmero (um
redeploy pode apagá-los). Para produção com arquivos permanentes,
configure o armazenamento privado opcional descrito em Segurança.

## Variáveis de ambiente

Somente os nomes — os valores ficam no `.env` local ou no painel do
provedor de deploy, nunca no repositório.

### Obrigatórias em produção

| Variável       | Para quê |
|----------------|----------|
| `DATABASE_URL` | Connection string do PostgreSQL (Neon). Só no servidor. |
| `APP_PASSWORD` | Senha administrativa. Sem ela em deploy, o servidor não sobe. |
| `APP_SECRET`   | Segredo de assinatura da sessão. Valor longo e aleatório. |
| `CRON_TOKEN`   | Token que protege os endpoints de job (ver abaixo). |

### Recomendadas

| Variável          | Para quê |
|-------------------|----------|
| `APP_BASE_URL`    | URL pública do app, usada nos links de e-mails e lembretes. |
| `ALLOWED_ORIGINS` | Origens permitidas no CORS (separadas por vírgula). |

### Assinatura (mensalidade do proprietário via Pix direto)

| Variável               | Para quê |
|------------------------|----------|
| `ASSINATURA_CHAVE_PIX` | Chave Pix que recebe a mensalidade dos planos. |
| `ASSINATURA_NOME`      | Nome do recebedor exibido no Pix. |
| `ASSINATURA_CIDADE`    | Cidade do recebedor exibida no Pix. |

Sem essas variáveis, a tela de assinatura informa que a cobrança ainda
não foi ativada e nenhum Pix é gerado.

### E-mail (opcional)

| Variável         | Para quê |
|------------------|----------|
| `BREVO_API_KEY`  | Chave do provedor Brevo (alternativa ao Resend). |
| `RESEND_API_KEY` | Chave do provedor Resend (alternativa ao Brevo). |
| `EMAIL_FROM`     | Remetente dos e-mails do sistema. |

E-mail só é enviado de verdade com uma das chaves + `EMAIL_FROM`
preenchidos.

### Integrações opcionais

| Variável              | Para quê |
|-----------------------|----------|
| `ASAAS_API_KEY`       | Cobrança opcional via Asaas (o fluxo principal é Pix direto). |
| `ASAAS_WALLET_ID`     | Wallet do proprietário no Asaas, só se usar split. |
| `ASAAS_ENV`           | Ambiente do Asaas (sandbox/produção). |
| `ASAAS_WEBHOOK_TOKEN` | Token de validação do webhook do Asaas. |
| `R2_ACCOUNT_ID`       | Conta do Cloudflare R2 (armazenamento privado de arquivos). |
| `R2_BUCKET`           | Bucket privado do R2. |
| `R2_ACCESS_KEY_ID`    | Chave de acesso do R2. |
| `R2_SECRET_ACCESS_KEY`| Segredo de acesso do R2. |
| `R2_PUBLIC_URL`       | Legado: só para reconhecer URLs antigas, se existirem. |

### Apenas local / injetadas pela plataforma

| Variável      | Para quê |
|---------------|----------|
| `PORT`        | Porta do servidor, injetada pelo Render. Não definir à mão. |
| `FLASK_DEBUG` | `1` liga o debug do Flask. Somente em desenvolvimento local. |

## Jobs agendados

O job diário marca cobranças vencidas como atrasadas e gera os
lembretes de vencimento/atraso. Ele é disparado por um agendador
externo (cron do provedor, GitHub Actions ou serviço equivalente)
chamando, uma vez por dia:

```http
POST /api/jobs/lembretes
X-Cron-Token: <valor de CRON_TOKEN>
```

(`POST /api/jobs/atualizar-atrasos` é um alias do mesmo job.)

**`CRON_TOKEN` é obrigatório em produção.** Sem ele configurado, o
job responde `503` e não roda — nunca fica aberto. Defina um valor
longo e aleatório no ambiente do servidor e envie o mesmo valor no
header `X-Cron-Token`; requisições sem o token ou com token errado
recebem `401`. Nunca coloque o token no código, no frontend ou em
arquivo versionado — no agendador, guarde-o como segredo.

## Segurança

- **Segredos só no servidor:** connection string, chaves de API e
  tokens vivem em variáveis de ambiente. Nada disso vai para o
  frontend ou para o repositório; o `.env` real é ignorado pelo git.
- **Senhas como hash:** senhas de proprietário e inquilino são
  guardadas com hash (Werkzeug), nunca em texto puro. Rotas sensíveis
  têm limite de tentativas (rate limit).
- **Isolamento por proprietário:** cada proprietário só acessa os
  próprios imóveis, contratos, pagamentos e arquivos; o inquilino só
  acessa o próprio contrato.
- **Arquivos privados, sem URL pública:** comprovantes, fotos de
  vistoria e o PDF assinado no gov.br são gravados com nome aleatório
  e validados por extensão **e** conteúdo real (magic bytes). O banco
  guarda só a referência interna; o download passa por rota autenticada
  que confere se quem pede é o proprietário dono, o inquilino do
  contrato ou admin — ou por **link assinado temporário**, com
  expiração. Com o armazenamento externo opcional (Cloudflare R2,
  bucket privado) configurado, o download autorizado redireciona para
  uma **URL assinada** de curta duração; o bucket nunca fica público.
- **Link do inquilino com token revogável e expirável:** além do login
  com senha, o proprietário pode gerar um link de acesso para o
  inquilino protegido por token (migração `009`). O banco guarda apenas
  o hash SHA-256 do token, nunca o token em claro. O token tem prazo de
  validade, pode ser revogado/regenerado pelo proprietário a qualquer
  momento (o link antigo para de funcionar) e dá acesso apenas à área
  daquele contrato — nunca ao painel do proprietário.
- **Produção fechada por padrão:** em deploy, sem `APP_PASSWORD` o
  servidor não sobe; os jobs exigem `CRON_TOKEN` (ver acima); a raiz do
  repositório não é servida como arquivo estático.

## Testes

A suíte usa pytest e roda sem banco (sem Neon): os testes cobrem regras
de Pix, assinatura/planos, cadastro, login do inquilino, lembretes,
índices de reajuste, aceite, histórico, permissões e validação de
arquivos.

```bash
pip install -r backend/requirements.txt
pip install -r backend/requirements-dev.txt
pytest backend/tests
```

No GitHub, o workflow `.github/workflows/testes.yml` roda a mesma
suíte automaticamente em cada push e pull request (Python 3.12).

## Estrutura do projeto

```
.
├── backend/
│   ├── server.py            # entrada do Flask (app servido pelo Gunicorn)
│   ├── blueprints/          # rotas da API organizadas por domínio
│   ├── assinatura.py        # planos, teste de 30 dias e mensalidade
│   ├── pix.py               # Pix copia e cola / BR Code e QR Code
│   ├── pdf_contrato.py      # geração do contrato em PDF
│   ├── recibo.py            # recibo em PDF
│   ├── dossie.py            # dossiê do contrato em PDF
│   ├── lembretes.py         # lembretes de vencimento/atraso
│   ├── indices.py           # reajuste IPCA/IGP-M
│   ├── analise.py           # análise do inquilino (sem score inventado)
│   ├── aceite.py            # aceite do contrato no app
│   ├── historico.py         # histórico do inquilino
│   ├── arquivos.py          # validação de uploads (extensão + magic bytes)
│   ├── storage.py           # arquivos privados / URL assinada (R2 opcional)
│   ├── emails.py            # templates de e-mail do sistema
│   ├── asaas.py             # integração opcional com Asaas
│   ├── requirements.txt     # dependências de produção
│   ├── requirements-dev.txt # dependências de teste (pytest)
│   └── tests/               # suíte pytest (sem banco)
├── frontend/                # páginas HTML, CSS e JavaScript do app
├── migrations/              # migrações SQL numeradas (001–010), idempotentes
├── schema.sql               # schema inicial do banco (PostgreSQL/Neon)
├── .env.example             # modelo de variáveis de ambiente (sem valores)
├── render.yaml              # Blueprint de deploy no Render
├── Dockerfile               # imagem alternativa (Python 3.12 + Gunicorn)
├── Procfile                 # comando web (Gunicorn)
└── .github/workflows/
    └── testes.yml           # CI: pytest em push e pull request
```

## Licença

Todos os direitos reservados. Ver o arquivo [LICENSE](LICENSE).
