"""Senha (troca/redefinição/recuperação) e rate limit — sem banco."""
import server


def setup_function():
    server._rate_limit_limpar()


def test_rate_limit_janela():
    assert server._rate_limit_ok("login:1.2.3.4", 3, janela_seg=900, agora=1000) is True
    assert server._rate_limit_ok("login:1.2.3.4", 3, janela_seg=900, agora=1001) is True
    assert server._rate_limit_ok("login:1.2.3.4", 3, janela_seg=900, agora=1002) is True
    assert server._rate_limit_ok("login:1.2.3.4", 3, janela_seg=900, agora=1003) is False
    # Outra chave não é afetada; janela expirada libera.
    assert server._rate_limit_ok("login:5.6.7.8", 3, janela_seg=900, agora=1003) is True
    assert server._rate_limit_ok("login:1.2.3.4", 3, janela_seg=900, agora=2000) is True


def test_login_estoura_rate_limit_429():
    client = server.app.test_client()
    for _ in range(20):
        client.post("/api/inquilino/login", json={})
    resp = client.post("/api/inquilino/login", json={})
    assert resp.status_code == 429


def test_trocar_senha_proprietario_sem_conta_401():
    client = server.app.test_client()
    resp = client.post("/api/me/senha", json={"senha_atual": "x", "senha_nova": "123456"})
    assert resp.status_code == 401


def test_admin_redefinir_com_conta_propria_403():
    client = server.app.test_client()
    with client.session_transaction() as sess:
        sess["logado"] = True
        sess["proprietario_id"] = "prop-1"
    resp = client.post("/api/proprietarios/prop-2/redefinir-senha", json={"senha": "123456"})
    assert resp.status_code == 403


def test_recuperar_senha_generico_sem_email(monkeypatch):
    monkeypatch.delenv("BREVO_API_KEY", raising=False)
    monkeypatch.delenv("RESEND_API_KEY", raising=False)
    monkeypatch.delenv("EMAIL_FROM", raising=False)
    client = server.app.test_client()
    resp = client.post("/api/recuperar-senha", json={"email": "ninguem@exemplo.com"})
    assert resp.status_code == 200
    dados = resp.get_json()
    assert dados["ok"] is True
    assert dados["email_configurado"] is False
    assert server._email_recuperacao_configurado() is False


def test_email_configurado_com_chave(monkeypatch):
    monkeypatch.setenv("RESEND_API_KEY", "teste")
    monkeypatch.setenv("EMAIL_FROM", "app@exemplo.com")
    assert server._email_recuperacao_configurado() is True
