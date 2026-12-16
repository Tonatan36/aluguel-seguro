"""Aluguel Seguro — backend local do MVP.

Roda só no notebook do Ewerton. A connection string do Neon fica
apenas no arquivo .env local (ignorado pelo git) — nunca no frontend
e nunca no chat. Sem DATABASE_URL, o servidor sobe mas os endpoints
de banco devolvem erro explicando o que falta.
"""
import calendar
import hashlib
import hmac
import io
import logging
import math
import os
import re
import threading
import time
from datetime import date, timedelta
from pathlib import Path
from urllib.parse import urlparse

import psycopg2
import psycopg2.extras
import psycopg2.pool
from dotenv import load_dotenv
from flask import Flask, jsonify, request, send_file, send_from_directory
from flask_cors import CORS
from werkzeug.security import check_password_hash, generate_password_hash
from werkzeug.utils import secure_filename

import qrcode

from aceite import TEXTO_ACEITE, hash_contrato, mascarar_cpf, validar_aceite
from analise import DECISAO_ROTULOS, normalizar_analise, resumo_risco
from arquivos import (
    gerar_nome_arquivo,
    mime_de_nome,
    validar_upload,
    validar_urls_fotos,
)
import emails as templates_email
from asaas import buscar_pix_qrcode, criar_cliente, criar_cobranca  # noqa: F401 - Asaas é opcional (aluguel)
from assinatura import (
    PLANOS,
    estado_assinatura,
    gerar_txid_assinatura,
    pode_cadastrar_contrato,
    pode_cadastrar_imovel,
    proximo_vencimento_apos_pagamento,
)
from dossie import gerar_pdf_dossie
from historico import dias_atraso_pagamento, resumo_manutencoes, resumo_pagamentos
from indices import buscar_indice, normalizar_indice
from lembretes import (
    decidir_canal,
    enviar_email,
    link_whatsapp,
    mensagem_lembrete,
    provedor_email,
    rotulo_tipo,
    tipo_lembrete,
)
from pdf_contrato import gerar_pdf_contrato
from pix import gerar_copia_e_cola, gerar_txid
from recibo import gerar_pdf_recibo
from storage import r2_ativo, salvar_arquivo, url_assinada_r2

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
)
logger = logging.getLogger("aluguel_seguro")

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")

app = Flask(__name__)  # sem static_folder: a raiz do repo NÃO é servida (antes, /.env era público)
app.config["MAX_CONTENT_LENGTH"] = 10 * 1024 * 1024  # uploads até 10 MB
_secret = os.environ.get("APP_SECRET", "").strip()
if not _secret:
    # Sem APP_SECRET, a sessão é aleatória a cada boot (não forjável com valor padrão).
    # Em deploy, configure APP_SECRET no .env / nas variáveis do Render.
    _secret = os.urandom(32).hex()
app.secret_key = _secret
_origins = [o.strip() for o in os.environ.get("ALLOWED_ORIGINS", "http://127.0.0.1:5000,http://localhost:5000").split(",") if o.strip()]
CORS(app, supports_credentials=True, origins=_origins)

if os.environ.get("PORT") and not os.environ.get("APP_PASSWORD", "").strip():
    raise RuntimeError("Em deploy, configure APP_PASSWORD no ambiente — sem ela, a API ficaria aberta.")

UPLOADS = ROOT / "backend" / "uploads"
UPLOADS.mkdir(parents=True, exist_ok=True)


def _login_obrigatorio():
    """Login só quando APP_PASSWORD está no .env; sem senha, modo aberto (local).
    Em deploy (PORT definido, ex.: Render), sem APP_PASSWORD o servidor nem sobe."""
    senha = os.environ.get("APP_PASSWORD", "").strip()
    if not senha:
        return False
    from flask import session

    return session.get("logado") != True  # noqa: E712


def _dono_id():
    """ID do proprietário logado com conta própria, ou None (admin APP_PASSWORD / modo local)."""
    from flask import session

    return session.get("proprietario_id")


def _logado_admin():
    """True no login legado APP_PASSWORD: logado, mas sem conta de proprietário."""
    from flask import session

    return session.get("logado") is True and not session.get("proprietario_id")


def _inquilino_sessao_id():
    """ID do inquilino logado, ou None. Sessão separada da do proprietário:
    chaves próprias (inquilino_logado/inquilino_id), nunca "logado"."""
    from flask import session

    if session.get("inquilino_logado") is True:
        return session.get("inquilino_id")
    return None


def _contrato_pertence_ao_inquilino(cur, contrato_id, inquilino_id):
    """True só se o contrato é do inquilino da sessão (anti-IDOR)."""
    if not inquilino_id:
        return False
    cur.execute("select inquilino_id from contratos where id=%s", (contrato_id,))
    row = cur.fetchone()
    if not row:
        return False
    dono = row["inquilino_id"] if isinstance(row, dict) else row[0]
    return str(dono) == str(inquilino_id)


@app.before_request
def _proteger():
    from flask import request, session

    if request.path.startswith("/api/") and request.path not in (
        "/api/login",
        "/api/cadastro",
        "/api/recuperar-senha",
        "/api/health",
        "/api/webhooks/asaas",
        "/api/jobs/atualizar-atrasos",
        "/api/jobs/lembretes",
    ):
        # Área do inquilino é por link do contrato, sem login do proprietário.
        if request.path.startswith("/api/inquilino/"):
            return None
        if _login_obrigatorio():
            return jsonify({"erro": "Faça login primeiro"}), 401


def _link_app(caminho):
    """URL pública do app para e-mails, ou None sem APP_BASE_URL."""
    base = (os.environ.get("APP_BASE_URL") or "").strip().rstrip("/")
    return f"{base}{caminho}" if base else None


def _enviar_email_sistema(evento, destinatario, nome_destinatario, template):
    """Envia e-mail de evento do sistema, sem fingir e sem quebrar a rota.

    Só sai com Brevo/Resend + EMAIL_FROM (ver lembretes.enviar_email);
    sem provedor devolve False e nenhuma chamada de rede é feita.
    Falha de e-mail nunca desfaz o evento já gravado (cadastro,
    comprovante, assinatura): devolve False e registra no log.
    """
    try:
        ok, detalhe = enviar_email(
            destinatario, nome_destinatario,
            template["assunto"], template["texto"])
    except Exception:  # noqa: BLE001 - e-mail é aviso, não a operação
        logger.exception("[email] evento %s falhou ao enviar", evento)
        return False
    logger.info("[email] evento %s enviado=%s detalhe=%s",
                evento, ok, detalhe)
    return bool(ok)


# --- Arquivos seguros: download só autenticado/dono ou link assinado ---
# Uploads têm nome aleatório (arquivos.gerar_nome_arquivo) e nenhuma URL
# pública. Esta rota confere no banco a quem o arquivo pertence:
# proprietário dono do contrato/imóvel/assinatura, inquilino do contrato
# ou admin (login APP_PASSWORD). A área do inquilino por link (sem
# login) recebe da API um link assinado temporário (HMAC + validade),
# gerado só para o PDF do contrato daquele link.

def _assinatura_download(nome, expira):
    chave = app.secret_key
    if isinstance(chave, str):
        chave = chave.encode("utf-8")
    mensagem = f"download:{nome}:{expira}".encode("utf-8")
    return hmac.new(chave, mensagem, hashlib.sha256).hexdigest()


def _link_download_assinado(nome, horas=24):
    expira = int(time.time()) + horas * 3600
    return (f"/uploads/{nome}?exp={expira}"
            f"&assinatura={_assinatura_download(nome, expira)}")


def _download_assinado_valido(nome):
    try:
        expira = int(request.args.get("exp") or 0)
    except (TypeError, ValueError):
        return False
    assinatura = request.args.get("assinatura") or ""
    if expira < int(time.time()) or not assinatura:
        return False
    return hmac.compare_digest(assinatura,
                               _assinatura_download(nome, expira))


def _nome_arquivo_de_url(url):
    """Nome interno de uma referência /uploads/... ou URL antiga do R2.

    Devolve None para URL externa colada pelo usuário (foto hospedada
    fora), que continua sendo exibida como está.
    """
    if not isinstance(url, str) or not url.strip():
        return None
    texto = url.strip()
    base_r2 = (os.environ.get("R2_PUBLIC_URL") or "").strip().rstrip("/")
    if base_r2 and texto.startswith(base_r2 + "/"):
        nome = texto[len(base_r2) + 1:].split("?")[0]
        return secure_filename(nome) or None
    # Domínio público padrão do R2 (pub-<id>.r2.dev), mesmo sem a
    # variável no ambiente: é referência antiga nossa, não foto externa.
    partes = urlparse(texto)
    if partes.hostname and re.fullmatch(r"pub-[a-z0-9]+\.r2\.dev",
                                         partes.hostname):
        nome = partes.path.rsplit("/", 1)[-1]
        return secure_filename(nome) or None
    caminho = urlparse(texto).path if "://" in texto else texto.split("?")[0]
    if "/uploads/" in caminho:
        nome = caminho.rsplit("/uploads/", 1)[1]
        if nome and "/" not in nome:
            return secure_filename(nome) or None
    return None


def _referencia_interna_arquivo(url):
    """Reescreve URL antiga (R2 público) para a rota autenticada."""
    nome = _nome_arquivo_de_url(url)
    return f"/uploads/{nome}" if nome else url


def _arquivo_pertence(cur, nome, dono=None, inquilino_id=None):
    """True se o arquivo é do proprietário/inquilino informado.

    Procura a referência do nome em comprovantes de pagamento, PDF
    assinado do contrato, fotos de vistoria/imóvel e comprovante da
    assinatura — sempre amarrado ao dono ou ao inquilino do contrato.
    """
    padrao = "%/" + nome.replace("\\", "\\\\").replace("%", "\\%") \
        .replace("_", "\\_")
    referencia = f"/uploads/{nome}"
    if dono:
        consultas = [
            ("select 1 from pagamentos p join contratos c "
             "on c.id = p.contrato_id where p.comprovante_nome=%s "
             "and c.proprietario_id=%s limit 1", (nome, dono)),
            ("select 1 from contratos where proprietario_id=%s "
             "and (pdf_url=%s or pdf_url like %s escape '\\') limit 1",
             (dono, referencia, padrao)),
            ("select 1 from vistorias v join contratos c "
             "on c.id = v.contrato_id where c.proprietario_id=%s and "
             "exists (select 1 from unnest(coalesce(v.fotos_url, '{}')) "
             "as u where u=%s or u like %s escape '\\') limit 1",
             (dono, referencia, padrao)),
            ("select 1 from imoveis where proprietario_id=%s and "
             "exists (select 1 from unnest(coalesce(fotos_url, '{}')) "
             "as u where u=%s or u like %s escape '\\') limit 1",
             (dono, referencia, padrao)),
        ]
        for sql, args in consultas:
            cur.execute(sql, args)
            if cur.fetchone():
                return True
        # Comprovante da mensalidade: colunas só existem após a 006.
        if _colunas_assinatura_existem(cur):
            cur.execute(
                "select 1 from proprietarios where id=%s "
                "and assinatura_comprovante_nome=%s limit 1",
                (dono, nome))
            if cur.fetchone():
                return True
        return False
    if inquilino_id:
        consultas = [
            ("select 1 from contratos where inquilino_id=%s "
             "and (pdf_url=%s or pdf_url like %s escape '\\') limit 1",
             (inquilino_id, referencia, padrao)),
            ("select 1 from pagamentos p join contratos c "
             "on c.id = p.contrato_id where p.comprovante_nome=%s "
             "and c.inquilino_id=%s limit 1", (nome, inquilino_id)),
            ("select 1 from vistorias v join contratos c "
             "on c.id = v.contrato_id where c.inquilino_id=%s and "
             "exists (select 1 from unnest(coalesce(v.fotos_url, '{}')) "
             "as u where u=%s or u like %s escape '\\') limit 1",
             (inquilino_id, referencia, padrao)),
        ]
        for sql, args in consultas:
            cur.execute(sql, args)
            if cur.fetchone():
                return True
    return False


@app.get("/uploads/<nome>")
def servir_upload(nome):
    """Download de arquivo enviado: só dono/inquilino/admin/assinado.

    Sem sessão e sem link assinado válido: 401, mesmo que o arquivo
    exista. Com sessão de outro proprietário/inquilino: 403. No modo
    local aberto (sem APP_PASSWORD) mantém o comportamento local.
    Com R2 privado, redireciona para URL assinada de 1 hora — gerada
    só depois desta checagem.
    """
    nome = secure_filename(nome)
    if not nome:
        return jsonify({"erro": "Arquivo não encontrado"}), 404
    autorizado = _download_assinado_valido(nome)
    if not autorizado and not os.environ.get("APP_PASSWORD", "").strip():
        autorizado = True  # modo local aberto, sem login configurado
    if not autorizado and _logado_admin():
        autorizado = True  # admin (APP_PASSWORD) opera o app inteiro
    if not autorizado:
        dono = _dono_id()
        inquilino_id = _inquilino_sessao_id()
        if not dono and not inquilino_id:
            return jsonify({"erro": "Faça login para baixar este arquivo"}), 401
        try:
            with get_conn() as conn:
                with conn.cursor() as cur:
                    autorizado = _arquivo_pertence(
                        cur, nome, dono=dono, inquilino_id=inquilino_id)
        except Exception as exc:  # noqa: BLE001
            logger.exception("erro: %s", exc)
            return jsonify({"erro": "Erro interno, tente novamente"}), 500
        if not autorizado:
            return _sem_acesso()
    caminho = UPLOADS / nome
    if caminho.is_file():
        mime = mime_de_nome(nome)
        # Inline só para tipos validados no upload (pdf/imagem); o resto
        # (legado) vai como anexo. Nosniff + CSP sandbox impedem que um
        # arquivo disfarçado vire HTML/JS na origem do app.
        resposta = send_from_directory(
            str(UPLOADS), nome, mimetype=mime,
            as_attachment=mime == "application/octet-stream")
        resposta.headers["X-Content-Type-Options"] = "nosniff"
        resposta.headers["Content-Security-Policy"] = "default-src 'none'; sandbox"
        resposta.headers["Cache-Control"] = "private, no-store"
        return resposta
    if r2_ativo():
        from flask import redirect

        return redirect(url_assinada_r2(nome))
    return jsonify({"erro": "Arquivo não encontrado"}), 404


_POOL = None
_POOL_LOCK = threading.Lock()


def _pool():
    """Pool de conexões com o Neon, criado preguiçosamente (1 a 5 conexões)."""
    global _POOL
    if _POOL is None:
        with _POOL_LOCK:
            if _POOL is None:
                url = os.environ.get("DATABASE_URL", "").strip()
                if not url:
                    raise RuntimeError("DATABASE_URL não definida no .env local")
                _POOL = psycopg2.pool.ThreadedConnectionPool(1, 5, url)
    return _POOL


class _ConexaoPool:
    """Context manager compatível com o uso antigo `with get_conn() as conn:`.

    Devolve a conexão ao pool ao sair, sem fechar. Não faz commit
    automático: o código continua fazendo conn.commit() explicitamente.
    Em exceção, ou se restar transação aberta, faz rollback antes de devolver.
    """

    def __init__(self, conn):
        self._conn = conn

    def __enter__(self):
        return self._conn

    def __exit__(self, exc_type, exc, tb):
        try:
            if exc_type is not None:
                self._conn.rollback()
            elif self._conn.get_transaction_status() == psycopg2.extensions.TRANSACTION_STATUS_INTRANS:
                self._conn.rollback()
        finally:
            _pool().putconn(self._conn)
        return False


def get_conn():
    return _ConexaoPool(_pool().getconn())


def _dono_do_contrato(cur, contrato_id):
    """proprietario_id de um contrato, ou None se o contrato não existir."""
    cur.execute("select proprietario_id from contratos where id=%s", (contrato_id,))
    row = cur.fetchone()
    if not row:
        return None
    return row["proprietario_id"] if isinstance(row, dict) else row[0]



def _valor_atualizado(valor, vencimento, status, multa_atraso_pct=None):
    """Valor atualizado de uma cobrança vencida: multa + juros pro-rata.

    Multa: multa_atraso_pct do contrato (padrão 2%) sobre o valor.
    Juros: 1% ao mês, pro-rata (dias de atraso / 30).
    Não altera o valor no banco — só o valor cobrado no Pix.
    """
    from datetime import date as _date

    valor = float(valor or 0)
    if status == "pago" or not vencimento:
        return {"valor_original": round(valor, 2), "valor_atualizado": round(valor, 2),
                "multa": 0.0, "juros": 0.0, "multa_juros": 0.0, "dias_atraso": 0}
    if isinstance(vencimento, str):
        vencimento = _date.fromisoformat(vencimento[:10])
    dias = (_date.today() - vencimento).days
    if dias <= 0 or status not in ("pendente", "atrasado"):
        return {"valor_original": round(valor, 2), "valor_atualizado": round(valor, 2),
                "multa": 0.0, "juros": 0.0, "multa_juros": 0.0, "dias_atraso": 0}
    try:
        multa_pct = float(multa_atraso_pct) if multa_atraso_pct not in (None, "") else 2.0
    except (TypeError, ValueError):
        multa_pct = 2.0
    multa = round(valor * multa_pct / 100, 2)
    juros = round(valor * 0.01 * dias / 30, 2)
    atualizado = round(valor + multa + juros, 2)
    return {"valor_original": round(valor, 2), "valor_atualizado": atualizado,
            "multa": multa, "juros": juros,
            "multa_juros": round(multa + juros, 2), "dias_atraso": dias}

def _sem_acesso():
    return jsonify({"erro": "Sem acesso a esse registro"}), 403


# Rate limit básico em memória (sem dependência nova): por IP + rota.
# Limite por processo — no Render free (1 instância) segura força bruta simples;
# com várias instâncias, cada uma conta separado (documentado no README).
_RATE = {}
_RATE_LOCK = threading.Lock()


def _rate_limit_ok(chave, limite, janela_seg=900, agora=None):
    """True se ainda pode tentar; registra a tentativa. Janela deslizante."""
    agora = time.time() if agora is None else agora
    with _RATE_LOCK:
        tentativas = [t for t in _RATE.get(chave, []) if agora - t < janela_seg]
        if len(tentativas) >= limite:
            _RATE[chave] = tentativas
            return False
        tentativas.append(agora)
        _RATE[chave] = tentativas
        return True


def _rate_limit_limpar():
    with _RATE_LOCK:
        _RATE.clear()


def _limitar(rota, limite):
    """429 se o IP estourou o limite da rota; None se pode seguir."""
    ip = request.headers.get("X-Forwarded-For", request.remote_addr or "?").split(",")[0].strip()
    if not _rate_limit_ok(f"{rota}:{ip}", limite):
        return jsonify({"erro": "Muitas tentativas. Aguarde alguns minutos e tente de novo."}), 429
    return None


def _email_recuperacao_configurado():
    """Recuperação por e-mail preparada, desligada sem provedor configurado.

    Para ligar no futuro: criar conta Brevo ou Resend e definir no ambiente
    BREVO_API_KEY ou RESEND_API_KEY + EMAIL_FROM. Sem isso, nenhum e-mail
    é enviado — a redefinição é feita pelo proprietário/admin no app.
    """
    return provedor_email() is not None


@app.get("/api/health")
def health():
    try:
        with get_conn() as conn:
            with conn.cursor() as cur:
                cur.execute("select 1")
                cur.fetchone()
        return jsonify({"ok": True, "banco": "neon"})
    except Exception as exc:  # noqa: BLE001
        logger.error("[health] erro: %s", exc)
        return jsonify({"ok": False, "erro": "Sem conexão com o banco"}), 500


@app.post("/api/cadastro")
def cadastro():
    """Cadastro de novo proprietário: nome, e-mail e senha própria (hash).
    Já entra logado, vendo só os dados dele."""
    from flask import session

    limitado = _limitar("cadastro", 10)
    if limitado:
        return limitado
    dados = request.get_json(silent=True) or {}
    nome = (dados.get("nome") or "").strip()
    email = (dados.get("email") or "").strip().lower()
    senha = dados.get("senha") or ""
    if not nome or not email or len(senha) < 6:
        return jsonify({"erro": "Informe nome, e-mail e uma senha com 6 ou mais caracteres"}), 400
    try:
        with get_conn() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                cur.execute("select id from proprietarios where lower(email)=%s", (email,))
                if cur.fetchone():
                    return jsonify({"erro": "Esse e-mail já tem uma conta. Faça login."}), 400
                cur.execute(
                    "insert into proprietarios (nome, email, telefone, chave_pix, cidade, senha_hash) "
                    "values (%s, %s, %s, %s, %s, %s) returning id",
                    (
                        nome,
                        email,
                        dados.get("telefone") or None,
                        (dados.get("chave_pix") or "").strip() or None,
                        dados.get("cidade") or None,
                        generate_password_hash(senha),
                    ),
                )
                proprietario = cur.fetchone()
            conn.commit()
        session.pop("inquilino_logado", None); session.pop("inquilino_id", None)
        session["logado"] = True
        session["proprietario_id"] = str(proprietario["id"])
        email_enviado = _enviar_email_sistema(
            "boas_vindas_proprietario", email, nome,
            templates_email.boas_vindas_proprietario(
                nome, link_app=_link_app("/login.html")))
        return jsonify({"ok": True, "id": str(proprietario["id"]),
                        "email_boas_vindas_enviado": email_enviado,
                        "email_configurado": provedor_email() is not None}), 201
    except Exception as exc:  # noqa: BLE001
        logger.exception("erro: %s", exc); return jsonify({"erro": "Erro interno, tente novamente"}), 500


@app.post("/api/login")
def login():
    from flask import session

    limitado = _limitar("login", 20)
    if limitado:
        return limitado
    dados = request.get_json(silent=True) or {}
    email = (dados.get("email") or "").strip().lower()
    senha = dados.get("senha") or ""
    # Login com conta própria (e-mail + senha do cadastro).
    if email:
        try:
            with get_conn() as conn:
                with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                    cur.execute("select id, senha_hash from proprietarios where lower(email)=%s", (email,))
                    row = cur.fetchone()
            if row and row.get("senha_hash") and check_password_hash(row["senha_hash"], senha):
                session.pop("inquilino_logado", None); session.pop("inquilino_id", None)
                session["logado"] = True
                session["proprietario_id"] = str(row["id"])
                return jsonify({"ok": True})
            return jsonify({"erro": "E-mail ou senha incorretos"}), 401
        except Exception as exc:  # noqa: BLE001
            logger.exception("erro: %s", exc); return jsonify({"erro": "Erro interno, tente novamente"}), 500
    # Login legado: senha única APP_PASSWORD (admin, vê tudo).
    senha_app = os.environ.get("APP_PASSWORD", "").strip()
    if not senha_app:
        # Modo local aberto: marca a sessão para a raiz abrir o painel.
        session.pop("inquilino_logado", None); session.pop("inquilino_id", None)
        session["logado"] = True
        session.pop("proprietario_id", None)
        return jsonify({"ok": True, "aviso": "Sem APP_PASSWORD no .env — login desativado"}), 200
    if senha == senha_app:
        session.pop("inquilino_logado", None); session.pop("inquilino_id", None)
        session["logado"] = True
        session.pop("proprietario_id", None)
        return jsonify({"ok": True})
    return jsonify({"erro": "Senha incorreta"}), 401


@app.get("/api/me")
def me():
    from flask import session

    return jsonify(
        {
            "logado": bool(session.get("logado")) or not os.environ.get("APP_PASSWORD", "").strip(),
            "proprietario_id": session.get("proprietario_id"),
        }
    )


@app.post("/api/logout")
def logout():
    from flask import session

    session.clear()
    return jsonify({"ok": True})


@app.post("/api/me/senha")
def trocar_senha_proprietario():
    """Proprietário logado (conta própria) troca a própria senha."""
    dono = _dono_id()
    if not dono:
        return jsonify({"erro": "Entre com sua conta de proprietário para trocar a senha"}), 401
    dados = request.get_json(silent=True) or {}
    atual = dados.get("senha_atual") or ""
    nova = dados.get("senha_nova") or ""
    if len(nova) < 6:
        return jsonify({"erro": "A nova senha precisa de 6 ou mais caracteres"}), 400
    try:
        with get_conn() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                cur.execute("select senha_hash from proprietarios where id=%s", (dono,))
                row = cur.fetchone()
                if not row or not row.get("senha_hash") or not check_password_hash(row["senha_hash"], atual):
                    return jsonify({"erro": "Senha atual incorreta"}), 401
                cur.execute("update proprietarios set senha_hash=%s where id=%s",
                            (generate_password_hash(nova), dono))
            conn.commit()
        return jsonify({"ok": True})
    except Exception as exc:  # noqa: BLE001
        logger.exception("erro: %s", exc); return jsonify({"erro": "Erro interno, tente novamente"}), 500


@app.post("/api/proprietarios/<proprietario_id>/redefinir-senha")
def admin_redefinir_senha_proprietario(proprietario_id):
    """Admin (login APP_PASSWORD, sem conta própria) redefine a senha de um
    proprietário que esqueceu — sem e-mail externo. Proprietário com conta
    própria NÃO pode redefinir a de outro (403)."""
    if _dono_id():
        return _sem_acesso()
    dados = request.get_json(silent=True) or {}
    nova = dados.get("senha") or ""
    if len(nova) < 6:
        return jsonify({"erro": "A nova senha precisa de 6 ou mais caracteres"}), 400
    try:
        with get_conn() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                cur.execute("select id from proprietarios where id=%s", (proprietario_id,))
                if not cur.fetchone():
                    return jsonify({"erro": "Proprietário não encontrado"}), 404
                cur.execute("update proprietarios set senha_hash=%s where id=%s",
                            (generate_password_hash(nova), proprietario_id))
            conn.commit()
        return jsonify({"ok": True})
    except Exception as exc:  # noqa: BLE001
        logger.exception("erro: %s", exc); return jsonify({"erro": "Erro interno, tente novamente"}), 500



# --- Assinatura / mensalidade do proprietário: Pix direto, sem gateway ---
# O proprietário paga a mensalidade por Pix direto (QR + Copia e Cola)
# para a chave configurada no ambiente (ASSINATURA_CHAVE_PIX /
# ASSINATURA_NOME / ASSINATURA_CIDADE — valores só no servidor, nunca no
# código nem no chat), envia o comprovante e o admin (Ewerton) confirma
# manualmente, ativando 30 dias. Sem as variáveis, a tela mostra que a
# cobrança ainda não foi ativada e nenhuma cobrança é fingida.
# Sem a migração 006, nada bloqueia: estado padrão é teste.

def _colunas_assinatura_existem(cur):
    cur.execute(
        "select 1 from information_schema.columns "
        "where table_name='proprietarios' and column_name='plano'"
    )
    return cur.fetchone() is not None


def _linha_assinatura(cur, proprietario_id):
    """Linha de assinatura do proprietário, ou None sem migração 006."""
    if not proprietario_id or not _colunas_assinatura_existem(cur):
        return None
    cur.execute(
        "select id, nome, email, telefone, cpf_cnpj, plano, assinatura_status, "
        "teste_ate, proximo_vencimento, plano_pendente, assinatura_txid, "
        "assinatura_comprovante_hash, assinatura_comprovante_nome, "
        "assinatura_comprovante_em, assinatura_confirmada_em "
        "from proprietarios where id=%s",
        (proprietario_id,),
    )
    return cur.fetchone()


def _contar_imoveis(cur, proprietario_id):
    cur.execute("select count(*) as total from imoveis where proprietario_id=%s",
                (proprietario_id,))
    row = cur.fetchone()
    return int(row["total"] if isinstance(row, dict) else row[0])


def _bloqueio_cadastro(cur, proprietario_id, tipo):
    """Resposta 403 de bloqueio leve/limite, ou None se pode cadastrar.

    Sem migração 006 ou sem proprietário, não bloqueia (app não trava).
    Leitura e Pix do inquilino nunca passam por aqui.
    """
    try:
        linha = _linha_assinatura(cur, proprietario_id)
    except Exception:  # noqa: BLE001 - assinatura nunca trava o cadastro
        logger.exception("assinatura: erro ao ler estado, liberando cadastro")
        return None
    if linha is None:
        return None
    estado = estado_assinatura(linha)
    if tipo == "imovel":
        pode, mensagem = pode_cadastrar_imovel(
            estado, _contar_imoveis(cur, proprietario_id))
    else:
        pode, mensagem = pode_cadastrar_contrato(estado)
    if pode:
        return None
    return jsonify({
        "erro": mensagem,
        "assinatura": estado,
        "upgrade_url": "/assinatura.html",
    }), 403


def _pix_assinatura_config():
    """Config do Pix da mensalidade, só do ambiente. None se incompleta."""
    chave = os.environ.get("ASSINATURA_CHAVE_PIX", "").strip()
    nome = os.environ.get("ASSINATURA_NOME", "").strip()
    cidade = os.environ.get("ASSINATURA_CIDADE", "").strip()
    if not chave or not nome or not cidade:
        return None
    return {"chave_pix": chave, "nome": nome, "cidade": cidade}


def _copia_e_cola_assinatura(linha):
    """Copia e Cola da mensalidade pendente, ou None sem config/pendência."""
    config = _pix_assinatura_config()
    plano = (linha or {}).get("plano_pendente")
    txid = (linha or {}).get("assinatura_txid")
    if not config or plano not in PLANOS or not txid:
        return None
    return gerar_copia_e_cola(
        config["chave_pix"], config["nome"], config["cidade"],
        PLANOS[plano]["preco"], txid,
    )


@app.get("/api/assinatura")
def minha_assinatura():
    """Plano atual, limite, uso, dias de teste, pendência e planos."""
    dono = _dono_id()
    planos = [
        {"id": pid, "nome": d["nome"], "preco": d["preco"],
         "limite_imoveis": d["limite_imoveis"]}
        for pid, d in PLANOS.items()
    ]
    base = {"planos": planos, "cobranca_ativada": _pix_assinatura_config() is not None}
    if not dono:
        if _logado_admin():
            # Admin (senha única) não tem assinatura própria: vê a tela,
            # os planos e as confirmações pendentes, mas não assina por
            # nenhum proprietário (checagem de dono intacta).
            return jsonify({
                **base,
                "ok": True,
                "admin": True,
                "assinatura": None,
                "imoveis_atual": None,
                "pendente": None,
                "aviso": "Você entrou como administrador (senha única), "
                         "não com uma conta de proprietário. Para ver seu "
                         "plano, gerar o QR Code e testar a assinatura, "
                         "saia e entre com o e-mail e a senha da sua conta "
                         "de proprietário. As confirmações pendentes "
                         "aparecem abaixo.",
            })
        return jsonify({**base, "erro": "Entre com sua conta de proprietário "
                        "(e-mail e senha) para ver sua assinatura"}), 401
    try:
        with get_conn() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                linha = _linha_assinatura(cur, dono)
                imoveis_atual = _contar_imoveis(cur, dono)
        estado = estado_assinatura(linha)
        pendente = None
        if linha and linha.get("plano_pendente") in PLANOS:
            pendente = {
                "plano": linha["plano_pendente"],
                "plano_nome": PLANOS[linha["plano_pendente"]]["nome"],
                "valor": PLANOS[linha["plano_pendente"]]["preco"],
                "txid": linha.get("assinatura_txid"),
                "copia_e_cola": _copia_e_cola_assinatura(linha),
                "qr_url": "/api/assinatura/pix/qr.png",
                "comprovante_enviado": bool(linha.get("assinatura_comprovante_hash")),
                "comprovante_nome": linha.get("assinatura_comprovante_nome"),
            }
        return jsonify({
            **base,
            "ok": True,
            "assinatura": estado,
            "imoveis_atual": imoveis_atual,
            "pendente": pendente,
            "migracao_006_pendente": linha is None,
            "aviso": ("Rode a migração 006 no Neon para ativar plano, teste "
                      "e limite de imóveis." if linha is None else None),
        })
    except Exception as exc:  # noqa: BLE001
        logger.exception("erro: %s", exc); return jsonify({"erro": "Erro interno, tente novamente"}), 500


@app.post("/api/assinatura/assinar")
def assinar_plano():
    """Assinar/upgrade pagando Pix direto da mensalidade.

    Gera QR + Copia e Cola para a chave do ambiente e guarda o plano
    como pendente. O plano só ativa depois do comprovante e da
    confirmação manual do admin (30 dias). Sem as variáveis do Pix,
    devolve que a cobrança ainda não foi ativada — sem fingir cobrança.
    """
    dono = _dono_id()
    if not dono:
        if _logado_admin():
            return jsonify({"erro": "Você entrou como administrador (senha "
                            "única). Saia e entre com o e-mail e a senha da "
                            "sua conta de proprietário para assinar e gerar "
                            "o QR Code."}), 403
        return jsonify({"erro": "Entre com sua conta de proprietário "
                        "(e-mail e senha) para assinar"}), 401
    limitado = _limitar("assinar", 10)
    if limitado:
        return limitado
    dados = request.get_json(silent=True) or {}
    plano = (dados.get("plano") or "").strip().lower()
    if plano not in PLANOS:
        return jsonify({"erro": "Plano inválido. Escolha essencial, profissional ou premium."}), 400
    try:
        with get_conn() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                linha = _linha_assinatura(cur, dono)
                if linha is None:
                    return jsonify({
                        "erro": "Rode a migração 006 no Neon antes de assinar "
                                "(plano/teste/limite ainda não estão ativos).",
                        "migracao_006_pendente": True,
                    }), 409
                if _pix_assinatura_config() is None:
                    return jsonify({
                        "ok": False,
                        "cobranca_ativada": False,
                        "erro": "A cobrança da mensalidade ainda não foi ativada: "
                                "nenhum Pix foi gerado e seu plano não mudou. "
                                "Seu teste grátis continua valendo.",
                    }), 503
                txid = gerar_txid_assinatura(dono)
                cur.execute(
                    "update proprietarios set plano_pendente=%s, assinatura_txid=%s, "
                    "assinatura_comprovante_hash=null, assinatura_comprovante_nome=null, "
                    "assinatura_comprovante_em=null where id=%s "
                    "returning plano_pendente, assinatura_txid",
                    (plano, txid, dono),
                )
                atualizada = cur.fetchone()
            conn.commit()
        email_enviado = _enviar_email_sistema(
            "assinatura_pendente", linha.get("email"), linha.get("nome"),
            templates_email.assinatura_pendente(
                linha.get("nome"), PLANOS[plano]["nome"],
                PLANOS[plano]["preco"],
                link_assinatura=_link_app("/assinatura.html")))
        return jsonify({
            "ok": True,
            "plano_pendente": plano,
            "valor": PLANOS[plano]["preco"],
            "txid": txid,
            "copia_e_cola": _copia_e_cola_assinatura(atualizada),
            "qr_url": "/api/assinatura/pix/qr.png",
            "email_enviado": email_enviado,
            "mensagem": "Pague o Pix da mensalidade pelo QR Code ou Copia e Cola "
                        "e envie o comprovante aqui. O plano ativa por 30 dias "
                        "depois da confirmação.",
        })
    except Exception as exc:  # noqa: BLE001
        logger.exception("erro: %s", exc); return jsonify({"erro": "Erro interno, tente novamente"}), 500


@app.get("/api/assinatura/pix/qr.png")
def qr_pix_assinatura():
    """QR Code do Pix da mensalidade pendente do proprietário logado."""
    dono = _dono_id()
    if not dono:
        return jsonify({"erro": "Entre com sua conta de proprietário "
                        "(e-mail e senha) para ver o QR Code da mensalidade"}), 401
    try:
        with get_conn() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                linha = _linha_assinatura(cur, dono)
        copia_e_cola = _copia_e_cola_assinatura(linha)
        if not copia_e_cola:
            return jsonify({"erro": "Nenhuma mensalidade pendente com Pix gerado"}), 404
        img = qrcode.make(copia_e_cola)
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        buf.seek(0)
        return send_file(buf, mimetype="image/png")
    except Exception as exc:  # noqa: BLE001
        logger.exception("erro: %s", exc); return jsonify({"erro": "Erro interno, tente novamente"}), 500


@app.post("/api/assinatura/comprovante")
def comprovante_assinatura():
    """Comprovante do Pix da mensalidade, aguardando confirmação do admin."""
    dono = _dono_id()
    if not dono:
        return jsonify({"erro": "Entre com sua conta de proprietário "
                        "(e-mail e senha) para enviar o comprovante"}), 401
    arquivo = request.files.get("comprovante")
    if not arquivo or not arquivo.filename:
        return jsonify({"erro": "Envie o arquivo do comprovante"}), 400
    try:
        conteudo = arquivo.read()
        # Extensão + magic bytes: arquivo disfarçado é recusado, e o
        # nome gravado é aleatório (sem ID do proprietário nem original).
        extensao, tipo = validar_upload(
            arquivo.filename, conteudo, {"pdf", "jpg", "png"})
    except ValueError as exc:
        return jsonify({"erro": str(exc)}), 400
    try:
        hash_comprovante = hashlib.sha256(conteudo).hexdigest()
        nome_seguro = gerar_nome_arquivo("assinatura-comprovante", extensao)
        with get_conn() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                linha = _linha_assinatura(cur, dono)
                if not linha or linha.get("plano_pendente") not in PLANOS:
                    return jsonify({"erro": "Escolha um plano e gere o Pix antes "
                                             "de enviar o comprovante"}), 409
                salvar_arquivo(nome_seguro, conteudo, tipo)
                cur.execute(
                    "update proprietarios set assinatura_comprovante_hash=%s, "
                    "assinatura_comprovante_nome=%s, assinatura_comprovante_em=now() "
                    "where id=%s",
                    (hash_comprovante, nome_seguro, dono),
                )
            conn.commit()
        plano = linha["plano_pendente"]
        email_enviado = _enviar_email_sistema(
            "assinatura_comprovante_recebido",
            linha.get("email"), linha.get("nome"),
            templates_email.assinatura_comprovante_recebido(
                linha.get("nome"), PLANOS[plano]["nome"],
                PLANOS[plano]["preco"]))
        return jsonify({"ok": True, "hash": hash_comprovante,
                        "email_enviado": email_enviado,
                        "mensagem": "Comprovante enviado. O plano ativa por 30 dias "
                                    "depois da confirmação."})
    except Exception as exc:  # noqa: BLE001
        logger.exception("erro: %s", exc); return jsonify({"erro": "Erro interno, tente novamente"}), 500


def _admin_sem_conta_propria():
    """Admin = login APP_PASSWORD (sem proprietario_id na sessão)."""
    return _dono_id() is None


@app.get("/api/admin/assinaturas/pendentes")
def admin_assinaturas_pendentes():
    """Admin: mensalidades aguardando confirmação manual."""
    if not _admin_sem_conta_propria():
        return _sem_acesso()
    try:
        with get_conn() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                if not _colunas_assinatura_existem(cur):
                    return jsonify({"ok": True, "pendentes": [],
                                    "migracao_006_pendente": True})
                cur.execute(
                    "select id, nome, email, plano, assinatura_status, plano_pendente, "
                    "assinatura_txid, assinatura_comprovante_nome, "
                    "assinatura_comprovante_hash, assinatura_comprovante_em, "
                    "proximo_vencimento from proprietarios "
                    "where plano_pendente is not null "
                    "order by assinatura_comprovante_em nulls last, nome"
                )
                linhas = cur.fetchall()
        pendentes = []
        for linha in linhas:
            plano = linha.get("plano_pendente")
            pendentes.append({
                "proprietario_id": str(linha["id"]),
                "nome": linha.get("nome"),
                "email": linha.get("email"),
                "plano_atual": linha.get("plano"),
                "plano_pendente": plano,
                "valor": PLANOS[plano]["preco"] if plano in PLANOS else None,
                "txid": linha.get("assinatura_txid"),
                "comprovante_enviado": bool(linha.get("assinatura_comprovante_hash")),
                "comprovante_nome": linha.get("assinatura_comprovante_nome"),
                "comprovante_em": (linha["assinatura_comprovante_em"].isoformat()
                                    if linha.get("assinatura_comprovante_em") else None),
            })
        return jsonify({"ok": True, "pendentes": pendentes})
    except Exception as exc:  # noqa: BLE001
        logger.exception("erro: %s", exc); return jsonify({"erro": "Erro interno, tente novamente"}), 500


@app.post("/api/admin/assinaturas/<proprietario_id>/confirmar")
def admin_confirmar_assinatura(proprietario_id):
    """Admin confirma o Pix recebido: ativa o plano pendente por 30 dias.

    Renovação antecipada soma 30 dias ao vencimento atual, se ele ainda
    estiver no futuro. Proprietário com conta própria não confirma (403).
    """
    if not _admin_sem_conta_propria():
        return _sem_acesso()
    try:
        with get_conn() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                linha = _linha_assinatura(cur, proprietario_id)
                if not linha:
                    return jsonify({"erro": "Proprietário não encontrado ou "
                                             "migração 006 pendente"}), 404
                plano = linha.get("plano_pendente")
                if plano not in PLANOS:
                    return jsonify({"erro": "Nenhuma mensalidade pendente para confirmar"}), 409
                vencimento = proximo_vencimento_apos_pagamento(
                    linha.get("proximo_vencimento"))
                cur.execute(
                    "update proprietarios set plano=%s, assinatura_status='ativo', "
                    "proximo_vencimento=%s, plano_pendente=null, "
                    "assinatura_confirmada_em=now() where id=%s",
                    (plano, vencimento, proprietario_id),
                )
            conn.commit()
        email_enviado = _enviar_email_sistema(
            "assinatura_ativada", linha.get("email"), linha.get("nome"),
            templates_email.assinatura_ativada(
                linha.get("nome"), PLANOS[plano]["nome"], vencimento,
                link_assinatura=_link_app("/assinatura.html")))
        return jsonify({"ok": True, "plano": plano,
                        "proximo_vencimento": vencimento.isoformat(),
                        "email_enviado": email_enviado,
                        "mensagem": f"Plano {PLANOS[plano]['nome']} ativo até "
                                    f"{vencimento.isoformat()}."})
    except Exception as exc:  # noqa: BLE001
        logger.exception("erro: %s", exc); return jsonify({"erro": "Erro interno, tente novamente"}), 500


@app.post("/api/admin/assinaturas/<proprietario_id>/recusar")
def admin_recusar_assinatura(proprietario_id):
    """Admin recusa/limpa uma pendência (ex.: comprovante errado)."""
    if not _admin_sem_conta_propria():
        return _sem_acesso()
    try:
        with get_conn() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                if not _colunas_assinatura_existem(cur):
                    return jsonify({"erro": "Migração 006 pendente"}), 409
                linha = _linha_assinatura(cur, proprietario_id)
                cur.execute(
                    "update proprietarios set plano_pendente=null, assinatura_txid=null, "
                    "assinatura_comprovante_hash=null, assinatura_comprovante_nome=null, "
                    "assinatura_comprovante_em=null where id=%s returning id",
                    (proprietario_id,),
                )
                if not cur.fetchone():
                    return jsonify({"erro": "Proprietário não encontrado"}), 404
            conn.commit()
        email_enviado = False
        if linha and linha.get("plano_pendente") in PLANOS:
            email_enviado = _enviar_email_sistema(
                "assinatura_recusada", linha.get("email"), linha.get("nome"),
                templates_email.assinatura_recusada(
                    linha.get("nome"),
                    PLANOS[linha["plano_pendente"]]["nome"],
                    link_assinatura=_link_app("/assinatura.html")))
        return jsonify({"ok": True, "email_enviado": email_enviado,
                        "mensagem": "Pendência limpa. O proprietário "
                                    "pode gerar um Pix novo."})
    except Exception as exc:  # noqa: BLE001
        logger.exception("erro: %s", exc); return jsonify({"erro": "Erro interno, tente novamente"}), 500


@app.post("/api/recuperar-senha")
def recuperar_senha():
    """Pedido de recuperação — resposta sempre genérica (não revela se o
    e-mail existe). Sem provedor de e-mail configurado (BREVO_API_KEY ou
    RESEND_API_KEY + EMAIL_FROM), nenhum e-mail é enviado: o caminho é o
    proprietário redefinir a senha do inquilino, ou o admin a do proprietário."""
    limitado = _limitar("recuperar-senha", 10)
    if limitado:
        return limitado
    dados = request.get_json(silent=True) or {}
    email = (dados.get("email") or "").strip().lower()
    if email:
        logger.info("[recuperar-senha] pedido para %s (email_configurado=%s)",
                    email, _email_recuperacao_configurado())
    return jsonify({
        "ok": True,
        "mensagem": "Se esse e-mail tiver conta, você receberá as instruções. "
                    "Sem e-mail configurado, peça ao proprietário (inquilino) "
                    "ou ao administrador (proprietário) para redefinir sua senha no app.",
        "email_configurado": _email_recuperacao_configurado(),
    })



@app.post("/api/inquilinos/<inquilino_id>/acesso")
def definir_acesso_inquilino(inquilino_id):
    """Proprietário define o login do inquilino (convite): e-mail + senha inicial.

    Só para inquilino ligado a um contrato do proprietário logado
    (admin APP_PASSWORD / modo local sem dono pode para qualquer um).
    A senha fica como hash; o proprietário passa a senha inicial ao
    inquilino, que pode trocá-la depois em /api/inquilino/me/senha.
    """
    dono = _dono_id()
    dados = request.get_json(silent=True) or {}
    email = (dados.get("email") or "").strip().lower()
    senha = dados.get("senha") or ""
    if not email or "@" not in email or len(senha) < 6:
        return jsonify({"erro": "Informe o e-mail do inquilino e uma senha inicial com 6 ou mais caracteres"}), 400
    try:
        with get_conn() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                cur.execute("select id, nome from inquilinos where id=%s",
                            (inquilino_id,))
                inquilino = cur.fetchone()
                if not inquilino:
                    return jsonify({"erro": "Inquilino não encontrado"}), 404
                if dono:
                    cur.execute(
                        "select 1 from contratos where inquilino_id=%s and proprietario_id=%s limit 1",
                        (inquilino_id, dono),
                    )
                    if not cur.fetchone():
                        return _sem_acesso()
                cur.execute(
                    "select id from inquilinos where lower(email)=%s and id<>%s",
                    (email, inquilino_id),
                )
                if cur.fetchone():
                    return jsonify({"erro": "Esse e-mail já é o login de outro inquilino"}), 400
                cur.execute(
                    "update inquilinos set email=%s, senha_hash=%s where id=%s",
                    (email, generate_password_hash(senha), inquilino_id),
                )
            conn.commit()
        # Boas-vindas sem a senha: o proprietário passa a senha inicial.
        email_enviado = _enviar_email_sistema(
            "boas_vindas_inquilino", email, inquilino.get("nome"),
            templates_email.boas_vindas_inquilino(
                inquilino.get("nome"),
                link_login=_link_app("/login-inquilino.html")))
        return jsonify({"ok": True, "email": email,
                        "email_boas_vindas_enviado": email_enviado})
    except Exception as exc:  # noqa: BLE001
        logger.exception("erro: %s", exc); return jsonify({"erro": "Erro interno, tente novamente"}), 500


@app.post("/api/inquilinos/<inquilino_id>/redefinir-senha")
def redefinir_senha_inquilino(inquilino_id):
    """Proprietário redefine só a senha do inquilino dele (esqueceu a senha),
    mantendo o e-mail de login. Mesma checagem de dono do convite."""
    dono = _dono_id()
    dados = request.get_json(silent=True) or {}
    nova = dados.get("senha") or ""
    if len(nova) < 6:
        return jsonify({"erro": "A nova senha precisa de 6 ou mais caracteres"}), 400
    try:
        with get_conn() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                cur.execute("select id, email from inquilinos where id=%s", (inquilino_id,))
                inq = cur.fetchone()
                if not inq:
                    return jsonify({"erro": "Inquilino não encontrado"}), 404
                if dono:
                    cur.execute(
                        "select 1 from contratos where inquilino_id=%s and proprietario_id=%s limit 1",
                        (inquilino_id, dono),
                    )
                    if not cur.fetchone():
                        return _sem_acesso()
                cur.execute("update inquilinos set senha_hash=%s where id=%s",
                            (generate_password_hash(nova), inquilino_id))
            conn.commit()
        return jsonify({"ok": True, "email": inq.get("email")})
    except Exception as exc:  # noqa: BLE001
        logger.exception("erro: %s", exc); return jsonify({"erro": "Erro interno, tente novamente"}), 500


@app.post("/api/inquilino/login")
def login_inquilino():
    """Login do inquilino (e-mail + senha definidos pelo proprietário)."""
    from flask import session

    limitado = _limitar("login-inquilino", 20)
    if limitado:
        return limitado
    dados = request.get_json(silent=True) or {}
    email = (dados.get("email") or "").strip().lower()
    senha = dados.get("senha") or ""
    if not email or not senha:
        return jsonify({"erro": "Informe e-mail e senha"}), 400
    try:
        with get_conn() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                cur.execute(
                    "select id, nome, senha_hash from inquilinos where lower(email)=%s",
                    (email,),
                )
                row = cur.fetchone()
        if row and row.get("senha_hash") and check_password_hash(row["senha_hash"], senha):
            # Papéis não se misturam: sair da sessão de proprietário.
            session.pop("logado", None); session.pop("proprietario_id", None)
            session["inquilino_logado"] = True
            session["inquilino_id"] = str(row["id"])
            return jsonify({"ok": True, "nome": row["nome"]})
        return jsonify({"erro": "E-mail ou senha incorretos"}), 401
    except Exception as exc:  # noqa: BLE001
        logger.exception("erro: %s", exc); return jsonify({"erro": "Erro interno, tente novamente"}), 500


@app.post("/api/inquilino/logout")
def logout_inquilino():
    from flask import session

    session.pop("inquilino_logado", None); session.pop("inquilino_id", None)
    return jsonify({"ok": True})


@app.get("/api/inquilino/me")
def me_inquilino():
    """Dados do inquilino logado + contratos DELE (só os dele)."""
    inquilino_id = _inquilino_sessao_id()
    if not inquilino_id:
        return jsonify({"erro": "Faça login primeiro"}), 401
    try:
        with get_conn() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                cur.execute("select id, nome, email, telefone from inquilinos where id=%s", (inquilino_id,))
                inquilino = cur.fetchone()
                if not inquilino:
                    return jsonify({"erro": "Inquilino não encontrado"}), 404
                cur.execute(
                    "select c.id, c.valor, c.inicio, c.fim, c.status, i.endereco as imovel_endereco "
                    "from contratos c left join imoveis i on i.id = c.imovel_id "
                    "where c.inquilino_id=%s order by c.criado_em desc",
                    (inquilino_id,),
                )
                contratos = cur.fetchall()
        return jsonify({"inquilino": inquilino, "contratos": contratos})
    except Exception as exc:  # noqa: BLE001
        logger.exception("erro: %s", exc); return jsonify({"erro": "Erro interno, tente novamente"}), 500


@app.post("/api/inquilino/me/senha")
def trocar_senha_inquilino():
    """Inquilino troca a senha inicial definida pelo proprietário."""
    inquilino_id = _inquilino_sessao_id()
    if not inquilino_id:
        return jsonify({"erro": "Faça login primeiro"}), 401
    dados = request.get_json(silent=True) or {}
    atual = dados.get("senha_atual") or ""
    nova = dados.get("senha_nova") or ""
    if len(nova) < 6:
        return jsonify({"erro": "A nova senha precisa de 6 ou mais caracteres"}), 400
    try:
        with get_conn() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                cur.execute("select senha_hash from inquilinos where id=%s", (inquilino_id,))
                row = cur.fetchone()
                if not row or not row.get("senha_hash") or not check_password_hash(row["senha_hash"], atual):
                    return jsonify({"erro": "Senha atual incorreta"}), 401
                cur.execute(
                    "update inquilinos set senha_hash=%s where id=%s",
                    (generate_password_hash(nova), inquilino_id),
                )
            conn.commit()
        return jsonify({"ok": True})
    except Exception as exc:  # noqa: BLE001
        logger.exception("erro: %s", exc); return jsonify({"erro": "Erro interno, tente novamente"}), 500


@app.get("/api/inquilino/<contrato_id>")
def area_inquilino(contrato_id):
    """Área do inquilino por link do contrato: só leitura do contrato e das cobranças."""
    try:
        with get_conn() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                cur.execute(
                    "select id, valor, inicio, fim, status, pdf_url, multa_atraso_pct from contratos where id=%s",
                    (contrato_id,),
                )
                contrato = cur.fetchone()
                if not contrato:
                    return jsonify({"erro": "Contrato não encontrado"}), 404
                cur.execute(
                    "select id, vencimento, valor, meio, txid, status, pago_em, "
                    "comprovante_hash, comprovante_nome "
                    "from pagamentos where contrato_id=%s order by vencimento",
                    (contrato_id,),
                )
                pagamentos = cur.fetchall()
                for pag in pagamentos:
                    pag.update(_valor_atualizado(
                        pag["valor"], pag["vencimento"], pag["status"],
                        contrato.get("multa_atraso_pct")))
        contrato.pop("multa_atraso_pct", None)
        # PDF assinado não é público: nesta área por link (sem login),
        # devolve link assinado temporário só deste contrato. Recarregar
        # a página gera um link novo quando o anterior expirar.
        nome_pdf = _nome_arquivo_de_url(contrato.get("pdf_url"))
        if nome_pdf:
            contrato["pdf_url"] = _link_download_assinado(nome_pdf)
        return jsonify({"contrato": contrato, "pagamentos": pagamentos})
    except Exception as exc:  # noqa: BLE001
        logger.exception("erro: %s", exc); return jsonify({"erro": "Erro interno, tente novamente"}), 500


def _pagamento_do_contrato(contrato_id, pagamento_id):
    """True se o pagamento pertence ao contrato (validação da área pública)."""
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "select contrato_id from pagamentos where id=%s", (pagamento_id,)
            )
            row = cur.fetchone()
    return bool(row) and str(row[0]) == str(contrato_id)


@app.get("/api/inquilino/<contrato_id>/pagamentos/<pagamento_id>/pix")
def pix_inquilino(contrato_id, pagamento_id):
    """Pix Copia e Cola para o inquilino, sem login (só do próprio contrato)."""
    if not _pagamento_do_contrato(contrato_id, pagamento_id):
        return jsonify({"erro": "Pagamento não encontrado"}), 404
    try:
        dados = _copia_e_cola_pagamento(pagamento_id)
        if not dados:
            return jsonify({"erro": "Pagamento sem Pix direto (sem txid)"}), 404
        return jsonify(dados)
    except Exception as exc:  # noqa: BLE001
        logger.exception("erro: %s", exc); return jsonify({"erro": "Erro interno, tente novamente"}), 500


@app.get("/api/inquilino/<contrato_id>/pagamentos/<pagamento_id>/pix/qr.png")
def pix_qr_inquilino(contrato_id, pagamento_id):
    """QR Code do Pix para o inquilino, sem login (só do próprio contrato)."""
    if not _pagamento_do_contrato(contrato_id, pagamento_id):
        return jsonify({"erro": "Pagamento não encontrado"}), 404
    try:
        dados = _copia_e_cola_pagamento(pagamento_id)
        if not dados:
            return jsonify({"erro": "Pagamento sem Pix direto (sem txid)"}), 404
        img = qrcode.make(dados["copia_e_cola"])
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        buf.seek(0)
        return send_file(buf, mimetype="image/png")
    except Exception as exc:  # noqa: BLE001
        logger.exception("erro: %s", exc); return jsonify({"erro": "Erro interno, tente novamente"}), 500


@app.post("/api/inquilino/<contrato_id>/pagamentos/<pagamento_id>/comprovante")
def comprovante_inquilino(contrato_id, pagamento_id):
    """Upload de comprovante pelo inquilino, sem login (só do próprio contrato)."""
    if not _pagamento_do_contrato(contrato_id, pagamento_id):
        return jsonify({"erro": "Pagamento não encontrado"}), 404
    return _enviar_comprovante(pagamento_id)


def _dados_recibo(pagamento_id):
    """Pagamento + contrato + proprietário + inquilino, para o recibo."""
    with get_conn() as conn:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute("select * from pagamentos where id=%s", (pagamento_id,))
            pagamento = cur.fetchone()
            if not pagamento:
                return None
            cur.execute("select * from contratos where id=%s", (pagamento["contrato_id"],))
            contrato = cur.fetchone() or {}
            cur.execute("select * from proprietarios where id=%s", (contrato.get("proprietario_id"),))
            proprietario = cur.fetchone() or {}
            cur.execute("select * from inquilinos where id=%s", (contrato.get("inquilino_id"),))
            inquilino = cur.fetchone() or {}
    return pagamento, contrato, proprietario, inquilino


@app.get("/api/inquilino/<contrato_id>/pagamentos/<pagamento_id>/recibo.pdf")
def recibo_inquilino(contrato_id, pagamento_id):
    """Recibo de quitação para o inquilino, sem login (só do próprio contrato e só pago)."""
    if not _pagamento_do_contrato(contrato_id, pagamento_id):
        return jsonify({"erro": "Pagamento não encontrado"}), 404
    try:
        dados = _dados_recibo(pagamento_id)
        if not dados or dados[0].get("status") != "pago":
            return jsonify({"erro": "Recibo disponível só após a confirmação do pagamento"}), 404
        pagamento, contrato, proprietario, inquilino = dados
        pdf = gerar_pdf_recibo(pagamento, contrato, proprietario, inquilino)
        return send_file(
            pdf, mimetype="application/pdf", as_attachment=True,
            download_name=f"recibo-{pagamento_id[:8]}.pdf",
        )
    except Exception as exc:  # noqa: BLE001
        logger.exception("erro: %s", exc); return jsonify({"erro": "Erro interno, tente novamente"}), 500


@app.get("/api/pagamentos/<pagamento_id>/recibo.pdf")
def recibo_proprietario(pagamento_id):
    """Recibo de quitação para o proprietário logado (só pago, com checagem de dono)."""
    dono = _dono_id()
    try:
        dados = _dados_recibo(pagamento_id)
        if not dados:
            return jsonify({"erro": "Pagamento não encontrado"}), 404
        pagamento, contrato, proprietario, inquilino = dados
        if dono and str(contrato.get("proprietario_id")) != str(dono):
            return _sem_acesso()
        if pagamento.get("status") != "pago":
            return jsonify({"erro": "Recibo disponível só após a confirmação do pagamento"}), 404
        pdf = gerar_pdf_recibo(pagamento, contrato, proprietario, inquilino)
        return send_file(
            pdf, mimetype="application/pdf", as_attachment=True,
            download_name=f"recibo-{pagamento_id[:8]}.pdf",
        )
    except Exception as exc:  # noqa: BLE001
        logger.exception("erro: %s", exc); return jsonify({"erro": "Erro interno, tente novamente"}), 500


def _tabela_existe(cur, tabela):
    cur.execute(
        "select 1 from information_schema.tables "
        "where table_schema='public' and table_name=%s", (tabela,))
    return cur.fetchone() is not None


def _processar_lembretes(cur, hoje=None):
    """Gera lembretes devidos (3 dias antes / vencimento / atraso).

    E-mail só sai com provedor configurado; sem provedor, entra na
    fila com link de WhatsApp pronto (aguardando o proprietário) ou
    sem_contato. Nunca finge envio. Chave única pagamento+tipo evita
    repetir. Devolve contadores; sem migração 008, avisa e não gera.
    """
    hoje = hoje or date.today()
    resultado = {"gerados": 0, "enviados_email": 0,
                 "aguardando_whatsapp": 0, "sem_contato": 0,
                 "erro_email": 0, "migracao_pendente": False,
                 "email_configurado": provedor_email() is not None}
    if not _tabela_existe(cur, "lembretes_cobranca"):
        resultado["migracao_pendente"] = True
        return resultado
    cur.execute(
        "select p.id, p.contrato_id, p.vencimento, p.valor, p.status, "
        "c.proprietario_id, c.inquilino_id, i.nome as inquilino_nome, "
        "i.email as inquilino_email, i.telefone as inquilino_telefone "
        "from pagamentos p join contratos c on c.id = p.contrato_id "
        "left join inquilinos i on i.id = c.inquilino_id "
        "where p.status in ('pendente','atrasado') "
        "and p.vencimento <= current_date + interval '3 days' "
        "order by p.vencimento asc limit 200")
    base_url = (os.environ.get("APP_BASE_URL") or "").strip().rstrip("/")
    for row in cur.fetchall():
        tipo = tipo_lembrete(row["vencimento"], row["status"], hoje=hoje)
        if not tipo:
            continue
        link_area = (f"{base_url}/inquilino.html?contrato={row['contrato_id']}"
                     if base_url else None)
        mensagem = mensagem_lembrete(
            tipo, row.get("inquilino_nome"), row["valor"],
            row["vencimento"], link_area)
        canal, status = decidir_canal(
            row.get("inquilino_email"), row.get("inquilino_telefone"))
        wa_url = link_whatsapp(row.get("inquilino_telefone"), mensagem)
        detalhe = None
        enviado_em_sql = "null"
        if status == "tentar_email":
            # E-mail usa template próprio (vencimento/atraso); a
            # mensagem curta acima continua sendo a do WhatsApp.
            if tipo == "atraso":
                template = templates_email.atraso_inquilino(
                    row.get("inquilino_nome"), row["valor"],
                    row["vencimento"], link_area=link_area)
            else:
                template = templates_email.vencimento_inquilino(
                    tipo, row.get("inquilino_nome"), row["valor"],
                    row["vencimento"], link_area=link_area)
            ok, detalhe = enviar_email(
                row.get("inquilino_email"), row.get("inquilino_nome"),
                template["assunto"], template["texto"])
            if ok:
                status = "enviado_email"
                enviado_em_sql = "now()"
            else:
                status = "erro_email"
                canal = "whatsapp" if wa_url else "email"
        cur.execute(
            "insert into lembretes_cobranca "
            "(pagamento_id, contrato_id, proprietario_id, inquilino_id, "
            " tipo, canal, status, mensagem, whatsapp_url, email_destino, "
            f" detalhe, enviado_em) values (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,{enviado_em_sql}) "
            "on conflict (pagamento_id, tipo) do nothing returning id",
            (row["id"], row["contrato_id"], row.get("proprietario_id"),
             row.get("inquilino_id"), tipo, canal, status, mensagem,
             wa_url, row.get("inquilino_email"), detalhe))
        if not cur.fetchone():
            continue  # já gerado antes: não repete nem registra de novo
        resultado["gerados"] += 1
        chave_contador = ("enviados_email" if status == "enviado_email"
                          else status)
        resultado[chave_contador] = resultado.get(chave_contador, 0) + 1
        if status == "enviado_email":
            descricao = (f"{rotulo_tipo(tipo)}: e-mail enviado ao inquilino "
                         f"({row.get('inquilino_email')}).")
        elif status == "aguardando_whatsapp":
            descricao = (f"{rotulo_tipo(tipo)} gerado e aguardando envio "
                         "pelo WhatsApp (link pronto no painel; e-mail "
                         "não configurado ou inquilino sem e-mail).")
        elif status == "erro_email":
            descricao = (f"{rotulo_tipo(tipo)}: e-mail falhou ({detalhe}); "
                         "link de WhatsApp pronto no painel."
                         if wa_url else
                         f"{rotulo_tipo(tipo)}: e-mail falhou ({detalhe}) "
                         "e não há telefone para WhatsApp.")
        else:
            descricao = (f"{rotulo_tipo(tipo)} gerado, mas o inquilino "
                         "não tem e-mail nem telefone cadastrados.")
        cur.execute(
            "insert into eventos_timeline (contrato_id, tipo, descricao, ator) "
            "values (%s, 'lembrete', %s, 'job')",
            (row["contrato_id"], descricao))
    return resultado


@app.post("/api/jobs/atualizar-atrasos")
@app.post("/api/jobs/lembretes")
def job_atualizar_atrasos():
    """Job diário: atraso + lembretes automáticos.

    1) pendente vencido vira atrasado (+ evento na timeline);
    2) gera lembretes 3 dias antes / no vencimento / em atraso:
       e-mail de verdade só com Brevo/Resend configurado; sem
       provedor, fila com link de WhatsApp pronto (sem fingir envio).
    Protegido por CRON_TOKEN quando definido (header X-Cron-Token).
    Agendamento sem custo novo: ver README (cron externo gratuito ou
    GitHub Actions chamando este endpoint 1x/dia).
    """
    token = os.environ.get("CRON_TOKEN", "").strip()
    if token and request.headers.get("X-Cron-Token") != token:
        return jsonify({"erro": "Token inválido"}), 401
    try:
        with get_conn() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                cur.execute(
                    "update pagamentos set status='atrasado' "
                    "where status='pendente' and vencimento < current_date "
                    "returning id, contrato_id, valor, vencimento"
                )
                vencidos = cur.fetchall()
                for row in vencidos:
                    cur.execute(
                        "insert into eventos_timeline (contrato_id, tipo, descricao, ator) "
                        "values (%s, 'atraso', %s, 'job')",
                        (
                            row["contrato_id"],
                            f"Cobrança em atraso: R$ {float(row['valor']):.2f} vencimento {row['vencimento']}",
                        ),
                    )
                lembretes = _processar_lembretes(cur)
            conn.commit()
        logger.info("job diario: %d atraso(s), %d lembrete(s)",
                    len(vencidos), lembretes["gerados"])
        return jsonify({"ok": True, "atualizados": len(vencidos),
                        "lembretes": lembretes})
    except Exception as exc:  # noqa: BLE001
        logger.exception("erro: %s", exc); return jsonify({"erro": "Erro interno, tente novamente"}), 500


@app.get("/api/lembretes")
def listar_lembretes():
    """Fila de lembretes do proprietário (WhatsApp pronto / e-mail)."""
    dono = _dono_id()
    if _inquilino_sessao_id() and not dono and not _logado_admin():
        return _sem_acesso()
    try:
        with get_conn() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                if not _tabela_existe(cur, "lembretes_cobranca"):
                    return jsonify({"lembretes": [], "migracao_pendente": True,
                                    "email_configurado": provedor_email() is not None})
                if dono:
                    cur.execute(
                        "select l.*, i.nome as inquilino from lembretes_cobranca l "
                        "left join inquilinos i on i.id = l.inquilino_id "
                        "where l.proprietario_id=%s "
                        "order by l.criado_em desc limit 50", (dono,))
                else:
                    cur.execute(
                        "select l.*, i.nome as inquilino from lembretes_cobranca l "
                        "left join inquilinos i on i.id = l.inquilino_id "
                        "order by l.criado_em desc limit 50")
                linhas = [_serializar_linha(r) for r in cur.fetchall()]
        return jsonify({"lembretes": linhas, "migracao_pendente": False,
                        "email_configurado": provedor_email() is not None})
    except Exception as exc:  # noqa: BLE001
        logger.exception("erro: %s", exc); return jsonify({"erro": "Erro interno, tente novamente"}), 500


@app.post("/api/webhooks/asaas")
def webhook_asaas():
    """Webhook Asaas (opcional, aluguel): marca pago quando recebido/confirmado.

    A mensalidade do proprietário NÃO usa Asaas: é Pix direto com
    confirmação manual do admin em /api/admin/assinaturas/.../confirmar.
    """
    token = os.environ.get("ASAAS_WEBHOOK_TOKEN", "").strip()
    if not token:
        return jsonify({"erro": "Webhook desativado: configure ASAAS_WEBHOOK_TOKEN"}), 401
    if request.headers.get("asaas-access-token") != token:
        return jsonify({"erro": "Token inválido"}), 401
    dados = request.get_json(silent=True) or {}
    evento = dados.get("event", "")
    pagamento_asaas = dados.get("payment", {}) or {}
    charge_id = pagamento_asaas.get("id")
    if evento not in ("PAYMENT_RECEIVED", "PAYMENT_CONFIRMED") or not charge_id:
        return jsonify({"ok": True, "ignorado": True})
    try:
        with get_conn() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                cur.execute(
                    "update pagamentos set status='pago', pago_em=now() "
                    "where asaas_charge_id=%s returning id, contrato_id, valor",
                    (charge_id,),
                )
                row = cur.fetchone()
                if row:
                    cur.execute(
                        "insert into eventos_timeline (contrato_id, tipo, descricao, ator) "
                        "values (%s, 'pagamento', %s, 'asaas-webhook')",
                        (
                            row["contrato_id"],
                            f"Pagamento confirmado pelo Asaas: R$ {float(row['valor']):.2f}",
                        ),
                    )
            conn.commit()
        return jsonify({"ok": True})
    except Exception as exc:  # noqa: BLE001
        logger.exception("erro: %s", exc); return jsonify({"erro": "Erro interno, tente novamente"}), 500


@app.get("/api/proprietarios")
def listar_proprietarios():
    dono = _dono_id()
    try:
        with get_conn() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                if dono:
                    cur.execute(
                        "select id, nome, email, telefone, chave_pix, cidade, "
                        "(senha_hash is not null) as tem_senha "
                        "from proprietarios where id=%s order by nome",
                        (dono,),
                    )
                else:
                    cur.execute(
                        "select id, nome, email, telefone, chave_pix, cidade, "
                        "(senha_hash is not null) as tem_senha "
                        "from proprietarios order by nome"
                    )
                return jsonify(cur.fetchall())
    except Exception as exc:  # noqa: BLE001
        logger.exception("erro: %s", exc); return jsonify({"erro": "Erro interno, tente novamente"}), 500


@app.post("/api/proprietarios")
def criar_proprietario():
    limitado = _limitar("cadastro", 10)
    if limitado:
        return limitado
    dados = request.get_json(silent=True) or {}
    nome = (dados.get("nome") or "").strip()
    # Login compara em minúsculas: salvar normalizado evita "não entra".
    email = (dados.get("email") or "").strip().lower()
    if not nome or not email:
        return jsonify({"erro": "Informe o nome e o e-mail do proprietário"}), 400
    if "@" not in email or " " in email:
        return jsonify({"erro": "E-mail inválido. Confira o e-mail do proprietário."}), 400
    senha = dados.get("senha") or ""
    confirmacao = dados.get("senha_confirmacao")
    if confirmacao is not None and senha != (confirmacao or ""):
        return jsonify({"erro": "As senhas não conferem. Digite a mesma senha nos dois campos."}), 400
    if senha and len(senha) < 6:
        return jsonify({"erro": "A senha precisa de 6 ou mais caracteres"}), 400
    # Senha em branco = não trocar (coalesce no upsert mantém a atual).
    senha_hash = generate_password_hash(senha) if senha else None
    dono = _dono_id()
    try:
        with get_conn() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                if dono:
                    # Conta própria só edita a si mesma: nunca define a
                    # senha (nem os dados) de outro proprietário pelo e-mail.
                    cur.execute(
                        "select id from proprietarios where lower(email)=%s", (email,))
                    existente = cur.fetchone()
                    if not existente or str(existente["id"]) != str(dono):
                        return jsonify({"erro": "Você só pode alterar o seu próprio cadastro de proprietário."}), 403
                # Cadastro antigo pode ter e-mail com maiúsculas: normaliza
                # para o upsert por e-mail atualizar a mesma conta.
                cur.execute(
                    "update proprietarios set email=%s where lower(email)=%s",
                    (email, email),
                )
                cur.execute(
                    "insert into proprietarios "
                    "(nome, email, telefone, cpf_cnpj, rg, estado_civil, profissao, endereco, chave_pix, cidade, senha_hash) "
                    "values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) "
                    "on conflict (email) do update set "
                    "nome=excluded.nome, telefone=excluded.telefone, cpf_cnpj=excluded.cpf_cnpj, "
                    "rg=excluded.rg, estado_civil=excluded.estado_civil, profissao=excluded.profissao, "
                    "endereco=excluded.endereco, chave_pix=excluded.chave_pix, cidade=excluded.cidade, "
                    "senha_hash=coalesce(excluded.senha_hash, proprietarios.senha_hash) "
                    "returning id",
                    (
                        nome,
                        email,
                        dados.get("telefone") or None,
                        dados.get("cpf_cnpj") or None,
                        dados.get("rg") or None,
                        dados.get("estado_civil") or None,
                        dados.get("profissao") or None,
                        dados.get("endereco") or None,
                        (dados.get("chave_pix") or "").strip() or None,
                        dados.get("cidade") or None,
                        senha_hash,
                    ),
                )
                proprietario = cur.fetchone()
                cur.execute(
                    "insert into eventos_timeline "
                    "(tipo, descricao, ator) values ('cadastro', %s, 'app')",
                    (f"Proprietário cadastrado: {nome}",),
                )
            conn.commit()
        mensagem = (
            "Proprietário salvo. Agora ele entra com esse e-mail e a senha definida."
            if senha else
            "Proprietário salvo. A senha anterior foi mantida (campo em branco não troca a senha)."
        )
        return jsonify({"ok": True, "id": str(proprietario["id"]),
                        "senha_definida": bool(senha), "mensagem": mensagem}), 201
    except Exception as exc:  # noqa: BLE001
        logger.exception("erro: %s", exc)
        if getattr(exc, "pgcode", None) in ("42703", "42P01"):
            return jsonify({"erro": "Falta rodar a migração do cadastro de proprietário no banco (senha_hash)."}), 500
        return jsonify({"erro": "Não foi possível salvar o proprietário. Tente novamente."}), 500


@app.get("/api/imoveis")
def listar_imoveis():
    dono = _dono_id()
    try:
        with get_conn() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                if dono:
                    cur.execute(
                        "select id, proprietario_id, endereco, cidade, uf, "
                        "valor_aluguel, quartos, vagas, disponivel, criado_em "
                        "from imoveis where proprietario_id=%s order by criado_em desc limit 50",
                        (dono,),
                    )
                else:
                    cur.execute(
                        "select id, proprietario_id, endereco, cidade, uf, "
                        "valor_aluguel, quartos, vagas, disponivel, criado_em "
                        "from imoveis order by criado_em desc limit 50"
                    )
                return jsonify(cur.fetchall())
    except Exception as exc:  # noqa: BLE001
        logger.exception("erro: %s", exc); return jsonify({"erro": "Erro interno, tente novamente"}), 500


@app.post("/api/imoveis")
def criar_imovel():
    dados = request.get_json(silent=True) or {}
    proprietario_id = _dono_id() or (dados.get("proprietario_id") or "").strip()
    endereco = (dados.get("endereco") or "").strip()
    valor = dados.get("valor_aluguel")
    if not proprietario_id or not endereco or valor in (None, ""):
        return jsonify({"erro": "Faltam proprietario_id, endereco ou valor_aluguel"}), 400
    try:
        valor = float(valor)
    except (TypeError, ValueError):
        return jsonify({"erro": "valor_aluguel precisa ser número"}), 400
    if valor <= 0:
        return jsonify({"erro": "valor_aluguel precisa ser maior que zero"}), 400

    fotos = dados.get("fotos_url") or []
    if isinstance(fotos, str):
        fotos = [f.strip() for f in fotos.splitlines() if f.strip()]
    try:
        fotos = validar_urls_fotos(fotos)
    except ValueError as exc:
        return jsonify({"erro": str(exc)}), 400

    try:
        with get_conn() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                bloqueio = _bloqueio_cadastro(cur, proprietario_id, "imovel")
                if bloqueio:
                    return bloqueio
                cur.execute(
                    "insert into imoveis "
                    "(proprietario_id, endereco, cidade, uf, valor_aluguel, "
                    " quartos, vagas, metragem_m2, comodos, matricula, inscricao_iptu, finalidade, fotos_url) "
                    "values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) returning id, criado_em",
                    (
                        proprietario_id,
                        endereco,
                        dados.get("cidade") or None,
                        (dados.get("uf") or "").upper() or None,
                        valor,
                        dados.get("quartos") or None,
                        dados.get("vagas") or None,
                        dados.get("metragem_m2") or None,
                        dados.get("comodos") or None,
                        dados.get("matricula") or None,
                        dados.get("inscricao_iptu") or None,
                        dados.get("finalidade") or "residencial",
                        fotos or None,
                    ),
                )
                imovel = cur.fetchone()
                cur.execute(
                    "insert into eventos_timeline "
                    "(imovel_id, tipo, descricao, ator) values (%s, 'cadastro', %s, 'app')",
                    (
                        imovel["id"],
                        f"Imóvel cadastrado: {endereco} — R$ {valor:.2f}",
                    ),
                )
            conn.commit()
        return jsonify({"ok": True, "id": str(imovel["id"])}), 201
    except Exception as exc:  # noqa: BLE001
        logger.exception("erro: %s", exc); return jsonify({"erro": "Erro interno, tente novamente"}), 500


@app.get("/api/inquilinos")
def listar_inquilinos():
    dono = _dono_id()
    try:
        with get_conn() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                if dono:
                    cur.execute(
                        "select id, nome, email, telefone, cpf, renda_mensal, "
                        "garantia_tipo, criado_em from inquilinos "
                        "where id in (select inquilino_id from contratos where proprietario_id=%s) "
                        "order by criado_em desc limit 50",
                        (dono,),
                    )
                else:
                    cur.execute(
                        "select id, nome, email, telefone, cpf, renda_mensal, "
                        "garantia_tipo, criado_em from inquilinos "
                        "order by criado_em desc limit 50"
                    )
                return jsonify(cur.fetchall())
    except Exception as exc:  # noqa: BLE001
        logger.exception("erro: %s", exc); return jsonify({"erro": "Erro interno, tente novamente"}), 500



def _texto_cadastro(dados, campo):
    """Texto opcional de cadastro: vazio/espaços viram None (não '' ).

    Importante para inquilinos.email: o índice único do login ignora
    NULL e '', mas normalizar aqui evita e-mail só com espaços e
    valores não-texto quebrando a rota com erro interno.
    """
    valor = dados.get(campo)
    if valor is None:
        return None
    if not isinstance(valor, str):
        raise ValueError(f"O campo {campo} precisa ser texto")
    return valor.strip() or None


def _erro_banco_cadastro_inquilino(exc):
    """Traduz erro do Postgres ao salvar inquilino para pt-BR acionável.

    Não devolve SQL nem dados de outro cadastro. O caso real mais
    provável é o índice único idx_inquilinos_email_login (migração
    005): cadastrar de novo com e-mail já usado caía no genérico
    "Erro interno, tente novamente".
    """
    pgcode = getattr(exc, "pgcode", None)
    diag = getattr(exc, "diag", None)
    constraint = (getattr(diag, "constraint_name", "") or "").lower()
    coluna = getattr(diag, "column_name", None)
    if pgcode == "23505":  # unique_violation
        if "email" in constraint:
            return ("Esse e-mail já está cadastrado para outro inquilino. "
                    "Use outro e-mail ou deixe o e-mail em branco."), 409
        return ("Já existe um inquilino com um dado repetido (e-mail ou documento). "
                "Confira os dados ou deixe o e-mail em branco."), 409
    if pgcode in ("42703", "42P01"):  # undefined_column / undefined_table
        detalhe = f" ({coluna})" if coluna else ""
        return (f"Falta uma migração no banco{detalhe}. Rode as migrações "
                "001 a 006 no SQL Editor do Neon e tente de novo."), 500
    if pgcode == "23502":  # not_null_violation
        return "Falta um campo obrigatório do inquilino. Confira o nome e tente de novo.", 400
    if pgcode == "22003":  # numeric_value_out_of_range
        return "A renda mensal está grande demais. Confira o valor e tente de novo.", 400
    if pgcode in ("22P02", "22007", "22008", "23514"):
        return "Algum dado do inquilino está inválido. Confira e-mail, CPF e renda e tente de novo.", 400
    return "Não foi possível salvar o inquilino agora. Tente novamente em instantes.", 500


@app.post("/api/inquilinos")
def criar_inquilino():
    limitado = _limitar("cadastro", 10)
    if limitado:
        return limitado
    dados = request.get_json(silent=True) or {}
    if not isinstance(dados, dict):
        return jsonify({"erro": "Dados do inquilino inválidos"}), 400
    try:
        nome = _texto_cadastro(dados, "nome")
        email = _texto_cadastro(dados, "email")
        telefone = _texto_cadastro(dados, "telefone")
        cpf = _texto_cadastro(dados, "cpf")
        rg = _texto_cadastro(dados, "rg")
        estado_civil = _texto_cadastro(dados, "estado_civil")
        profissao = _texto_cadastro(dados, "profissao")
        endereco = _texto_cadastro(dados, "endereco")
        garantia_tipo = _texto_cadastro(dados, "garantia_tipo")
        garantia_detalhe = _texto_cadastro(dados, "garantia_detalhe")
    except ValueError as exc:
        return jsonify({"erro": str(exc)}), 400
    if not nome:
        return jsonify({"erro": "Falta o nome do inquilino"}), 400
    if email and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
        return jsonify({"erro": "E-mail do inquilino inválido. Confira ou deixe em branco."}), 400
    if garantia_tipo and garantia_tipo not in (
            "fiador", "seguro_fianca", "caucao", "sem_garantia"):
        return jsonify({"erro": "Tipo de garantia inválido"}), 400
    renda = dados.get("renda_mensal")
    if renda not in (None, ""):
        try:
            renda = float(renda)
        except (TypeError, ValueError):
            return jsonify({"erro": "Renda mensal precisa ser número"}), 400
        if not math.isfinite(renda) or renda < 0 or renda > 9999999999.99:
            return jsonify({"erro": "Renda mensal inválida. Confira o valor e tente de novo."}), 400
    else:
        renda = None
    try:
        with get_conn() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                if email:
                    # Mesmo critério do índice único do login (lower(email)).
                    cur.execute(
                        "select id from inquilinos where lower(email)=lower(%s) limit 1",
                        (email,),
                    )
                    if cur.fetchone():
                        return jsonify({"erro": "Esse e-mail já está cadastrado para outro "
                                                "inquilino. Use outro e-mail ou deixe o "
                                                "e-mail em branco."}), 409
                cur.execute(
                    "insert into inquilinos "
                    "(nome, email, telefone, cpf, rg, estado_civil, profissao, endereco, renda_mensal, "
                    " garantia_tipo, garantia_detalhe) "
                    "values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) returning id, criado_em",
                    (nome, email, telefone, cpf, rg, estado_civil, profissao,
                     endereco, renda, garantia_tipo, garantia_detalhe),
                )
                inquilino = cur.fetchone()
                cur.execute(
                    "insert into eventos_timeline "
                    "(tipo, descricao, ator) values ('cadastro', %s, 'app')",
                    (f"Inquilino cadastrado: {nome}",),
                )
            conn.commit()
        return jsonify({"ok": True, "id": str(inquilino["id"])}), 201
    except Exception as exc:  # noqa: BLE001
        logger.exception("erro ao salvar inquilino: %s", exc)
        mensagem, status = _erro_banco_cadastro_inquilino(exc)
        return jsonify({"erro": mensagem}), status

@app.get("/api/contratos")
def listar_contratos():
    dono = _dono_id()
    try:
        with get_conn() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                if dono:
                    cur.execute(
                        "select * from contratos where proprietario_id=%s order by criado_em desc limit 50",
                        (dono,),
                    )
                else:
                    cur.execute(
                        "select * from contratos order by criado_em desc limit 50"
                    )
                return jsonify(cur.fetchall())
    except Exception as exc:  # noqa: BLE001
        logger.exception("erro: %s", exc); return jsonify({"erro": "Erro interno, tente novamente"}), 500


@app.post("/api/contratos")
def criar_contrato():
    dados = request.get_json(silent=True) or {}
    imovel_id = (dados.get("imovel_id") or "").strip()
    inquilino_id = (dados.get("inquilino_id") or "").strip()
    proprietario_id = _dono_id() or (dados.get("proprietario_id") or "").strip()
    valor = dados.get("valor")
    inicio = (dados.get("inicio") or "").strip()
    fim = (dados.get("fim") or "").strip()
    if not imovel_id or not inquilino_id or not proprietario_id:
        return jsonify({"erro": "Faltam imovel_id, inquilino_id ou proprietario_id"}), 400
    if valor in (None, "") or not inicio or not fim:
        return jsonify({"erro": "Faltam valor, inicio ou fim"}), 400
    try:
        valor = float(valor)
    except (TypeError, ValueError):
        return jsonify({"erro": "valor precisa ser número"}), 400
    if valor <= 0:
        return jsonify({"erro": "valor precisa ser maior que zero"}), 400
    if fim <= inicio:
        return jsonify({"erro": "A data de fim precisa ser depois do início"}), 400
    multa = dados.get("multa_pct")
    if multa not in (None, ""):
        try:
            multa = float(multa)
        except (TypeError, ValueError):
            return jsonify({"erro": "multa_pct precisa ser número"}), 400
    else:
        multa = None
    try:
        with get_conn() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                bloqueio = _bloqueio_cadastro(cur, proprietario_id, "contrato")
                if bloqueio:
                    return bloqueio
                cur.execute(
                    "insert into contratos "
                    "(imovel_id, inquilino_id, proprietario_id, valor, inicio, "
                    " fim, multa_pct, multa_atraso_pct, dia_vencimento, indice_reajuste, despesas, "
                    " fiador_nome, fiador_cpf, fiador_rg, reajuste_regra) "
                    "values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) returning id, criado_em",
                    (
                        imovel_id,
                        inquilino_id,
                        proprietario_id,
                        valor,
                        inicio,
                        fim,
                        multa,
                        dados.get("multa_atraso_pct") or 2,
                        dados.get("dia_vencimento") or 10,
                        dados.get("indice_reajuste") or "IPCA",
                        dados.get("despesas") or None,
                        dados.get("fiador_nome") or None,
                        dados.get("fiador_cpf") or None,
                        dados.get("fiador_rg") or None,
                        dados.get("reajuste_regra") or None,
                    ),
                )
                contrato = cur.fetchone()
                cur.execute(
                    "insert into eventos_timeline "
                    "(contrato_id, tipo, descricao, ator) "
                    "values (%s, 'cadastro', %s, 'app')",
                    (
                        contrato["id"],
                        f"Contrato criado: R$ {valor:.2f} de {inicio} a {fim}",
                    ),
                )
            conn.commit()
        return jsonify({"ok": True, "id": str(contrato["id"])}), 201
    except Exception as exc:  # noqa: BLE001
        logger.exception("erro: %s", exc); return jsonify({"erro": "Erro interno, tente novamente"}), 500


def _tabela_analise_existe(cur):
    cur.execute(
        "select 1 from information_schema.tables "
        "where table_schema='public' and table_name='analises_inquilino'")
    return cur.fetchone() is not None


def _contrato_para_analise(cur, contrato_id, dono):
    """Contrato + inquilino, com checagem de dono. (contrato, inquilino, erro)"""
    # Análise é interna do proprietário: sessão de inquilino nunca acessa.
    if _inquilino_sessao_id() and not _dono_id() and not _logado_admin():
        return None, None, _sem_acesso()
    cur.execute("select * from contratos where id=%s", (contrato_id,))
    contrato = cur.fetchone()
    if not contrato:
        return None, None, (jsonify({"erro": "Contrato não encontrado"}), 404)
    if dono and str(contrato["proprietario_id"]) != str(dono):
        return None, None, _sem_acesso()
    cur.execute("select * from inquilinos where id=%s", (contrato["inquilino_id"],))
    return contrato, (cur.fetchone() or {}), None


@app.get("/api/contratos/<contrato_id>/analise-inquilino")
def obter_analise_inquilino(contrato_id):
    """Análise interna do inquilino (só proprietário/admin do contrato).

    Sem consulta paga e sem score: devolve o que foi registrado e o
    resumo em linguagem clara. Inquilino não vê análise nem decisão.
    """
    dono = _dono_id()
    try:
        with get_conn() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                contrato, inquilino, erro = _contrato_para_analise(cur, contrato_id, dono)
                if erro:
                    return erro
                analise = None
                migracao_pendente = not _tabela_analise_existe(cur)
                if not migracao_pendente:
                    cur.execute(
                        "select * from analises_inquilino where contrato_id=%s",
                        (contrato_id,))
                    linha = cur.fetchone()
                    analise = _serializar_linha(linha) if linha else None
                base = analise or {
                    "renda_mensal": float(inquilino["renda_mensal"])
                    if inquilino.get("renda_mensal") is not None else None,
                    "profissao": inquilino.get("profissao"),
                    "garantia_tipo": inquilino.get("garantia_tipo"),
                }
                return jsonify({
                    "contrato": {"id": str(contrato["id"]),
                                 "valor": float(contrato["valor"]),
                                 "status": contrato.get("status")},
                    "inquilino": {"id": str(inquilino.get("id") or contrato["inquilino_id"]),
                                  "nome": inquilino.get("nome"),
                                  "renda_mensal": base.get("renda_mensal"),
                                  "profissao": inquilino.get("profissao"),
                                  "garantia_tipo": inquilino.get("garantia_tipo"),
                                  "garantia_detalhe": inquilino.get("garantia_detalhe")},
                    "analise": analise,
                    "resumo": resumo_risco(base, contrato["valor"]),
                    "migracao_pendente": migracao_pendente,
                })
    except Exception as exc:  # noqa: BLE001
        logger.exception("erro: %s", exc)
        return jsonify({"erro": "Erro interno, tente novamente"}), 500


@app.post("/api/contratos/<contrato_id>/analise-inquilino")
def salvar_analise_inquilino(contrato_id):
    """Salva/atualiza a análise e, havendo decisão, registra na timeline.

    Restrição informada não bloqueia nada: quem decide é o proprietário
    (aceitar / aceitar com caução maior / recusar).
    """
    dono = _dono_id()
    try:
        dados = normalizar_analise(request.get_json(silent=True) or {})
    except ValueError as exc:
        return jsonify({"erro": str(exc)}), 400
    try:
        with get_conn() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                contrato, inquilino, erro = _contrato_para_analise(cur, contrato_id, dono)
                if erro:
                    return erro
                if not _tabela_analise_existe(cur):
                    return jsonify({"erro": "Falta a migração 007 no banco. Rode "
                                            "migrations/007-analise-inquilino.sql no "
                                            "SQL Editor do Neon e tente de novo."}), 500
                cur.execute(
                    "insert into analises_inquilino "
                    "(contrato_id, proprietario_id, inquilino_id, autorizacao_consulta, "
                    " autorizacao_em, renda_mensal, profissao, garantia_tipo, caucao_valor, "
                    " referencias, documentos_recebidos, consulta_resultado, consulta_data, "
                    " consulta_observacao, decisao, decisao_em, decisao_observacao) "
                    "values (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,"
                    " case when %s is null then null else now() end,%s) "
                    "on conflict (contrato_id) do update set "
                    "autorizacao_consulta=excluded.autorizacao_consulta, "
                    "autorizacao_em=excluded.autorizacao_em, "
                    "renda_mensal=excluded.renda_mensal, profissao=excluded.profissao, "
                    "garantia_tipo=excluded.garantia_tipo, caucao_valor=excluded.caucao_valor, "
                    "referencias=excluded.referencias, "
                    "documentos_recebidos=excluded.documentos_recebidos, "
                    "consulta_resultado=excluded.consulta_resultado, "
                    "consulta_data=excluded.consulta_data, "
                    "consulta_observacao=excluded.consulta_observacao, "
                    "decisao=excluded.decisao, "
                    "decisao_em=case when excluded.decisao is null then null "
                    "when analises_inquilino.decisao is distinct from excluded.decisao "
                    "then now() else analises_inquilino.decisao_em end, "
                    "decisao_observacao=excluded.decisao_observacao, atualizado_em=now() "
                    "returning *",
                    (contrato_id, contrato["proprietario_id"], contrato["inquilino_id"],
                     dados["autorizacao_consulta"], dados["autorizacao_em"],
                     dados["renda_mensal"], dados["profissao"], dados["garantia_tipo"],
                     dados["caucao_valor"], dados["referencias"],
                     dados["documentos_recebidos"], dados["consulta_resultado"],
                     dados["consulta_data"], dados["consulta_observacao"],
                     dados["decisao"], dados["decisao"], dados["decisao_observacao"]),
                )
                analise = _serializar_linha(cur.fetchone())
                if dados["decisao"]:
                    descricao = ("Análise do inquilino — decisão do proprietário: "
                                 + DECISAO_ROTULOS[dados["decisao"]])
                    if dados["decisao"] == "aceitar_caucao_maior":
                        descricao += f" (caução de R$ {dados['caucao_valor']:.2f})"
                    if dados["consulta_resultado"] == "com_restricao":
                        descricao += "; consulta externa informou restrição"
                    cur.execute(
                        "insert into eventos_timeline (contrato_id, tipo, descricao, ator) "
                        "values (%s, 'analise_inquilino', %s, 'proprietario')",
                        (contrato_id, descricao))
            conn.commit()
        return jsonify({"ok": True, "analise": analise,
                        "resumo": resumo_risco(dados, contrato["valor"])})
    except Exception as exc:  # noqa: BLE001
        logger.exception("erro: %s", exc)
        return jsonify({"erro": "Erro interno, tente novamente"}), 500


@app.get("/api/pagamentos")
def listar_pagamentos():
    dono = _dono_id()
    try:
        with get_conn() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                if dono:
                    cur.execute(
                        "select p.id, p.contrato_id, p.vencimento, p.valor, p.meio, "
                        "p.asaas_charge_id, p.txid, p.comprovante_hash, p.comprovante_nome, "
                        "p.status, p.pago_em, p.criado_em, i.telefone as telefone_inquilino "
                        "from pagamentos p "
                        "join contratos c on c.id = p.contrato_id "
                        "left join inquilinos i on i.id = c.inquilino_id "
                        "where c.proprietario_id=%s order by p.vencimento asc limit 100",
                        (dono,),
                    )
                else:
                    cur.execute(
                        "select p.id, p.contrato_id, p.vencimento, p.valor, p.meio, "
                        "p.asaas_charge_id, p.txid, p.comprovante_hash, p.comprovante_nome, "
                        "p.status, p.pago_em, p.criado_em, i.telefone as telefone_inquilino "
                        "from pagamentos p "
                        "left join contratos c on c.id = p.contrato_id "
                        "left join inquilinos i on i.id = c.inquilino_id "
                        "order by p.vencimento asc limit 100"
                    )
                return jsonify(cur.fetchall())
    except Exception as exc:  # noqa: BLE001
        logger.exception("erro: %s", exc); return jsonify({"erro": "Erro interno, tente novamente"}), 500


@app.post("/api/pagamentos")
def criar_pagamento():
    dados = request.get_json(silent=True) or {}
    contrato_id = (dados.get("contrato_id") or "").strip()
    vencimento = (dados.get("vencimento") or "").strip()
    valor = dados.get("valor")
    if not contrato_id or not vencimento or valor in (None, ""):
        return jsonify({"erro": "Faltam contrato_id, vencimento ou valor"}), 400
    try:
        valor = float(valor)
    except (TypeError, ValueError):
        return jsonify({"erro": "valor precisa ser número"}), 400
    if valor <= 0:
        return jsonify({"erro": "valor precisa ser maior que zero"}), 400
    meio = (dados.get("meio") or "pix").lower()
    try:
        with get_conn() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                cur.execute(
                    "insert into pagamentos "
                    "(contrato_id, vencimento, valor, meio) "
                    "values (%s, %s, %s, %s) returning id, criado_em",
                    (contrato_id, vencimento, valor, meio),
                )
                pagamento = cur.fetchone()
                cur.execute(
                    "select * from contratos where id=%s", (contrato_id,)
                )
                contrato = cur.fetchone()
                inquilino = {}
                proprietario = {}
                imovel = {}
                if contrato:
                    cur.execute(
                        "select * from inquilinos where id=%s",
                        (contrato["inquilino_id"],),
                    )
                    inquilino = cur.fetchone() or {}
                    cur.execute(
                        "select * from proprietarios where id=%s",
                        (contrato["proprietario_id"],),
                    )
                    proprietario = cur.fetchone() or {}
                    cur.execute(
                        "select * from imoveis where id=%s",
                        (contrato["imovel_id"],),
                    )
                    imovel = cur.fetchone() or {}
            conn.commit()

        # Pix direto (prioridade do MVP): chave Pix do proprietário,
        # BR Code gerado no backend, dinheiro direto para ele.
        pix_direto = None
        chave_pix = (proprietario.get("chave_pix") or "").strip()
        if meio == "pix" and chave_pix:
            txid = gerar_txid(str(pagamento["id"]), vencimento)
            cidade = proprietario.get("cidade") or imovel.get("cidade") or "Joao Pessoa"
            copia_e_cola = gerar_copia_e_cola(
                chave_pix, proprietario.get("nome"), cidade, valor, txid
            )
            pix_direto = {"txid": txid, "copia_e_cola": copia_e_cola}
            with get_conn() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        "update pagamentos set txid=%s where id=%s",
                        (txid, pagamento["id"]),
                    )
                    cur.execute(
                        "insert into eventos_timeline "
                        "(contrato_id, tipo, descricao, ator) "
                        "values (%s, 'pagamento', %s, 'app')",
                        (
                            contrato_id,
                            f"Pix direto gerado (txid {txid}): R$ {valor:.2f} para a chave Pix do proprietário",
                        ),
                    )
                conn.commit()
            return jsonify(
                {"ok": True, "id": str(pagamento["id"]), "pix_direto": pix_direto, "asaas": None}
            ), 201

        # Asaas sandbox (opcional): só quando a chave de teste está no .env local.
        asaas = None
        if os.environ.get("ASAAS_API_KEY", "").strip():
            customer_id = criar_cliente(inquilino)
            cobranca = criar_cobranca(
                customer_id,
                valor,
                vencimento,
                meio,
                f"Aluguel Seguro — contrato {contrato_id[:8]}",
            )
            pix = {}
            if meio == "pix":
                pix = buscar_pix_qrcode(cobranca["id"])
            asaas = {
                "id": cobranca["id"],
                "invoiceUrl": cobranca.get("invoiceUrl"),
                "bankSlipUrl": cobranca.get("bankSlipUrl"),
                "pix_payload": pix.get("payload"),
            }
            with get_conn() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        "update pagamentos set asaas_charge_id=%s where id=%s",
                        (cobranca["id"], pagamento["id"]),
                    )
                    cur.execute(
                        "insert into eventos_timeline "
                        "(contrato_id, tipo, descricao, ator) "
                        "values (%s, 'pagamento', %s, 'app')",
                        (
                            contrato_id,
                            f"Cobrança Asaas (sandbox) criada: {cobranca['id']} — R$ {valor:.2f} vencimento {vencimento}",
                        ),
                    )
                conn.commit()
        else:
            with get_conn() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        "insert into eventos_timeline "
                        "(contrato_id, tipo, descricao, ator) "
                        "values (%s, 'cadastro', %s, 'app')",
                        (
                            contrato_id,
                            f"Cobrança criada (sem Asaas — sem chave no .env): R$ {valor:.2f} vencimento {vencimento}",
                        ),
                    )
                conn.commit()
        resposta = {"ok": True, "id": str(pagamento["id"]), "asaas": asaas}
        return jsonify(resposta), 201
    except Exception as exc:  # noqa: BLE001
        logger.exception("erro: %s", exc); return jsonify({"erro": "Erro interno, tente novamente"}), 500


@app.post("/api/pagamentos/<pagamento_id>/pagar")
def pagar_pagamento(pagamento_id):
    dono = _dono_id()
    try:
        with get_conn() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                # Checagem de dono antes do update: o pagamento é do contrato do dono?
                cur.execute(
                    "select c.proprietario_id from pagamentos p "
                    "join contratos c on c.id = p.contrato_id where p.id=%s",
                    (pagamento_id,),
                )
                dono_pag = cur.fetchone()
                if not dono_pag:
                    return jsonify({"erro": "Pagamento não encontrado"}), 404
                if dono and str(dono_pag["proprietario_id"]) != str(dono):
                    return _sem_acesso()
                cur.execute(
                    "select p.valor, p.vencimento, p.status, c.multa_atraso_pct from pagamentos p "
                    "join contratos c on c.id = p.contrato_id where p.id=%s",
                    (pagamento_id,),
                )
                antes = cur.fetchone()
                calc = _valor_atualizado(
                    float(antes["valor"]) if antes and "valor" in antes else 0,
                    antes["vencimento"] if antes else None,
                    antes["status"] if antes else "pendente",
                    antes["multa_atraso_pct"] if antes else None) if antes else None
                # O valor original vem do update; o cálculo usa o vencimento/status de antes.
                cur.execute(
                    "update pagamentos set status='pago', pago_em=now() "
                    "where id=%s returning id, contrato_id, valor",
                    (pagamento_id,),
                )
                row = cur.fetchone()
                if not row:
                    return jsonify({"erro": "Pagamento não encontrado"}), 404
                descricao = f"Pagamento confirmado pelo proprietário: R$ {float(row['valor']):.2f}"
                if calc and calc["dias_atraso"] > 0:
                    descricao += (f" (principal R$ {calc['valor_original']:.2f} + multa "
                                  f"R$ {calc['multa']:.2f} + juros R$ {calc['juros']:.2f} "
                                  f"por {calc['dias_atraso']} dia(s) = R$ {calc['valor_atualizado']:.2f})")
                cur.execute(
                    "insert into eventos_timeline "
                    "(contrato_id, tipo, descricao, ator) "
                    "values (%s, 'pagamento', %s, 'app')",
                    (row["contrato_id"], descricao),
                )
            conn.commit()
        return jsonify({"ok": True, "id": str(row["id"])})
    except Exception as exc:  # noqa: BLE001
        logger.exception("erro: %s", exc); return jsonify({"erro": "Erro interno, tente novamente"}), 500


def _copia_e_cola_pagamento(pagamento_id):
    """Regera o Copia e Cola de um pagamento com Pix direto."""
    with get_conn() as conn:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(
                "select p.*, c.proprietario_id, c.imovel_id, c.multa_atraso_pct "
                "from pagamentos p "
                "join contratos c on c.id=p.contrato_id where p.id=%s",
                (pagamento_id,),
            )
            pagamento = cur.fetchone()
            if not pagamento or not pagamento.get("txid"):
                return None
            cur.execute(
                "select * from proprietarios where id=%s",
                (pagamento["proprietario_id"],),
            )
            proprietario = cur.fetchone() or {}
            cur.execute(
                "select cidade from imoveis where id=%s",
                (pagamento["imovel_id"],),
            )
            imovel = cur.fetchone() or {}
    cidade = proprietario.get("cidade") or imovel.get("cidade") or "Joao Pessoa"
    calc = _valor_atualizado(
        pagamento["valor"], pagamento["vencimento"], pagamento["status"],
        pagamento.get("multa_atraso_pct"))
    dados = {
        "txid": pagamento["txid"],
        "copia_e_cola": gerar_copia_e_cola(
            proprietario.get("chave_pix"),
            proprietario.get("nome"),
            cidade,
            calc["valor_atualizado"],
            pagamento["txid"],
        ),
    }
    dados.update(calc)
    return dados


@app.get("/api/pagamentos/<pagamento_id>/pix")
def pix_pagamento(pagamento_id):
    try:
        dados = _copia_e_cola_pagamento(pagamento_id)
        if not dados:
            return jsonify({"erro": "Pagamento sem Pix direto (sem txid)"}), 404
        return jsonify(dados)
    except Exception as exc:  # noqa: BLE001
        logger.exception("erro: %s", exc); return jsonify({"erro": "Erro interno, tente novamente"}), 500


@app.get("/api/pagamentos/<pagamento_id>/pix/qr.png")
def pix_qr_pagamento(pagamento_id):
    try:
        dados = _copia_e_cola_pagamento(pagamento_id)
        if not dados:
            return jsonify({"erro": "Pagamento sem Pix direto (sem txid)"}), 404
        img = qrcode.make(dados["copia_e_cola"])
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        buf.seek(0)
        return send_file(buf, mimetype="image/png")
    except Exception as exc:  # noqa: BLE001
        logger.exception("erro: %s", exc); return jsonify({"erro": "Erro interno, tente novamente"}), 500


def _vencimento_proximo_mes(dia_vencimento):
    """Vencimento no próximo mês, no dia_vencimento do contrato.

    Se o dia não existir naquele mês (ex.: dia 31 em fevereiro), usa o
    último dia do mês.
    """
    hoje = date.today()
    ano = hoje.year + (1 if hoje.month == 12 else 0)
    mes = 1 if hoje.month == 12 else hoje.month + 1
    try:
        dia = int(dia_vencimento or 10)
    except (TypeError, ValueError):
        dia = 10
    dia = max(1, min(dia, calendar.monthrange(ano, mes)[1]))
    return date(ano, mes, dia)


@app.post("/api/pagamentos/gerar-mensais")
def gerar_mensais():
    """Cria a cobrança do próximo mês só para contratos assinados sem cobrança naquele mês."""
    dono = _dono_id()
    try:
        with get_conn() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                if dono:
                    cur.execute(
                        "select id, proprietario_id, valor, dia_vencimento from contratos "
                        "where status='assinado' and proprietario_id=%s",
                        (dono,),
                    )
                else:
                    cur.execute(
                        "select id, proprietario_id, valor, dia_vencimento from contratos "
                        "where status='assinado'"
                    )
                contratos = cur.fetchall()
                criadas = []
                for contrato in contratos:
                    vencimento = _vencimento_proximo_mes(contrato.get("dia_vencimento"))
                    # Lock por contrato+mês: dois cliques/aberturas ao
                    # mesmo tempo não duplicam a cobrança (idempotente
                    # mesmo sem unique no banco).
                    cur.execute(
                        "select pg_advisory_xact_lock(hashtext(%s))",
                        (f"cobranca-mes:{contrato['id']}:"
                         f"{vencimento.year}-{vencimento.month:02d}",),
                    )
                    cur.execute(
                        "select 1 from pagamentos where contrato_id=%s "
                        "and date_trunc('month', vencimento) = date_trunc('month', current_date + interval '1 month')",
                        (contrato["id"],),
                    )
                    if cur.fetchone():
                        continue
                    cur.execute(
                        "insert into pagamentos (contrato_id, vencimento, valor, meio) "
                        "values (%s, %s, %s, 'pix') returning id",
                        (contrato["id"], vencimento, contrato["valor"]),
                    )
                    pagamento = cur.fetchone()
                    criadas.append(str(pagamento["id"]))
                    # Pix direto: gera o txid já na criação mensal.
                    cur.execute(
                        "select chave_pix from proprietarios where id=%s",
                        (contrato["proprietario_id"],),
                    )
                    prop = cur.fetchone() or {}
                    if prop.get("chave_pix"):
                        cur.execute(
                            "select vencimento from pagamentos where id=%s",
                            (pagamento["id"],),
                        )
                        venc = cur.fetchone()["vencimento"]
                        txid = gerar_txid(str(pagamento["id"]), str(venc))
                        cur.execute(
                            "update pagamentos set txid=%s where id=%s",
                            (txid, pagamento["id"]),
                        )
                    cur.execute(
                        "insert into eventos_timeline (contrato_id, tipo, descricao, ator) "
                        "values (%s, 'pagamento', %s, 'app')",
                        (
                            contrato["id"],
                            "Cobrança mensal do próximo mês criada",
                        ),
                    )
            conn.commit()
        return jsonify({"ok": True, "criadas": criadas, "total": len(criadas)})
    except Exception as exc:  # noqa: BLE001
        logger.exception("erro: %s", exc); return jsonify({"erro": "Erro interno, tente novamente"}), 500


@app.post("/api/pagamentos/<pagamento_id>/comprovante")
def enviar_comprovante(pagamento_id):
    """Comprovante pelo proprietário logado (só do contrato dele)."""
    return _enviar_comprovante(pagamento_id, exigir_dono=True)


def _enviar_comprovante(pagamento_id, exigir_dono=False):
    """Upload de comprovante (proprietário dono ou inquilino do contrato).

    Extensão + magic bytes validados, nome aleatório, hash SHA-256
    guardado. Quando quem envia é o inquilino, o proprietário recebe
    e-mail de aviso (só com Brevo/Resend configurado; sem provedor,
    ``email_proprietario_enviado`` volta false, sem fingir).
    """
    arquivo = request.files.get("comprovante")
    if not arquivo or not arquivo.filename:
        return jsonify({"erro": "Envie o arquivo do comprovante"}), 400
    try:
        conteudo = arquivo.read()
        extensao, tipo = validar_upload(
            arquivo.filename, conteudo, {"pdf", "jpg", "png"})
    except ValueError as exc:
        return jsonify({"erro": str(exc)}), 400
    dono = _dono_id()
    try:
        hash_comprovante = hashlib.sha256(conteudo).hexdigest()
        nome_seguro = gerar_nome_arquivo("comprovante", extensao)
        with get_conn() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                cur.execute(
                    "select p.id, p.contrato_id, p.valor, p.vencimento, "
                    "c.proprietario_id, pr.nome as proprietario_nome, "
                    "pr.email as proprietario_email, "
                    "i.nome as inquilino_nome "
                    "from pagamentos p join contratos c on c.id = p.contrato_id "
                    "left join proprietarios pr on pr.id = c.proprietario_id "
                    "left join inquilinos i on i.id = c.inquilino_id "
                    "where p.id=%s",
                    (pagamento_id,),
                )
                row = cur.fetchone()
                if not row:
                    return jsonify({"erro": "Pagamento não encontrado"}), 404
                if exigir_dono and dono and \
                        str(row["proprietario_id"]) != str(dono):
                    return _sem_acesso()
                salvar_arquivo(nome_seguro, conteudo, tipo)
                cur.execute(
                    "update pagamentos set comprovante_hash=%s, comprovante_nome=%s "
                    "where id=%s",
                    (hash_comprovante, nome_seguro, pagamento_id),
                )
                cur.execute(
                    "insert into eventos_timeline "
                    "(contrato_id, tipo, descricao, ator) "
                    "values (%s, 'pagamento', %s, 'app')",
                    (
                        row["contrato_id"],
                        f"Comprovante enviado (SHA-256 {hash_comprovante[:16]}...): R$ {float(row['valor']):.2f} — aguardando confirmação do proprietário",
                    ),
                )
            conn.commit()
        email_enviado = False
        # Avisa o proprietário só quando quem enviou não foi ele/admin.
        if not exigir_dono and not _logado_admin():
            email_enviado = _enviar_email_sistema(
                "comprovante_recebido",
                row.get("proprietario_email"),
                row.get("proprietario_nome"),
                templates_email.comprovante_recebido_proprietario(
                    row.get("proprietario_nome"),
                    row.get("inquilino_nome"), row["valor"],
                    row["vencimento"],
                    link_painel=_link_app("/pagamentos.html")))
        return jsonify({"ok": True, "hash": hash_comprovante,
                        "email_proprietario_enviado": email_enviado})
    except Exception as exc:  # noqa: BLE001
        logger.exception("erro: %s", exc); return jsonify({"erro": "Erro interno, tente novamente"}), 500


@app.get("/api/timeline")
def listar_timeline():
    dono = _dono_id()
    try:
        with get_conn() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                if dono:
                    cur.execute(
                        "select id, tipo, descricao, ator, criado_em "
                        "from eventos_timeline "
                        "where contrato_id in (select id from contratos where proprietario_id=%s) "
                        "or imovel_id in (select id from imoveis where proprietario_id=%s) "
                        "or (contrato_id is null and imovel_id is null) "
                        "order by criado_em desc limit 50",
                        (dono, dono),
                    )
                else:
                    cur.execute(
                        "select id, tipo, descricao, ator, criado_em "
                        "from eventos_timeline order by criado_em desc limit 50"
                    )
                return jsonify(cur.fetchall())
    except Exception as exc:  # noqa: BLE001
        logger.exception("erro: %s", exc); return jsonify({"erro": "Erro interno, tente novamente"}), 500


@app.get("/api/vistorias")
def listar_vistorias():
    dono = _dono_id()
    try:
        with get_conn() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                if dono:
                    cur.execute(
                        "select v.id, v.contrato_id, v.tipo, v.fotos_url, v.observacoes, "
                        "v.realizada_em, v.criada_em from vistorias v "
                        "join contratos c on c.id = v.contrato_id "
                        "where c.proprietario_id=%s order by v.criada_em desc limit 50",
                        (dono,),
                    )
                else:
                    cur.execute(
                        "select id, contrato_id, tipo, fotos_url, observacoes, "
                        "realizada_em, criada_em from vistorias "
                        "order by criada_em desc limit 50"
                    )
                vistorias = cur.fetchall()
                # Foto antiga com URL pública do R2 volta para a rota
                # autenticada /uploads/...; URL externa colada fica.
                for vistoria in vistorias:
                    if vistoria.get("fotos_url"):
                        vistoria["fotos_url"] = [
                            _referencia_interna_arquivo(u)
                            for u in vistoria["fotos_url"]]
                return jsonify(vistorias)
    except Exception as exc:  # noqa: BLE001
        logger.exception("erro: %s", exc); return jsonify({"erro": "Erro interno, tente novamente"}), 500


@app.post("/api/vistorias")
def criar_vistoria():
    dados = request.get_json(silent=True) or {}
    contrato_id = (dados.get("contrato_id") or "").strip()
    tipo = (dados.get("tipo") or "").strip()
    if not contrato_id or tipo not in ("entrada", "saida"):
        return jsonify({"erro": "Faltam contrato_id ou tipo entrada/saida"}), 400
    fotos = dados.get("fotos_url") or []
    if isinstance(fotos, str):
        fotos = [f.strip() for f in fotos.splitlines() if f.strip()]
    try:
        fotos = validar_urls_fotos(fotos)
    except ValueError as exc:
        return jsonify({"erro": str(exc)}), 400
    try:
        with get_conn() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                cur.execute(
                    "insert into vistorias "
                    "(contrato_id, tipo, fotos_url, observacoes, realizada_em) "
                    "values (%s, %s, %s, %s, %s) returning id, criada_em",
                    (
                        contrato_id,
                        tipo,
                        fotos or None,
                        dados.get("observacoes") or None,
                        dados.get("realizada_em") or None,
                    ),
                )
                vistoria = cur.fetchone()
                cur.execute(
                    "insert into eventos_timeline "
                    "(contrato_id, tipo, descricao, ator) "
                    "values (%s, 'vistoria', %s, 'app')",
                    (contrato_id, f"Vistoria de {tipo} registrada"),
                )
            conn.commit()
        return jsonify({"ok": True, "id": str(vistoria["id"])}), 201
    except Exception as exc:  # noqa: BLE001
        logger.exception("erro: %s", exc); return jsonify({"erro": "Erro interno, tente novamente"}), 500


@app.post("/api/vistorias/<vistoria_id>/fotos")
def enviar_fotos_vistoria(vistoria_id):
    arquivos = request.files.getlist("fotos")
    if not arquivos:
        return jsonify({"erro": "Envie ao menos uma foto"}), 400
    dono = _dono_id()
    try:
        # Checagem de dono antes de salvar qualquer arquivo.
        if dono:
            with get_conn() as conn:
                with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                    cur.execute(
                        "select contrato_id from vistorias where id=%s", (vistoria_id,)
                    )
                    vistoria = cur.fetchone()
                    if not vistoria:
                        return jsonify({"erro": "Vistoria não encontrada"}), 404
                    dono_contrato = _dono_do_contrato(cur, vistoria["contrato_id"])
                    if dono_contrato is None or str(dono_contrato) != str(dono):
                        return _sem_acesso()
        # Valida TODAS as fotos (extensão + magic bytes) antes de
        # salvar qualquer uma: lote com arquivo disfarçado não grava
        # metade nem deixa arquivo órfão.
        validadas = []
        for arquivo in arquivos:
            if not arquivo.filename:
                continue
            conteudo = arquivo.read()
            try:
                extensao, tipo = validar_upload(
                    arquivo.filename, conteudo, {"jpg", "png", "webp"})
            except ValueError as exc:
                return jsonify({"erro": f"Uma das fotos: {exc}"}), 400
            validadas.append((conteudo, extensao, tipo))
        if not validadas:
            return jsonify({"erro": "Envie ao menos uma foto"}), 400
        urls = []
        for conteudo, extensao, tipo in validadas:
            nome = gerar_nome_arquivo("foto-vistoria", extensao)
            urls.append(salvar_arquivo(nome, conteudo, tipo))
        with get_conn() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                cur.execute(
                    "update vistorias set fotos_url = coalesce(fotos_url, '{}') || %s::text[] "
                    "where id=%s returning id",
                    (urls, vistoria_id),
                )
                if not cur.fetchone():
                    return jsonify({"erro": "Vistoria não encontrada"}), 404
            conn.commit()
        return jsonify({"ok": True, "fotos": urls})
    except Exception as exc:  # noqa: BLE001
        logger.exception("erro: %s", exc); return jsonify({"erro": "Erro interno, tente novamente"}), 500


@app.post("/api/contratos/<contrato_id>/assinatura")
def enviar_assinatura(contrato_id):
    arquivo = request.files.get("pdf_assinado")
    codigo = (request.form.get("govbr_codigo") or "").strip()
    if not arquivo or not arquivo.filename:
        return jsonify({"erro": "Envie o PDF assinado no gov.br"}), 400
    dono = _dono_id()
    try:
        conteudo_pdf = arquivo.read()
        try:
            extensao, tipo = validar_upload(
                arquivo.filename, conteudo_pdf, {"pdf"})
        except ValueError as exc:
            return jsonify({"erro": str(exc)}), 400
        # Checagem de dono antes de salvar o PDF.
        if dono:
            with get_conn() as conn:
                with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                    dono_contrato = _dono_do_contrato(cur, contrato_id)
                    if dono_contrato is None:
                        return jsonify({"erro": "Contrato não encontrado"}), 404
                    if str(dono_contrato) != str(dono):
                        return _sem_acesso()
        # Nome aleatório: o PDF assinado não fica em URL adivinhável
        # (antes era contrato-<8 chars do id>-assinado.pdf, público).
        nome = gerar_nome_arquivo("contrato-assinado", extensao)
        url_pdf = salvar_arquivo(nome, conteudo_pdf, tipo)
        with get_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "update contratos set pdf_url=%s, govbr_codigo_validacao=%s, "
                    "status='assinado', assinado_em=now() where id=%s returning id",
                    (url_pdf, codigo or None, contrato_id),
                )
                if not cur.fetchone():
                    return jsonify({"erro": "Contrato não encontrado"}), 404
                cur.execute(
                    "insert into eventos_timeline (contrato_id, tipo, descricao, ator) "
                    "values (%s, 'contrato_assinado', %s, 'app')",
                    (
                        contrato_id,
                        f"Contrato assinado no gov.br — código {codigo or 'sem código informado'}",
                    ),
                )
            conn.commit()
        return jsonify({"ok": True, "pdf": url_pdf})
    except Exception as exc:  # noqa: BLE001
        logger.exception("erro: %s", exc); return jsonify({"erro": "Erro interno, tente novamente"}), 500


@app.get("/api/contratos/<contrato_id>/pdf")
def baixar_pdf_contrato(contrato_id):
    dono = _dono_id()
    try:
        with get_conn() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                cur.execute(
                    "select * from contratos where id=%s",
                    (contrato_id,),
                )
                contrato = cur.fetchone()
                if not contrato:
                    return jsonify({"erro": "Contrato não encontrado"}), 404
                if dono and str(contrato["proprietario_id"]) != str(dono):
                    return _sem_acesso()
                cur.execute("select * from proprietarios where id=%s", (contrato["proprietario_id"],))
                proprietario = cur.fetchone() or {}
                cur.execute("select * from imoveis where id=%s", (contrato["imovel_id"],))
                imovel = cur.fetchone() or {}
                cur.execute("select * from inquilinos where id=%s", (contrato["inquilino_id"],))
                inquilino = cur.fetchone() or {}
        pdf = gerar_pdf_contrato(contrato, proprietario, imovel, inquilino)
        return send_file(
            pdf,
            mimetype="application/pdf",
            as_attachment=True,
            download_name=f"contrato-{contrato_id[:8]}.pdf",
        )
    except Exception as exc:  # noqa: BLE001
        logger.exception("erro: %s", exc); return jsonify({"erro": "Erro interno, tente novamente"}), 500


@app.get("/api/contratos/<contrato_id>/dossie.pdf")
def baixar_dossie_contrato(contrato_id):
    """Dossiê probatório do aluguel (Cláusula 9): contrato, gov.br,
    vistorias, pagamentos com hashes e linha do tempo, num só PDF."""
    dono = _dono_id()
    try:
        with get_conn() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                cur.execute("select * from contratos where id=%s", (contrato_id,))
                contrato = cur.fetchone()
                if not contrato:
                    return jsonify({"erro": "Contrato não encontrado"}), 404
                if dono and str(contrato["proprietario_id"]) != str(dono):
                    return _sem_acesso()
                cur.execute("select * from proprietarios where id=%s", (contrato["proprietario_id"],))
                proprietario = cur.fetchone() or {}
                cur.execute("select * from imoveis where id=%s", (contrato["imovel_id"],))
                imovel = cur.fetchone() or {}
                cur.execute("select * from inquilinos where id=%s", (contrato["inquilino_id"],))
                inquilino = cur.fetchone() or {}
                cur.execute(
                    "select * from vistorias where contrato_id=%s order by criada_em",
                    (contrato_id,),
                )
                vistorias = cur.fetchall()
                cur.execute(
                    "select id, vencimento, valor, meio, txid, status, pago_em, "
                    "comprovante_hash, comprovante_nome from pagamentos "
                    "where contrato_id=%s order by vencimento",
                    (contrato_id,),
                )
                pagamentos = cur.fetchall()
                cur.execute(
                    "select tipo, descricao, ator, criado_em from eventos_timeline "
                    "where contrato_id=%s order by criado_em",
                    (contrato_id,),
                )
                eventos = cur.fetchall()
                aceites = []
                if _tabela_existe(cur, "aceites_contrato"):
                    cur.execute(
                        "select papel, nome, cpf_mascarado, ip, hash_contrato, aceito_em "
                        "from aceites_contrato where contrato_id=%s order by aceito_em",
                        (contrato_id,))
                    aceites = cur.fetchall()
                analise = None
                if _tabela_analise_existe(cur):
                    cur.execute(
                        "select * from analises_inquilino where contrato_id=%s",
                        (contrato_id,))
                    analise = cur.fetchone()
        pdf = gerar_pdf_dossie(contrato, proprietario, imovel, inquilino, vistorias, pagamentos, eventos, analise=analise, aceites=aceites)
        return send_file(
            pdf,
            mimetype="application/pdf",
            as_attachment=True,
            download_name=f"dossie-{contrato_id[:8]}.pdf",
        )
    except Exception as exc:  # noqa: BLE001
        logger.exception("erro: %s", exc); return jsonify({"erro": "Erro interno, tente novamente"}), 500


def _vencimento_no_mes(ano, mes, dia_vencimento):
    """Dia de vencimento do contrato dentro do mês (clamp no último dia)."""
    try:
        dia = int(dia_vencimento or 10)
    except (TypeError, ValueError):
        dia = 10
    dia = max(1, min(dia, calendar.monthrange(ano, mes)[1]))
    return date(ano, mes, dia)


def _gerar_cobrancas_mes_atual(cur, dono, hoje=None):
    """Gera a cobrança do mês atual dos contratos assinados, idempotente.

    Chamado ao abrir o painel (GET /api/dashboard): na virada do mês, a
    primeira abertura cria a cobrança; abrir de novo não duplica —
    advisory lock por contrato+mês serializa aberturas simultâneas e
    qualquer cobrança já existente no mês (pendente, paga, atrasada ou
    até cancelada) impede criar outra.

    Conservador de propósito, para não cobrar errado sozinho:
    - só contrato ``assinado`` do próprio dono;
    - só se o contrato já estava vigente no dia 1º do mês e continua
      vigente no vencimento (mês parcial/pro-rata continua manual,
      pelo botão de gerar cobrança);
    - valor é o ``valor`` atual do contrato (reajuste já aplicado
      entra), meio Pix, txid gerado se o proprietário tem chave Pix.
    Não envia e-mail/WhatsApp: lembrete continua sendo do job diário.
    Devolve a lista de IDs criados.
    """
    hoje = hoje or date.today()
    primeiro = date(hoje.year, hoje.month, 1)
    if dono:
        cur.execute(
            "select c.id, c.proprietario_id, c.valor, c.dia_vencimento, "
            "c.inicio, c.fim, pr.chave_pix from contratos c "
            "left join proprietarios pr on pr.id = c.proprietario_id "
            "where c.status='assinado' and c.proprietario_id=%s "
            "and c.inicio <= %s and c.fim >= %s",
            (dono, primeiro, primeiro),
        )
    else:
        cur.execute(
            "select c.id, c.proprietario_id, c.valor, c.dia_vencimento, "
            "c.inicio, c.fim, pr.chave_pix from contratos c "
            "left join proprietarios pr on pr.id = c.proprietario_id "
            "where c.status='assinado' and c.inicio <= %s and c.fim >= %s",
            (primeiro, primeiro),
        )
    criadas = []
    for contrato in cur.fetchall():
        vencimento = _vencimento_no_mes(
            hoje.year, hoje.month, contrato.get("dia_vencimento"))
        fim = contrato.get("fim")
        if isinstance(fim, str):
            fim = date.fromisoformat(fim[:10])
        if fim and fim < vencimento:
            continue  # contrato termina antes do vencimento: manual
        cur.execute(
            "select pg_advisory_xact_lock(hashtext(%s))",
            (f"cobranca-mes:{contrato['id']}:"
             f"{hoje.year}-{hoje.month:02d}",),
        )
        cur.execute(
            "select 1 from pagamentos where contrato_id=%s "
            "and date_trunc('month', vencimento) = date_trunc('month', %s::date)",
            (contrato["id"], vencimento),
        )
        if cur.fetchone():
            continue
        cur.execute(
            "insert into pagamentos (contrato_id, vencimento, valor, meio) "
            "values (%s, %s, %s, 'pix') returning id",
            (contrato["id"], vencimento, contrato["valor"]),
        )
        pagamento = cur.fetchone()
        if (contrato.get("chave_pix") or "").strip():
            txid = gerar_txid(str(pagamento["id"]), str(vencimento))
            cur.execute("update pagamentos set txid=%s where id=%s",
                        (txid, pagamento["id"]))
        cur.execute(
            "insert into eventos_timeline "
            "(contrato_id, tipo, descricao, ator) "
            "values (%s, 'pagamento', %s, 'app')",
            (contrato["id"],
             f"Cobrança do mês gerada ao abrir o painel: "
             f"R$ {float(contrato['valor']):.2f} "
             f"vencimento {vencimento.strftime('%d/%m/%Y')}"),
        )
        criadas.append(str(pagamento["id"]))
    return criadas


def _imoveis_detalhe(cur, dono, hoje=None):
    """Cards por imóvel do painel, com dados reais (1 linha por imóvel).

    Imóvel + contrato assinado mais recente + cobrança em aberto mais
    antiga dele. Status no vocabulário do dashboard.html:
    atrasado | vence_breve (até 3 dias) | a_vencer | em_dia (contrato
    sem cobrança em aberto) | vago (sem contrato assinado).
    Só imóveis do dono; admin/modo local vê todos.
    """
    hoje = hoje or date.today()
    filtro = "where i.proprietario_id=%s " if dono else ""
    cur.execute(
        "select i.id, i.endereco, i.cidade, i.uf, i.valor_aluguel, "
        "i.disponivel, c.id as contrato_id, c.valor as contrato_valor, "
        "inq.nome as inquilino, inq.telefone as telefone_inquilino, "
        "p.valor as pagamento_valor, p.vencimento, "
        "p.status as pagamento_status "
        "from imoveis i "
        "left join lateral (select * from contratos "
        "  where imovel_id = i.id and status='assinado' "
        "  order by criado_em desc limit 1) c on true "
        "left join inquilinos inq on inq.id = c.inquilino_id "
        "left join lateral (select * from pagamentos "
        "  where contrato_id = c.id and status in ('pendente','atrasado') "
        "  order by vencimento asc limit 1) p on true "
        f"{filtro}order by i.criado_em desc limit 100",
        (dono,) if dono else (),
    )
    detalhe = []
    for row in cur.fetchall():
        vencimento = row.get("vencimento")
        if isinstance(vencimento, str):
            vencimento = date.fromisoformat(vencimento[:10])
        if not row.get("contrato_id"):
            status = "vago"
            valor = row.get("valor_aluguel")
            vencimento = None
        elif row.get("pagamento_status") is None:
            status = "em_dia"
            valor = row.get("contrato_valor")
            vencimento = None
        else:
            valor = row.get("pagamento_valor")
            if row["pagamento_status"] == "atrasado" or \
                    (vencimento and vencimento < hoje):
                status = "atrasado"
            elif vencimento and (vencimento - hoje).days <= 3:
                status = "vence_breve"
            else:
                status = "a_vencer"
        detalhe.append({
            "id": str(row["id"]),
            "titulo": row.get("endereco"),
            "endereco": row.get("endereco"),
            "cidade": row.get("cidade"),
            "uf": row.get("uf"),
            "disponivel": row.get("disponivel"),
            "inquilino": row.get("inquilino"),
            "telefone_inquilino": row.get("telefone_inquilino"),
            "contrato_id": (str(row["contrato_id"])
                            if row.get("contrato_id") else None),
            "valor": float(valor) if valor is not None else None,
            "vencimento": vencimento.isoformat() if vencimento else None,
            "status": status,
        })
    return detalhe


@app.get("/api/dashboard")
def dashboard():
    dono = _dono_id()
    # Filtro por dono: só os dados do proprietário logado com conta própria.
    f_imovel = " where proprietario_id=%s" if dono else ""
    f_contrato = " where proprietario_id=%s" if dono else ""
    f_contrato_e = " and proprietario_id=%s" if dono else ""
    f_pag = (
        " join contratos c on c.id = pagamentos.contrato_id where c.proprietario_id=%s and"
        if dono
        else " where"
    )
    args = (dono,) if dono else ()
    cobrancas_mes_geradas = 0
    cobrancas_mes_erro = False
    try:
        with get_conn() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                # Cobranças do mês na virada: abrir o painel gera as que
                # faltam (idempotente). Só para o proprietário dono (ou
                # modo local aberto): admin só olhando não gera cobrança
                # para todos os proprietários. Savepoint: se a geração
                # falhar, o painel abre mesmo assim e avisa no payload.
                if dono or not os.environ.get("APP_PASSWORD", "").strip():
                    cur.execute("savepoint cobrancas_mes")
                    try:
                        criadas = _gerar_cobrancas_mes_atual(cur, dono)
                        cur.execute("release savepoint cobrancas_mes")
                        cobrancas_mes_geradas = len(criadas)
                    except Exception:  # noqa: BLE001
                        cur.execute("rollback to savepoint cobrancas_mes")
                        cur.execute("release savepoint cobrancas_mes")
                        logger.exception(
                            "dashboard: falha ao gerar cobranças do mês")
                        cobrancas_mes_erro = True
                cur.execute(f"select count(*) as total from imoveis{f_imovel}", args)
                imoveis = cur.fetchone()["total"]
                if dono:
                    cur.execute(
                        "select count(*) as total from inquilinos "
                        "where id in (select inquilino_id from contratos where proprietario_id=%s)",
                        (dono,),
                    )
                else:
                    cur.execute("select count(*) as total from inquilinos")
                inquilinos = cur.fetchone()["total"]
                cur.execute(
                    f"select count(*) as total from contratos where status='assinado'{f_contrato_e}",
                    args,
                )
                contratos_ativos = cur.fetchone()["total"]
                cur.execute(f"select count(*) as total from contratos{f_contrato}", args)
                contratos_total = cur.fetchone()["total"]
                cur.execute(
                    f"select coalesce(sum(valor),0) as total from pagamentos{f_pag} "
                    "status='pendente' and date_trunc('month', vencimento) = date_trunc('month', current_date)",
                    args,
                )
                a_receber_mes = float(cur.fetchone()["total"])
                cur.execute(
                    f"select coalesce(sum(valor),0) as total from pagamentos{f_pag} "
                    "status='pago' and date_trunc('month', pago_em) = date_trunc('month', current_date)",
                    args,
                )
                recebido_mes = float(cur.fetchone()["total"])
                cur.execute(
                    f"select coalesce(sum(valor),0) as total from pagamentos{f_pag} "
                    "status='pendente' and vencimento < current_date",
                    args,
                )
                atrasado = float(cur.fetchone()["total"])
                cur.execute(
                    f"select coalesce(sum(valor),0) as total from pagamentos{f_pag} "
                    "status='atrasado'",
                    args,
                )
                atrasado_total = float(cur.fetchone()["total"])
                if dono:
                    cur.execute(
                        "select p.id, p.contrato_id, p.vencimento, p.valor, p.status, i.nome as inquilino, i.telefone as telefone_inquilino "
                        "from pagamentos p join contratos c on c.id = p.contrato_id "
                        "left join inquilinos i on i.id = c.inquilino_id "
                        "where c.proprietario_id=%s and p.status='pendente' "
                        "order by p.vencimento asc limit 5",
                        (dono,),
                    )
                else:
                    cur.execute(
                        "select p.id, p.contrato_id, p.vencimento, p.valor, p.status, i.nome as inquilino, i.telefone as telefone_inquilino "
                        "from pagamentos p left join contratos c on c.id = p.contrato_id "
                        "left join inquilinos i on i.id = c.inquilino_id "
                        "where p.status='pendente' "
                        "order by p.vencimento asc limit 5"
                    )
                proximos = cur.fetchall()
                cur.execute(
                    f"select id, fim from contratos where status='assinado'{f_contrato_e} "
                    "and fim between current_date and current_date + interval '60 days' "
                    "order by fim asc limit 10",
                    args,
                )
                vencendo = cur.fetchall()
                # Reajuste anual próximo: contrato assinado que começou há 11 a 13 meses.
                cur.execute(
                    f"select id, inicio, indice_reajuste, valor as valor_atual from contratos where status='assinado'{f_contrato_e} "
                    "and inicio between current_date - interval '13 months' and current_date - interval '11 months' "
                    "order by inicio asc limit 10",
                    args,
                )
                reajustes = cur.fetchall()
                # Alertas: vencendo em até 3 dias e vencidos, com telefone
                # para o link de WhatsApp pronto no painel.
                base_alerta = (
                    "select p.id, p.contrato_id, p.vencimento, p.valor, p.status, "
                    "i.nome as inquilino, i.telefone as telefone_inquilino "
                    "from pagamentos p join contratos c on c.id = p.contrato_id "
                    "left join inquilinos i on i.id = c.inquilino_id where "
                )
                f_dono = "c.proprietario_id=%s and " if dono else ""
                cur.execute(
                    base_alerta + f_dono +
                    "p.status='pendente' and p.vencimento between current_date "
                    "and current_date + interval '3 days' order by p.vencimento asc limit 20",
                    args,
                )
                vencendo_3 = cur.fetchall()
                cur.execute(
                    base_alerta + f_dono +
                    "p.status in ('pendente','atrasado') and p.vencimento < current_date "
                    "order by p.vencimento asc limit 20",
                    args,
                )
                vencidos = cur.fetchall()
                lembretes_pendentes = []
                if _tabela_existe(cur, "lembretes_cobranca"):
                    if dono:
                        cur.execute(
                            "select l.id, l.contrato_id, l.tipo, l.canal, l.status, "
                            "l.mensagem, l.whatsapp_url, l.criado_em, i.nome as inquilino "
                            "from lembretes_cobranca l "
                            "left join inquilinos i on i.id = l.inquilino_id "
                            "where l.proprietario_id=%s and l.status in "
                            "('aguardando_whatsapp','erro_email','sem_contato') "
                            "order by l.criado_em desc limit 20", (dono,))
                    else:
                        cur.execute(
                            "select l.id, l.contrato_id, l.tipo, l.canal, l.status, "
                            "l.mensagem, l.whatsapp_url, l.criado_em, i.nome as inquilino "
                            "from lembretes_cobranca l "
                            "left join inquilinos i on i.id = l.inquilino_id "
                            "where l.status in "
                            "('aguardando_whatsapp','erro_email','sem_contato') "
                            "order by l.criado_em desc limit 20")
                    lembretes_pendentes = [_serializar_linha(r) for r in cur.fetchall()]
                # Cards por imóvel (depois das cobranças do mês, para
                # já refletir a cobrança recém-gerada na virada).
                imoveis_detalhe = _imoveis_detalhe(cur, dono)
            # Persiste as cobranças do mês geradas acima (se houve).
            conn.commit()
        return jsonify(
            {
                "cobrancas_mes_geradas": cobrancas_mes_geradas,
                "cobrancas_mes_erro": cobrancas_mes_erro,
                "imoveis_detalhe": imoveis_detalhe,
                "lembretes_pendentes": lembretes_pendentes,
                "email_lembretes_configurado": provedor_email() is not None,
                "imoveis": imoveis,
                "inquilinos": inquilinos,
                "contratos_ativos": contratos_ativos,
                "contratos_total": contratos_total,
                "a_receber_mes": a_receber_mes,
                "recebido_mes": recebido_mes,
                "atrasado": atrasado,
                "atrasado_total": atrasado_total,
                "proximos_vencimentos": proximos,
                "contratos_vencendo": vencendo,
                "reajustes_proximos": reajustes,
                "alertas": {
                    "vencendo_3_dias": vencendo_3,
                    "vencidos": vencidos,
                    "contratos_vencendo": vencendo,
                    "reajustes_proximos": reajustes,
                },
            }
        )
    except Exception as exc:  # noqa: BLE001
        logger.exception("erro: %s", exc); return jsonify({"erro": "Erro interno, tente novamente"}), 500



def _contrato_reajuste(cur, contrato_id, dono):
    if _inquilino_sessao_id() and not dono and not _logado_admin():
        return None, _sem_acesso()
    cur.execute(
        "select id, valor, proprietario_id, indice_reajuste from contratos where id=%s",
        (contrato_id,))
    contrato = cur.fetchone()
    if not contrato:
        return None, (jsonify({"erro": "Contrato não encontrado"}), 404)
    if dono and str(contrato["proprietario_id"]) != str(dono):
        return None, _sem_acesso()
    return contrato, None


@app.get("/api/contratos/<contrato_id>/reajuste/indice")
def previa_indice_reajuste(contrato_id):
    """Prévia do reajuste pelo índice oficial (BCB SGS), SEM aplicar.

    Devolve percentual acumulado de 12 meses, período, fonte e novo
    valor estimado. Aplicar continua exigindo confirmação explícita
    do proprietário no POST. Se a fonte falhar: 502 + fallback manual.
    """
    dono = _dono_id()
    try:
        with get_conn() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                contrato, erro = _contrato_reajuste(cur, contrato_id, dono)
                if erro:
                    return erro
        indice = request.args.get("indice") or contrato.get("indice_reajuste") or "IPCA"
        try:
            dados_indice = buscar_indice(indice)
        except ValueError as exc:
            return jsonify({"erro": str(exc), "fallback_manual": True}), 400
        except RuntimeError as exc:
            return jsonify({"erro": str(exc), "fallback_manual": True}), 502
        valor_atual = float(contrato["valor"])
        percentual = dados_indice["percentual_acumulado"]
        return jsonify({
            "ok": True, "aplicado": False,
            "valor_atual": valor_atual,
            "novo_valor": round(valor_atual * (1 + percentual / 100), 2),
            "percentual": percentual,
            **dados_indice,
            "aviso": ("Confira fonte e período. Nada foi aplicado: "
                      "o reajuste só vale após sua confirmação."),
        })
    except Exception as exc:  # noqa: BLE001
        logger.exception("erro: %s", exc); return jsonify({"erro": "Erro interno, tente novamente"}), 500


@app.post("/api/contratos/<contrato_id>/reajuste")
def aplicar_reajuste(contrato_id):
    """Reajuste anual, sempre com confirmação do proprietário.

    POST {"percentual": 4.5} -> só estima (manual).
    POST {"usar_indice": true} -> estima pelo índice oficial (BCB).
    POST {..., "aplicar": true, "confirmado": true} -> aplica e
    registra na timeline com índice/fonte/período quando houver.
    Sem "confirmado": true, NUNCA aplica.
    """
    dono = _dono_id()
    dados = request.get_json(silent=True) or {}
    if dados.get("aplicar") and dados.get("confirmado") is not True:
        return jsonify({"erro": "Confirme o reajuste para aplicar. "
                                "Nada foi alterado."}), 400
    try:
        with get_conn() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                contrato, erro = _contrato_reajuste(cur, contrato_id, dono)
                if erro:
                    return erro
                dados_indice = None
                if dados.get("percentual") in (None, "") and dados.get("usar_indice"):
                    try:
                        dados_indice = buscar_indice(
                            dados.get("indice")
                            or contrato.get("indice_reajuste") or "IPCA")
                    except ValueError as exc:
                        return jsonify({"erro": str(exc),
                                        "fallback_manual": True}), 400
                    except RuntimeError as exc:
                        return jsonify({"erro": str(exc),
                                        "fallback_manual": True}), 502
                    percentual = dados_indice["percentual_acumulado"]
                else:
                    try:
                        percentual = float(dados.get("percentual"))
                    except (TypeError, ValueError):
                        return jsonify({"erro": "Informe o percentual do reajuste "
                                                "(ex.: 4.5) ou busque o índice oficial."}), 400
                if percentual <= -100 or percentual > 100 or percentual == 0:
                    return jsonify({"erro": "Percentual precisa ser diferente de zero "
                                            "e estar entre -100 e 100"}), 400
                valor_atual = float(contrato["valor"])
                novo_valor = round(valor_atual * (1 + percentual / 100), 2)
                if dados.get("aplicar"):
                    descricao = (f"Reajuste aplicado: R$ {valor_atual:.2f} → "
                                 f"R$ {novo_valor:.2f} ({percentual}%)")
                    if dados_indice:
                        descricao += (
                            f" pelo {dados_indice['indice']} acumulado de "
                            f"{dados_indice['periodo_inicio']} a "
                            f"{dados_indice['periodo_fim']} "
                            f"(fonte: {dados_indice['fonte']}, consultado em "
                            f"{dados_indice['consultado_em']}), confirmado "
                            "pelo proprietário")
                    else:
                        descricao += " (percentual manual, confirmado pelo proprietário)"
                    cur.execute(
                        "update contratos set valor=%s where id=%s",
                        (novo_valor, contrato_id))
                    cur.execute(
                        "insert into eventos_timeline (contrato_id, tipo, descricao, ator) "
                        "values (%s, 'reajuste', %s, 'proprietario')",
                        (contrato_id, descricao))
                    conn.commit()
        resposta = {
            "ok": True, "aplicado": bool(dados.get("aplicar")),
            "valor_atual": valor_atual, "novo_valor": novo_valor,
            "percentual": percentual,
            "indice": (dados_indice or {}).get("indice")
                      or contrato.get("indice_reajuste") or "IPCA",
        }
        if dados_indice:
            resposta.update(dados_indice)
        return jsonify(resposta)
    except Exception as exc:  # noqa: BLE001
        logger.exception("erro: %s", exc); return jsonify({"erro": "Erro interno, tente novamente"}), 500


@app.get("/api/relatorio-anual")
def relatorio_anual():
    """Relatório anual de recebimentos (para o Imposto de Renda).

    GET /api/relatorio-anual?ano=2026 -> total recebido no ano, por mês
    e por inquilino (só pagamentos pagos).
    """
    dono = _dono_id()
    try:
        ano = int(request.args.get("ano") or date.today().year)
    except (TypeError, ValueError):
        return jsonify({"erro": "Ano inválido"}), 400
    try:
        with get_conn() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                filtro = " and c.proprietario_id=%s" if dono else ""
                args = (ano, dono) if dono else (ano,)
                cur.execute(
                    "select coalesce(sum(p.valor),0) as total from pagamentos p "
                    "join contratos c on c.id = p.contrato_id "
                    "where p.status='pago' and extract(year from p.pago_em)=%s" + filtro,
                    args,
                )
                total = float(cur.fetchone()["total"])
                cur.execute(
                    "select extract(month from p.pago_em)::int as mes, "
                    "coalesce(sum(p.valor),0) as total from pagamentos p "
                    "join contratos c on c.id = p.contrato_id "
                    "where p.status='pago' and extract(year from p.pago_em)=%s" + filtro +
                    " group by mes order by mes",
                    args,
                )
                por_mes = [{"mes": int(r["mes"]), "total": float(r["total"])} for r in cur.fetchall()]
                cur.execute(
                    "select i.nome as inquilino, coalesce(sum(p.valor),0) as total "
                    "from pagamentos p join contratos c on c.id = p.contrato_id "
                    "left join inquilinos i on i.id = c.inquilino_id "
                    "where p.status='pago' and extract(year from p.pago_em)=%s" + filtro +
                    " group by i.nome order by total desc",
                    args,
                )
                por_inquilino = [
                    {"inquilino": r["inquilino"] or "sem nome", "total": float(r["total"])}
                    for r in cur.fetchall()
                ]
        return jsonify({"ano": ano, "total_recebido": total,
                        "por_mes": por_mes, "por_inquilino": por_inquilino})
    except Exception as exc:  # noqa: BLE001
        logger.exception("erro: %s", exc); return jsonify({"erro": "Erro interno, tente novamente"}), 500


def _serializar_linha(row):
    """Converte UUID/date/Decimal para tipos serializáveis em JSON."""
    import datetime as _dt
    import decimal as _dec
    import uuid as _uuid

    out = {}
    for chave, valor in row.items():
        if isinstance(valor, (_uuid.UUID, _dt.date, _dt.datetime)):
            out[chave] = str(valor)
        elif isinstance(valor, _dec.Decimal):
            out[chave] = float(valor)
        else:
            out[chave] = valor
    return out


@app.get("/api/backup")
def backup():
    """Backup/exportação dos dados do proprietário (JSON).

    Conta própria exporta só os dados dela; admin (APP_PASSWORD)
    exporta tudo.
    """
    dono = _dono_id()
    try:
        with get_conn() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                dados = {}
                tabelas = ["proprietarios", "imoveis", "inquilinos", "contratos",
                           "pagamentos", "vistorias", "eventos_timeline"]
                if _tabela_analise_existe(cur):
                    tabelas.append("analises_inquilino")
                for extra in ("lembretes_cobranca", "aceites_contrato"):
                    if _tabela_existe(cur, extra):
                        tabelas.append(extra)
                for tabela in tabelas:
                    if tabela == "proprietarios":
                        where, args = (" where id=%s", (dono,)) if dono else ("", ())
                    elif tabela in ("imoveis", "contratos"):
                        where, args = (" where proprietario_id=%s", (dono,)) if dono else ("", ())
                    elif tabela == "inquilinos":
                        where, args = (
                            " where id in (select inquilino_id from contratos where proprietario_id=%s)",
                            (dono,)) if dono else ("", ())
                    elif tabela == "pagamentos":
                        where, args = (
                            " where contrato_id in (select id from contratos where proprietario_id=%s)",
                            (dono,)) if dono else ("", ())
                    elif tabela == "vistorias":
                        where, args = (
                            " where contrato_id in (select id from contratos where proprietario_id=%s)",
                            (dono,)) if dono else ("", ())
                    elif tabela in ("analises_inquilino", "lembretes_cobranca",
                                    "aceites_contrato"):
                        where, args = (" where proprietario_id=%s", (dono,)) if dono else ("", ())
                    else:  # eventos_timeline
                        where, args = (
                            " where contrato_id in (select id from contratos where proprietario_id=%s)"
                            " or imovel_id in (select id from imoveis where proprietario_id=%s)",
                            (dono, dono)) if dono else ("", ())
                    cur.execute(f"select * from {tabela}{where}", args)
                    dados[tabela] = [_serializar_linha(r) for r in cur.fetchall()]
        dados["_meta"] = {"app": "Aluguel Seguro", "gerado_em": date.today().isoformat()}
        return jsonify(dados)
    except Exception as exc:  # noqa: BLE001
        logger.exception("erro: %s", exc); return jsonify({"erro": "Erro interno, tente novamente"}), 500


@app.post("/api/inquilino/<contrato_id>/manutencoes")
def criar_manutencao(contrato_id):
    """Chamado de manutenção aberto pelo inquilino, sem login."""
    dados = request.get_json(silent=True) or {}
    titulo = (dados.get("titulo") or "").strip()
    if not titulo:
        return jsonify({"erro": "Informe o título do chamado"}), 400
    try:
        fotos = validar_urls_fotos([dados.get("foto_url") or ""])
    except ValueError as exc:
        return jsonify({"erro": str(exc)}), 400
    foto_url = fotos[0] if fotos else None
    try:
        with get_conn() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                cur.execute("select id from contratos where id=%s", (contrato_id,))
                if not cur.fetchone():
                    return jsonify({"erro": "Contrato não encontrado"}), 404
                cur.execute(
                    "insert into manutencoes (contrato_id, titulo, descricao, foto_url) "
                    "values (%s, %s, %s, %s) returning id, criado_em",
                    (contrato_id, titulo, dados.get("descricao") or None,
                     foto_url),
                )
                chamado = cur.fetchone()
                cur.execute(
                    "insert into eventos_timeline (contrato_id, tipo, descricao, ator) "
                    "values (%s, 'manutencao', %s, 'inquilino')",
                    (contrato_id, f"Chamado de manutenção aberto: {titulo}"),
                )
            conn.commit()
        return jsonify({"ok": True, "id": str(chamado["id"])}), 201
    except Exception as exc:  # noqa: BLE001
        logger.exception("erro: %s", exc); return jsonify({"erro": "Erro interno, tente novamente"}), 500


@app.get("/api/manutencoes")
def listar_manutencoes():
    """Chamados de manutenção do proprietário logado (filtro por dono)."""
    dono = _dono_id()
    status = (request.args.get("status") or "").strip()
    try:
        with get_conn() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                where = "where c.proprietario_id=%s" if dono else ""
                args = [dono] if dono else []
                if status:
                    where += " and" if where else "where"
                    where += " m.status=%s"
                    args.append(status)
                cur.execute(
                    "select m.id, m.contrato_id, m.titulo, m.descricao, m.foto_url, "
                    "m.status, m.criado_em, i.nome as inquilino "
                    "from manutencoes m join contratos c on c.id = m.contrato_id "
                    "left join inquilinos i on i.id = c.inquilino_id "
                    f"{where} order by m.criado_em desc limit 50",
                    args,
                )
                return jsonify(cur.fetchall())
    except Exception as exc:  # noqa: BLE001
        logger.exception("erro: %s", exc); return jsonify({"erro": "Erro interno, tente novamente"}), 500


@app.get("/api/contratos/<contrato_id>/manutencoes")
def listar_manutencoes_contrato(contrato_id):
    dono = _dono_id()
    try:
        with get_conn() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                dono_contrato = _dono_do_contrato(cur, contrato_id)
                if dono_contrato is None:
                    return jsonify({"erro": "Contrato não encontrado"}), 404
                if dono and str(dono_contrato) != str(dono):
                    return _sem_acesso()
                cur.execute(
                    "select id, contrato_id, titulo, descricao, foto_url, status, criado_em "
                    "from manutencoes where contrato_id=%s order by criado_em desc",
                    (contrato_id,),
                )
                return jsonify(cur.fetchall())
    except Exception as exc:  # noqa: BLE001
        logger.exception("erro: %s", exc); return jsonify({"erro": "Erro interno, tente novamente"}), 500


@app.post("/api/manutencoes/<manutencao_id>/status")
def mudar_status_manutencao(manutencao_id):
    dono = _dono_id()
    dados = request.get_json(silent=True) or {}
    novo = (dados.get("status") or "").strip()
    if novo not in ("aberto", "em_andamento", "resolvido"):
        return jsonify({"erro": "Status precisa ser aberto, em_andamento ou resolvido"}), 400
    try:
        with get_conn() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                cur.execute(
                    "select m.contrato_id, m.titulo, c.proprietario_id from manutencoes m "
                    "join contratos c on c.id = m.contrato_id where m.id=%s",
                    (manutencao_id,),
                )
                row = cur.fetchone()
                if not row:
                    return jsonify({"erro": "Chamado não encontrado"}), 404
                if dono and str(row["proprietario_id"]) != str(dono):
                    return _sem_acesso()
                cur.execute(
                    "update manutencoes set status=%s where id=%s", (novo, manutencao_id)
                )
                cur.execute(
                    "insert into eventos_timeline (contrato_id, tipo, descricao, ator) "
                    "values (%s, 'manutencao', %s, 'app')",
                    (row["contrato_id"], f"Chamado '{row['titulo']}' mudou para {novo}"),
                )
            conn.commit()
        return jsonify({"ok": True, "status": novo})
    except Exception as exc:  # noqa: BLE001
        logger.exception("erro: %s", exc); return jsonify({"erro": "Erro interno, tente novamente"}), 500


# --- Aceite no app (além do gov.br) e histórico do inquilino ---

def _ip_requisicao():
    encaminhado = request.headers.get("X-Forwarded-For", "")
    if encaminhado:
        return encaminhado.split(",")[0].strip()[:64] or None
    return (request.remote_addr or "")[:64] or None


def _contrato_com_partes(cur, contrato_id):
    cur.execute("select * from contratos where id=%s", (contrato_id,))
    contrato = cur.fetchone()
    if not contrato:
        return None, {}, {}
    cur.execute("select * from proprietarios where id=%s",
                (contrato["proprietario_id"],))
    proprietario = cur.fetchone() or {}
    cur.execute("select * from inquilinos where id=%s",
                (contrato["inquilino_id"],))
    inquilino = cur.fetchone() or {}
    return contrato, proprietario, inquilino


def _aceites_do_contrato(cur, contrato_id, hash_atual):
    if not _tabela_existe(cur, "aceites_contrato"):
        return None
    cur.execute(
        "select papel, nome, cpf_mascarado, ip, hash_contrato, aceito_em "
        "from aceites_contrato where contrato_id=%s order by aceito_em",
        (contrato_id,))
    aceites = []
    for linha in cur.fetchall():
        item = _serializar_linha(linha)
        item["vale_para_versao_atual"] = linha["hash_contrato"] == hash_atual
        aceites.append(item)
    return aceites


@app.get("/api/contratos/<contrato_id>/aceite")
def status_aceite(contrato_id):
    """Status do aceite no app (proprietário dono/admin ou inquilino do contrato)."""
    dono = _dono_id()
    try:
        with get_conn() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                contrato, _prop, _inq = _contrato_com_partes(cur, contrato_id)
                if not contrato:
                    return jsonify({"erro": "Contrato não encontrado"}), 404
                inq_sessao = _inquilino_sessao_id()
                if dono and str(contrato["proprietario_id"]) != str(dono):
                    return _sem_acesso()
                if (inq_sessao and not dono and not _logado_admin()
                        and str(contrato["inquilino_id"]) != str(inq_sessao)):
                    return _sem_acesso()
                hash_atual = hash_contrato(contrato)
                aceites = _aceites_do_contrato(cur, contrato_id, hash_atual)
        return jsonify({
            "hash_contrato": hash_atual,
            "texto_aceite": TEXTO_ACEITE,
            "aceites": aceites or [],
            "migracao_pendente": aceites is None,
            "aviso": ("Aceite no app é registro interno complementar e "
                      "não substitui a assinatura no gov.br."),
        })
    except Exception as exc:  # noqa: BLE001
        logger.exception("erro: %s", exc); return jsonify({"erro": "Erro interno, tente novamente"}), 500


def _registrar_aceite(contrato_id, papel):
    nome, erro_validacao = validar_aceite(request.get_json(silent=True) or {})
    if erro_validacao:
        return jsonify({"erro": erro_validacao}), 400
    dono = _dono_id()
    try:
        with get_conn() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                contrato, proprietario, inquilino = _contrato_com_partes(
                    cur, contrato_id)
                if not contrato:
                    return jsonify({"erro": "Contrato não encontrado"}), 404
                if papel == "proprietario":
                    if _inquilino_sessao_id() and not dono and not _logado_admin():
                        return _sem_acesso()
                    if dono and str(contrato["proprietario_id"]) != str(dono):
                        return _sem_acesso()
                    parte = proprietario
                else:
                    inq_sessao = _inquilino_sessao_id()
                    if (inq_sessao
                            and str(contrato["inquilino_id"]) != str(inq_sessao)):
                        return _sem_acesso()
                    parte = inquilino
                if not _tabela_existe(cur, "aceites_contrato"):
                    return jsonify({"erro": "Falta a migração 008 no banco. Rode "
                                            "migrations/008-lembretes-aceite.sql no "
                                            "SQL Editor do Neon e tente de novo."}), 500
                hash_atual = hash_contrato(contrato)
                cpf_mascarado = mascarar_cpf(
                    parte.get("cpf") or parte.get("cpf_cnpj"))
                cur.execute(
                    "insert into aceites_contrato "
                    "(contrato_id, proprietario_id, inquilino_id, papel, nome, "
                    " cpf_mascarado, ip, user_agent, hash_contrato, texto_aceite) "
                    "values (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) "
                    "on conflict (contrato_id, papel, hash_contrato) do nothing "
                    "returning id, aceito_em",
                    (contrato_id, contrato["proprietario_id"],
                     contrato["inquilino_id"], papel, nome, cpf_mascarado,
                     _ip_requisicao(),
                     (request.headers.get("User-Agent") or "")[:300] or None,
                     hash_atual, TEXTO_ACEITE))
                linha = cur.fetchone()
                ja_existia = linha is None
                if not ja_existia:
                    rotulo = "proprietário" if papel == "proprietario" else "inquilino"
                    cur.execute(
                        "insert into eventos_timeline "
                        "(contrato_id, tipo, descricao, ator) "
                        "values (%s, 'aceite_app', %s, %s)",
                        (contrato_id,
                         f"Aceite no app registrado pelo {rotulo}: {nome} "
                         f"(CPF {cpf_mascarado or 'não informado'}, "
                         f"hash do contrato {hash_atual[:16]}...). "
                         "Registro interno; não substitui o gov.br.",
                         papel))
            conn.commit()
        return jsonify({
            "ok": True, "papel": papel, "nome": nome,
            "cpf_mascarado": cpf_mascarado, "hash_contrato": hash_atual,
            "ja_registrado": ja_existia,
            "aviso": ("Aceite registrado no app. Ele não substitui a "
                      "assinatura no gov.br."),
        }), (200 if ja_existia else 201)
    except Exception as exc:  # noqa: BLE001
        logger.exception("erro: %s", exc); return jsonify({"erro": "Erro interno, tente novamente"}), 500


@app.post("/api/contratos/<contrato_id>/aceite/proprietario")
def aceite_proprietario(contrato_id):
    return _registrar_aceite(contrato_id, "proprietario")


@app.post("/api/inquilino/<contrato_id>/aceite")
def aceite_inquilino(contrato_id):
    """Aceite do inquilino pelo link do contrato ou logado como ele."""
    return _registrar_aceite(contrato_id, "inquilino")


@app.get("/api/inquilinos/<inquilino_id>/historico")
def historico_inquilino(inquilino_id):
    """Histórico do inquilino — só proprietário dono (ou admin).

    Pagamentos em dia/atrasados com dias de atraso, manutenção e
    decisão da análise. Inquilino e outro proprietário: 403.
    """
    dono = _dono_id()
    if _inquilino_sessao_id() and not dono and not _logado_admin():
        return _sem_acesso()
    try:
        with get_conn() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                cur.execute(
                    "select id, nome, email, telefone, garantia_tipo "
                    "from inquilinos where id=%s", (inquilino_id,))
                inquilino = cur.fetchone()
                if not inquilino:
                    return jsonify({"erro": "Inquilino não encontrado"}), 404
                if dono:
                    cur.execute(
                        "select id, valor, inicio, fim, status from contratos "
                        "where inquilino_id=%s and proprietario_id=%s "
                        "order by criado_em desc", (inquilino_id, dono))
                else:
                    cur.execute(
                        "select id, valor, inicio, fim, status from contratos "
                        "where inquilino_id=%s order by criado_em desc",
                        (inquilino_id,))
                contratos = cur.fetchall()
                if dono and not contratos:
                    return _sem_acesso()
                ids = [str(c["id"]) for c in contratos]
                pagamentos, manutencoes, analises = [], [], []
                if ids:
                    cur.execute(
                        "select id, contrato_id, vencimento, valor, status, "
                        "pago_em, comprovante_hash from pagamentos "
                        "where contrato_id = any(%s::uuid[]) "
                        "order by vencimento desc limit 200", (ids,))
                    pagamentos = cur.fetchall()
                    if _tabela_existe(cur, "manutencoes"):
                        cur.execute(
                            "select id, contrato_id, titulo, status, criado_em "
                            "from manutencoes where contrato_id = any(%s::uuid[]) "
                            "order by criado_em desc limit 50", (ids,))
                        manutencoes = cur.fetchall()
                    if _tabela_existe(cur, "analises_inquilino"):
                        cur.execute(
                            "select contrato_id, consulta_resultado, decisao, "
                            "decisao_em, decisao_observacao, caucao_valor "
                            "from analises_inquilino "
                            "where contrato_id = any(%s::uuid[]) "
                            "order by atualizado_em desc", (ids,))
                        analises = cur.fetchall()
        pagamentos_json = []
        for p in pagamentos:
            item = _serializar_linha(p)
            item["valor"] = float(p["valor"] or 0)
            item["dias_atraso"] = dias_atraso_pagamento(p)
            item["em_dia"] = (p["status"] == "pago"
                              and item["dias_atraso"] == 0)
            pagamentos_json.append(item)
        return jsonify({
            "inquilino": _serializar_linha(inquilino),
            "contratos": [_serializar_linha(c) for c in contratos],
            "resumo": resumo_pagamentos(pagamentos),
            "pagamentos": pagamentos_json,
            "manutencao_resumo": resumo_manutencoes(manutencoes),
            "manutencoes": [_serializar_linha(m) for m in manutencoes],
            "analises": [_serializar_linha(a) for a in analises],
            "aviso": ("Histórico interno do proprietário, só com o que "
                      "está registrado no app."),
        })
    except Exception as exc:  # noqa: BLE001
        logger.exception("erro: %s", exc); return jsonify({"erro": "Erro interno, tente novamente"}), 500


_PAGINAS = {
    "dashboard.html", "cadastro-proprietario.html", "cadastro-imovel.html",
    "cadastro-inquilino.html", "cadastro-contrato.html", "contratos.html",
    "pagamentos.html", "vistoria.html", "login.html", "inquilino.html",
    "cadastro.html", "novo-aluguel.html", "login-inquilino.html", "area-inquilino.html",
    "index.html", "termos.html", "privacidade.html", "assinatura.html",
    "analise-inquilino.html", "historico-inquilino.html",
}


@app.get("/")
def index():
    """Raiz: sem login, página inicial de vendas; logado, painel do papel."""
    from flask import session

    if session.get("logado") is True:
        return send_from_directory(str(ROOT), "dashboard.html")
    if session.get("inquilino_logado") is True:
        return send_from_directory(str(ROOT), "area-inquilino.html")
    return send_from_directory(str(ROOT), "index.html")


@app.get("/estilos.css")
def estilos():
    return send_from_directory(str(ROOT), "estilos.css", mimetype="text/css")


@app.get("/manifest.json")
def manifest():
    return send_from_directory(str(ROOT), "manifest.json", mimetype="application/manifest+json")


@app.get("/sw.js")
def service_worker():
    return send_from_directory(str(ROOT), "sw.js", mimetype="application/javascript")


@app.get("/layout.js")
def layout_js():
    return send_from_directory(str(ROOT), "layout.js", mimetype="application/javascript")


@app.get("/formularios.js")
def formularios_js():
    return send_from_directory(str(ROOT), "formularios.js", mimetype="application/javascript")


@app.get("/favicon.svg")
def favicon():
    return send_from_directory(str(ROOT), "favicon.svg", mimetype="image/svg+xml")


@app.get("/<pagina>")
def pagina(pagina):
    if pagina not in _PAGINAS:
        return jsonify({"erro": "Página não encontrada"}), 404
    return send_from_directory(str(ROOT), pagina)


if __name__ == "__main__":
    # Porta 5000, só na máquina local. Debug só com FLASK_DEBUG=1.
    app.run(host="127.0.0.1", port=5000, debug=os.environ.get("FLASK_DEBUG") == "1")
