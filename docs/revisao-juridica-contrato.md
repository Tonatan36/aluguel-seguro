# Preparação para revisão jurídica do contrato — Aluguel Seguro

> **Isto não é parecer jurídico.** É um roteiro de preparação: o que o
> app gera hoje, onde estão as dúvidas e o que perguntar a um(a)
> advogado(a) antes de vender para desconhecidos ou usar o modelo em
> locações fora do padrão residencial comum. Nenhuma conclusão aqui
> substitui a revisão profissional — inclusive as referências a leis
> citadas no modelo atual precisam ser conferidas por quem revisa.

## 1. O que existe hoje (para mostrar ao advogado)

- **Modelo de contrato em PDF** gerado por `backend/pdf_contrato.py`,
  com 10 cláusulas: 1) identificação das partes (e fiador, se houver),
  2) objeto e finalidade, 3) prazo, 4) valor/pagamento Pix/reajuste,
  5) despesas, 6) garantia, 7) multas e rescisão, 8) manutenção e
  vistoria, 9) comprovantes e registro, 10) assinatura eletrônica
  gov.br, comunicações e foro. Em rascunho, o PDF sai com aviso de
  "MINUTA PARA CONFERÊNCIA".
- **Assinatura**: o proprietário baixa o PDF, as partes assinam pelo
  gov.br fora do app, e o PDF assinado + código de validação voltam
  para o app (contrato vira `assinado`). Existe ainda um **aceite no
  app** complementar (nome digitado, CPF mascarado, data/hora, IP,
  navegador e hash dos dados essenciais) que **não** substitui o
  gov.br — isso está escrito na tela e no dossiê.
- **Pagamento**: Pix direto para a chave do proprietário, com txid por
  cobrança, comprovante enviado pelo inquilino (hash SHA-256 guardado)
  e confirmação manual do proprietário. Recibo só depois da
  confirmação. Multa de atraso (padrão 2%) + juros de 1% ao mês
  pro-rata entram no valor do Pix quando vencido.
- **Vistoria** de entrada/saída com fotos e observações; **dossiê em
  PDF** com contrato, pagamentos, hashes, vistorias, análise, aceites
  e linha do tempo.
- **Análise do inquilino** interna: registra autorização, renda,
  garantia, documentos e o resultado de consulta externa feita pelo
  próprio proprietário, com a decisão dele (aceitar, caução maior ou
  recusar). O app não consulta Serasa/SPC e não gera score.
- **Textos públicos**: `termos.html` (serviço não é imobiliária, não
  recebe o aluguel, não garante pagamento, não é assessoria jurídica;
  planos 39,90/3, 69/10, 119/20, 30 dias de teste, sem grátis
  permanente, bloqueio leve) e `privacidade.html` (como está — não foi
  alterada nesta preparação).
- **Assinatura do SaaS**: mensalidade por Pix direto com confirmação
  manual, ativa 30 dias, sem renovação automática e sem gateway.

## 2. Checklist de documentos para levar à revisão

- [ ] PDF de contrato gerado com dados de exemplo completos (com e sem
      fiador, com cada tipo de garantia usado).
- [ ] Print/texto das 10 cláusulas como saem hoje (`pdf_contrato.py`).
- [ ] Exemplo de dossiê PDF e de recibo gerados.
- [ ] Telas/fluxo: aceite no app, análise do inquilino, vistoria,
      comprovante e confirmação de pagamento.
- [ ] `termos.html` e `privacidade.html` atuais.
- [ ] Descrição dos planos, teste de 30 dias, bloqueio leve e cobrança
      manual por Pix (o que acontece no vencimento sem renovação).
- [ ] Lista de dados pessoais guardados (proprietário, inquilino,
      fiador: CPF/RG, endereço, e-mail, telefone, renda, documentos da
      análise, fotos, IP do aceite) e por quanto tempo ficam.
- [ ] Casos reais pretendidos: só residencial? Prazo típico (12, 30
      meses)? Garantia mais usada (caução, fiador)? Imóvel mobiliado?
      Condomínio? Locador pessoa física ou jurídica?

## 3. Cláusulas e pontos a revisar (perguntas, não conclusões)

### Cláusula 1 — Partes
- [ ] Quais dados são indispensáveis de locador, locatário e fiador?
      Falta algo (ex.: cônjuge do fiador, regime de bens, endereço para
      notificações)?
- [ ] Locador pessoa jurídica / imóvel de terceiro (procuração,
      usufruto, inventário): o modelo serve ou precisa de variante?
- [ ] Como tratar locatário que é empresa ou uso misto?

### Cláusula 2 — Objeto e finalidade
- [ ] A descrição do imóvel (matrícula, IPTU, cômodos, vagas) basta
      para identificar o bem? E itens mobiliados/inventário: anexo
      próprio?
- [ ] Finalidade "exclusivamente" residencial: consequências de uso
      comercial/home office e sublocação/empréstimo — o modelo é
      omisso sobre sublocação, cessão e hóspedes. Precisa cláusula?

### Cláusula 3 — Prazo
- [ ] Prazo menor que 30 meses x 30 meses ou mais: muda a regra de
      retomada/denúncia ao fim do prazo. O texto atual só remete à lei
      e a "aviso prévio combinado" — está suficiente e correto?
- [ ] Renovação automática/prorrogação por prazo indeterminado,
      aviso de desocupação e multa nesse cenário: explicitar?
- [ ] Entrega das chaves, início da cobrança e vistoria: amarrar datas
      (contrato começa antes da entrega?).

### Cláusula 4 — Valor, Pix e reajuste
- [ ] Vencimento, forma de pagamento e o que vale como quitação:
      comprovante enviado ≠ pago; confirmação do proprietário libera
      recibo. O contrato deve dizer isso expressamente?
- [ ] Reajuste anual por IPCA/IGP-M: índice substituto se extinto,
      reajuste negativo, data-base e comunicação prévia ao inquilino.
      O app mostra prévia e o proprietário confirma — registrar no
      contrato como o novo valor é comunicado?
- [ ] Valor por extenso e campos vazios saindo como "não informado":
      travar a geração quando faltar dado essencial?

### Cláusula 5 — Despesas
- [ ] IPTU, condomínio ordinário/extraordinário, água/luz/gás, seguro
      do imóvel e taxas: a divisão padrão do modelo está correta e
      completa? Fundo de reserva e obras: quem paga?
- [ ] Contas em nome de quem, transferência de titularidade e débitos
      anteriores/posteriores à locação.

### Cláusula 6 — Garantia
- [ ] O modelo diz "apenas uma modalidade, escolhida pelo locatário" e
      caução "limitada a até 3 meses — geralmente só 1 mês": conferir
      redação, limite e a conta poupança vinculada da caução (quem
      abre, rendimento, devolução e prazo).
- [ ] Fiador: dados, renúncia a benefício de ordem, vigência até a
      entrega das chaves, cônjuge/anuência — o modelo atual só lista
      nome/RG/CPF do fiador na Cláusula 1.
- [ ] Troca/reforço de garantia se o fiador sair ou a caução for usada
      para cobrir débito. (Seguro fiança está fora do produto por
      decisão de produto — não incluir.)

### Cláusula 7 — Multas e rescisão
- [ ] **Inconsistência conhecida para corrigir com o advogado**: o
      texto diz multa de atraso de "X% **ao mês**, mais juros", mas o
      app cobra a multa **uma vez** (padrão 2%) + juros de 1% ao mês
      pro-rata. Qual é a regra pretendida e qual o teto aceitável?
- [ ] Multa por rescisão antecipada proporcional ao prazo restante:
      fórmula, teto e exceções (transferência de emprego etc.).
- [ ] Rescisão por inadimplência, prazo de purgação, despejo e
      abandono do imóvel: o modelo é omisso. O que pode constar sem
      prometer o que só o Judiciário faz?
- [ ] Devolução do imóvel, pintura/reparos e desconto em caução.

### Cláusula 8 — Manutenção e vistoria
- [ ] Reparos do dia a dia x estruturais: exemplos e prazos de
      conserto; urgências (vazamento) e acesso do locador ao imóvel.
- [ ] Laudo de vistoria como anexo: precisa ser assinado pelas duas
      partes para valer? Hoje a vistoria é registrada no app com
      fotos — como formalizar (assinatura no laudo, aceite no app)?
- [ ] Benfeitorias: autorização, indenização e retenção.

### Cláusula 9 — Comprovantes e registro
- [ ] Linha do tempo, hash de comprovante e dossiê: como descrever o
      valor probatório sem exagerar ("formam o dossiê" basta?).
- [ ] Comunicações pelo app/e-mail/WhatsApp valem como notificação?
      Para quais atos (cobrança, reajuste, rescisão) e com que prova
      de recebimento?

### Cláusula 10 — Assinatura, comunicações e foro
- [ ] Assinatura gov.br: nível exigido (prata/ouro), dispensa de
      testemunhas e a citação legal atual do modelo estão corretas?
- [ ] Aceite no app como registro complementar: redação para não
      confundir com assinatura do contrato.
- [ ] Foro da comarca do imóvel: adequado para o público-alvo?
      Mediação/conciliação prévia vale incluir?

### Fora do contrato, mas do produto
- [ ] Termos de uso do SaaS: natureza do serviço, limitação de
      responsabilidade, disponibilidade/MVP, suporte e o que acontece
      com os dados se o serviço encerrar (exportação/backup).
- [ ] Cobrança da assinatura: teste de 30 dias, ativação manual,
      bloqueio leve, cancelamento por não renovação, reembolso/
      arrependimento em venda online e nota/recibo da mensalidade.
- [ ] LGPD: base legal para dados do inquilino/fiador, análise com
      autorização, retenção e exclusão, compartilhamento (e-mail
      Brevo/Resend, hospedagem), direitos do titular e texto de
      privacidade correspondente.
- [ ] Publicidade: promessas da página de vendas ("segurança",
      "tudo registrado", dossiê) sem induzir garantia de recebimento
      ou de êxito em cobrança/despejo.
- [ ] Análise do inquilino: limites do que pode ser pedido/registrado
      e risco de discriminação na decisão; consulta externa feita pelo
      proprietário com autorização — como documentar.

## 4. Riscos já conhecidos (para o advogado confirmar ou descartar)

1. Modelo gerado a partir de guia prático, ainda sem revisão
   profissional — tratar como minuta até a revisão.
2. Multa de atraso: texto do contrato e cálculo do app divergem
   (ver Cláusula 7 acima).
3. Garantia: fiador sem cláusulas próprias; caução sem regra de conta
   e devolução detalhadas.
4. Omissões prováveis: sublocação, benfeitorias, abandono, despejo,
   devolução/pintura, seguro do imóvel, inventário de mobiliado.
5. Vistoria registrada no app pode não equivaler a laudo assinado.
6. Aceite no app é registro interno complementar — não apresentar
   como assinatura do contrato.
7. Dados pessoais de terceiros (inquilino/fiador) entram por cadastro
   do proprietário: consentimento, finalidade e retenção a definir.
8. Arquivos (contrato assinado, comprovantes, fotos) hoje ficam no
   disco do servidor com download autenticado; se um dia forem para
   storage externo privado (R2), revisar suboperador na privacidade.

## 5. Depois da revisão (ordem sugerida)

1. Advogado marca o que muda no modelo → ajustar `pdf_contrato.py` e,
   se preciso, campos do cadastro (sem inventar cláusula por conta).
2. Conferir termos/privacidade com as conclusões da revisão.
3. Só então vender para desconhecidos; até lá, uso com conhecidos e
   aviso de minuta quando aplicável.
4. Guardar a versão revisada do modelo com data, para saber qual
   versão cada contrato assinado usou.
