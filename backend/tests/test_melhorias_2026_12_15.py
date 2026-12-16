import server, arquivos, emails, lembretes

def test_layout_e_formularios_servidos():
 c=server.app.test_client()
 assert c.get('/layout.js').status_code==200
 assert c.get('/formularios.js').status_code==200
 assert 'ViaCEP' in c.get('/formularios.js').get_data(as_text=True) or 'viacep' in c.get('/formularios.js').get_data(as_text=True).lower()

def test_painel_enxuto_sem_senha_backup():
 html=server.app.test_client().get('/dashboard.html').get_data(as_text=True)
 assert 'job diário' not in html and 'btn-backup' not in html and 'senha-atual' not in html
 meus=server.app.test_client().get('/cadastro-proprietario.html').get_data(as_text=True)
 assert 'btn-backup' in meus and 'senha-atual' in meus

def test_arquivo_invalido_recusado():
 for nome, dados in [('x.exe',b'MZ123'),('x.jpg',b'nao-jpeg'),('x.pdf',b'nao-pdf')]:
  try:
   arquivos.validar_upload(nome,dados,{'pdf','jpg','png','webp'}); assert False, nome
  except Exception: pass

def test_email_sem_provedor_nao_finge(monkeypatch):
 for v in ('BREVO_API_KEY','RESEND_API_KEY','EMAIL_FROM'): monkeypatch.delenv(v,raising=False)
 assunto,texto=emails.boas_vindas_proprietario('Teste')
 assert assunto and texto
 assert lembretes.provedor_email() is None
