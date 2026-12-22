"""Aluguel Seguro — núcleo compartilhado (core).

App Flask, banco, sessão/autorização, rate limit e
helpers usados pelos Blueprints em blueprints/.
As rotas vivem nos Blueprints; server.py só monta o app.

Aluguel Seguro — backend Flask.

A connection string do banco fica apenas no ambiente (.env local
ignorado pelo git, ou variáveis do deploy) — nunca no frontend.
Sem DATABASE_URL, o servidor sobe mas os endpoints de banco
devolvem erro explicando o que falta.
"""
import calendar
import hashlib
import hmac
import io
import logging
import math
import os
import re
import secrets
import threading
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlparse

import psycopg2
import psycopg2.extras
import psycopg2.pool
from dotenv import load_dotenv
from flask import Flask, jsonify, request, send_file, send_from_directory
from flask_cors import CORS
from werkzeug.middleware.proxy_fix import ProxyFix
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
FRONTEND = ROOT / "frontend"  # HTML/CSS/JS servidos pelas rotas de páginas
load_dotenv(ROOT / ".env")

app = Flask(__name__)  # sem static_folder: a raiz do repo NÃO é servida (antes, /.env era público)
# Atrás de UM proxy confiável (Render): ProxyFix resolve o IP real do
# cliente a partir do X-Forwarded-For de forma controlada (só o salto
# do proxy é confiável). Sem isso, ler o header direto permitiria ao
# cliente falsificar o IP e furar o rate limit. request.remote_addr
# passa a ser o IP real; nunca leia X-Forwarded-For na mão.
app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=0)
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
if os.environ.get("PORT"):  # deploy atrás de HTTPS
    app.config["SESSION_COOKIE_SECURE"] = True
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


# --- Link do inquilino: token revogável com expiração (migração 009) ---
# O link NÃO é mais só o ID do contrato: o proprietário gera um token
# (POST /api/contratos/<id>/link-inquilino), o banco guarda só o hash
# SHA-256, com validade e revogação. Sem token válido, sem sessão do
# inquilino dono e sem sessão do proprietário dono/admin: 401/403.

def _hash_token_link(token):
    return hashlib.sha256((token or "").encode("utf-8")).hexdigest()


def _token_link_valido(cur, contrato_id, token):
    """True se o token existe para o contrato, não revogado e não expirado."""
    if not token:
        return False
    if not _tabela_existe(cur, "tokens_link_inquilino"):
        return False
    cur.execute(
        "select 1 from tokens_link_inquilino where contrato_id=%s "
        "and token_hash=%s and revogado_em is null "
        "and expira_em > now() limit 1",
        (contrato_id, _hash_token_link(token)))
    return cur.fetchone() is not None


def _acesso_contrato_inquilino(cur, contrato_id):
    """Autoriza a área do inquilino de um contrato. Devolve None se ok,
    ou a resposta de erro (404/401/403).

    Aceita: sessão do inquilino dono, sessão do proprietário dono,
    admin, modo local aberto (sem APP_PASSWORD) ou token de link
    válido (header X-Link-Token ou ?token=). Só o ID não basta.
    """
    cur.execute(
        "select proprietario_id, inquilino_id from contratos where id=%s",
        (contrato_id,))
    row = cur.fetchone()
    if not row:
        return jsonify({"erro": "Contrato não encontrado"}), 404
    proprietario_id = row["proprietario_id"] if isinstance(row, dict) else row[0]
    inquilino_id = row["inquilino_id"] if isinstance(row, dict) else row[1]
    if not os.environ.get("APP_PASSWORD", "").strip():
        return None  # modo local aberto, sem login configurado
    if _logado_admin():
        return None
    dono = _dono_id()
    if dono:
        return None if str(proprietario_id) == str(dono) else _sem_acesso()
    inq = _inquilino_sessao_id()
    if inq:
        return None if str(inquilino_id) == str(inq) else _sem_acesso()
    token = (request.headers.get("X-Link-Token")
             or request.args.get("token") or "").strip()
    if _token_link_valido(cur, contrato_id, token):
        return None
    return jsonify({
        "erro": "Link inválido, expirado ou revogado. Peça um link novo "
                "ao proprietário ou faça login como inquilino.",
        "link_invalido": True,
    }), 401


def _pagamento_acessivel_ao_dono(cur, pagamento_id):
    """Checagem de dono de um pagamento (mesma regra do /pagar).

    Devolve None se o proprietário logado (ou admin/modo local) pode
    acessar; 404 se não existe; 403 se é de outro proprietário.
    """
    cur.execute(
        "select c.proprietario_id from pagamentos p "
        "join contratos c on c.id = p.contrato_id where p.id=%s",
        (pagamento_id,))
    row = cur.fetchone()
    if not row:
        return jsonify({"erro": "Pagamento não encontrado"}), 404
    dono = _dono_id()
    proprietario_id = row["proprietario_id"] if isinstance(row, dict) else row[0]
    if dono and str(proprietario_id) != str(dono):
        return _sem_acesso()
    if _inquilino_sessao_id() and not dono and not _logado_admin():
        return _sem_acesso()
    return None


@app.after_request
def _headers_seguranca(resposta):
    """Headers de segurança em todas as respostas.

    CSP permite script/style inline porque as telas atuais usam
    <script> embutido; mesmo assim bloqueia script de fora,
    iframe de terceiros e form para fora. HSTS só em HTTPS.
    """
    resposta.headers.setdefault("X-Content-Type-Options", "nosniff")
    resposta.headers.setdefault("X-Frame-Options", "DENY")
    resposta.headers.setdefault("Referrer-Policy", "same-origin")
    resposta.headers.setdefault(
        "Content-Security-Policy",
        "default-src 'self'; script-src 'self' 'unsafe-inline'; "
        "style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; "
        "connect-src 'self' https://viacep.com.br; "
        "frame-ancestors 'none'; base-uri 'self'; form-action 'self'")
    from flask import request as _req
    if _req.is_secure:
        resposta.headers.setdefault(
            "Strict-Transport-Security", "max-age=31536000; includeSubDomains")
    return resposta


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
        # Área do inquilino: login do inquilino OU link com token
        # revogável/expirável (migração 009). A checagem de acesso é
        # feita em cada rota por _acesso_contrato_inquilino — o ID do
        # contrato sozinho NÃO dá acesso.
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
    # remote_addr já é o IP real (ProxyFix); header manual seria falsificável.
    ip = request.remote_addr or "?"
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


def _admin_sem_conta_propria():
    """Admin = login APP_PASSWORD (sem proprietario_id na sessão)."""
    return _dono_id() is None


def _gerar_token_link(cur, contrato_id, dias=90):
    """Cria token de link do inquilino; devolve (token, expira_em).

    O banco guarda só o hash. O token em claro só aparece nesta
    resposta (e no link enviado ao inquilino). Requer migração 009.
    """
    dias = max(1, min(int(dias or 90), 365))
    token = secrets.token_urlsafe(32)
    expira = datetime.now(timezone.utc) + timedelta(days=dias)
    cur.execute(
        "insert into tokens_link_inquilino (contrato_id, token_hash, expira_em) "
        "values (%s,%s,%s)",
        (contrato_id, _hash_token_link(token), expira))
    return token, expira


def _link_inquilino_com_token(contrato_id, token, base=""):
    return f"{base}/inquilino.html?contrato={contrato_id}&token={token}"


def _acesso_pagamento_inquilino(contrato_id, pagamento_id):
    """Acesso à cobrança na área do inquilino: contrato acessível
    (sessão/token) E pagamento pertencente a esse contrato."""
    try:
        with get_conn() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                negado = _acesso_contrato_inquilino(cur, contrato_id)
                if negado:
                    return negado
    except Exception as exc:  # noqa: BLE001
        logger.exception("erro: %s", exc)
        return jsonify({"erro": "Erro interno, tente novamente"}), 500
    if not _pagamento_do_contrato(contrato_id, pagamento_id):
        return jsonify({"erro": "Pagamento não encontrado"}), 404
    return None


def _pagamento_do_contrato(contrato_id, pagamento_id):
    """True se o pagamento pertence ao contrato (validação da área pública)."""
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "select contrato_id from pagamentos where id=%s", (pagamento_id,)
            )
            row = cur.fetchone()
    return bool(row) and str(row[0]) == str(contrato_id)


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


def _tabela_existe(cur, tabela):
    cur.execute(
        "select 1 from information_schema.tables "
        "where table_schema='public' and table_name=%s", (tabela,))
    return cur.fetchone() is not None


def _coluna_existe(cur, tabela, coluna):
    cur.execute(
        "select 1 from information_schema.columns "
        "where table_schema='public' and table_name=%s and column_name=%s",
        (tabela, coluna))
    return cur.fetchone() is not None


def _inquilino_tem_proprietario(cur):
    """True se a migração 010 já rodou (inquilinos.proprietario_id).

    Sem a coluna, o cadastro de inquilino por proprietário logado
    responde 503 pedindo a 010 em vez de criar inquilino órfão ou
    quebrar com 500; admin/modo local seguem no caminho antigo.
    """
    return _coluna_existe(cur, "inquilinos", "proprietario_id")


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
        link_area = None
        if base_url and _tabela_existe(cur, "tokens_link_inquilino"):
            _token, _exp = _gerar_token_link(cur, row["contrato_id"], dias=30)
            link_area = _link_inquilino_com_token(
                row["contrato_id"], _token, base_url)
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
        if coluna == "proprietario_id":
            return ("Falta a migração 010 no banco. Rode "
                    "migrations/010-inquilino-proprietario.sql no SQL "
                    "Editor do Neon e tente de novo."), 503
        detalhe = f" ({coluna})" if coluna else ""
        return (f"Falta uma migração no banco{detalhe}. Rode as migrações "
                "001 a 010 no SQL Editor do Neon e tente de novo."), 500
    if pgcode == "23502":  # not_null_violation
        return "Falta um campo obrigatório do inquilino. Confira o nome e tente de novo.", 400
    if pgcode == "22003":  # numeric_value_out_of_range
        return "A renda mensal está grande demais. Confira o valor e tente de novo.", 400
    if pgcode in ("22P02", "22007", "22008", "23514"):
        return "Algum dado do inquilino está inválido. Confira e-mail, CPF e renda e tente de novo.", 400
    return "Não foi possível salvar o inquilino agora. Tente novamente em instantes.", 500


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
                if exigir_dono and _inquilino_sessao_id() and not dono \
                        and not _logado_admin():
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


def _ip_requisicao():
    # IP real via ProxyFix (remote_addr); nunca o header cru.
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
                    negado = _acesso_contrato_inquilino(cur, contrato_id)
                    if negado:
                        return negado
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



# Reexporta tudo (inclusive helpers com _) para os Blueprints:
__all__ = [n for n in dir() if not n.startswith("__")]
