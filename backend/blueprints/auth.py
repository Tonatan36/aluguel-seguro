"""Autenticação: proprietário, admin e login do inquilino."""
from flask import Blueprint

import core
from core import *  # noqa: F401,F403 - app, helpers e imports do núcleo

bp = Blueprint("auth", __name__)


@bp.get("/api/health")
def health():
    try:
        with core.get_conn() as conn:
            with conn.cursor() as cur:
                cur.execute("select 1")
                cur.fetchone()
        return jsonify({"ok": True, "banco": "neon"})
    except Exception as exc:  # noqa: BLE001
        logger.error("[health] erro: %s", exc)
        return jsonify({"ok": False, "erro": "Sem conexão com o banco"}), 500


@bp.post("/api/cadastro")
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
        with core.get_conn() as conn:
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


@bp.post("/api/login")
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
            with core.get_conn() as conn:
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


@bp.get("/api/me")
def me():
    from flask import session

    return jsonify(
        {
            "logado": bool(session.get("logado")) or not os.environ.get("APP_PASSWORD", "").strip(),
            "proprietario_id": session.get("proprietario_id"),
        }
    )


@bp.post("/api/logout")
def logout():
    from flask import session

    session.clear()
    return jsonify({"ok": True})


@bp.post("/api/me/senha")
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
        with core.get_conn() as conn:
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


@bp.post("/api/proprietarios/<proprietario_id>/redefinir-senha")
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
        with core.get_conn() as conn:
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
# código nem no chat), envia o comprovante e o administrador confirma
# manualmente, ativando 30 dias. Sem as variáveis, a tela mostra que a
# cobrança ainda não foi ativada e nenhuma cobrança é fingida.
# Sem a migração 006, nada bloqueia: estado padrão é teste.

@bp.post("/api/recuperar-senha")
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



@bp.post("/api/inquilinos/<inquilino_id>/acesso")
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
        with core.get_conn() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                tem_proprietario = _inquilino_tem_proprietario(cur)
                if tem_proprietario:
                    cur.execute(
                        "select id, nome, proprietario_id from inquilinos where id=%s",
                        (inquilino_id,))
                else:
                    cur.execute("select id, nome from inquilinos where id=%s",
                                (inquilino_id,))
                inquilino = cur.fetchone()
                if not inquilino:
                    return jsonify({"erro": "Inquilino não encontrado"}), 404
                dono_inquilino = (inquilino.get("proprietario_id")
                                  if isinstance(inquilino, dict) else None)
                if dono and not (dono_inquilino
                                 and str(dono_inquilino) == str(dono)):
                    # Sem vínculo direto (010), vale o contrato do dono.
                    cur.execute(
                        "select 1 from contratos where inquilino_id=%s and proprietario_id=%s limit 1",
                        (inquilino_id, dono),
                    )
                    if not cur.fetchone():
                        return _sem_acesso()
                # E-mail de login único por proprietário (010): o
                # mesmo e-mail sob outro dono não bloqueia.
                escopo = dono or dono_inquilino
                if tem_proprietario and escopo:
                    cur.execute(
                        "select id from inquilinos where lower(email)=%s "
                        "and id<>%s and proprietario_id=%s",
                        (email, inquilino_id, escopo),
                    )
                else:
                    cur.execute(
                        "select id from inquilinos where lower(email)=%s and id<>%s",
                        (email, inquilino_id),
                    )
                if cur.fetchone():
                    return jsonify({"erro": "Esse e-mail já é o login de outro inquilino"}), 400
                if tem_proprietario and dono:
                    cur.execute(
                        "update inquilinos set email=%s, senha_hash=%s, "
                        "proprietario_id=coalesce(proprietario_id, %s) where id=%s",
                        (email, generate_password_hash(senha), dono, inquilino_id),
                    )
                else:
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


@bp.post("/api/inquilinos/<inquilino_id>/redefinir-senha")
def redefinir_senha_inquilino(inquilino_id):
    """Proprietário redefine só a senha do inquilino dele (esqueceu a senha),
    mantendo o e-mail de login. Mesma checagem de dono do convite."""
    dono = _dono_id()
    dados = request.get_json(silent=True) or {}
    nova = dados.get("senha") or ""
    if len(nova) < 6:
        return jsonify({"erro": "A nova senha precisa de 6 ou mais caracteres"}), 400
    try:
        with core.get_conn() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                tem_proprietario = _inquilino_tem_proprietario(cur)
                if tem_proprietario:
                    cur.execute(
                        "select id, email, proprietario_id from inquilinos where id=%s",
                        (inquilino_id,))
                else:
                    cur.execute("select id, email from inquilinos where id=%s", (inquilino_id,))
                inq = cur.fetchone()
                if not inq:
                    return jsonify({"erro": "Inquilino não encontrado"}), 404
                dono_inquilino = (inq.get("proprietario_id")
                                  if isinstance(inq, dict) else None)
                if dono and not (dono_inquilino
                                 and str(dono_inquilino) == str(dono)):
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


@bp.post("/api/inquilino/login")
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
        with core.get_conn() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                # Migração 010: o mesmo e-mail pode existir sob
                # proprietários diferentes; a senha decide qual
                # cadastro entra. Sem duplicados, é o login de antes.
                cur.execute(
                    "select id, nome, senha_hash from inquilinos "
                    "where lower(email)=%s order by criado_em",
                    (email,),
                )
                candidatos = cur.fetchall()
        row = next(
            (c for c in candidatos
             if c.get("senha_hash")
             and check_password_hash(c["senha_hash"], senha)),
            None)
        if row:
            # Papéis não se misturam: sair da sessão de proprietário.
            session.pop("logado", None); session.pop("proprietario_id", None)
            session["inquilino_logado"] = True
            session["inquilino_id"] = str(row["id"])
            return jsonify({"ok": True, "nome": row["nome"]})
        return jsonify({"erro": "E-mail ou senha incorretos"}), 401
    except Exception as exc:  # noqa: BLE001
        logger.exception("erro: %s", exc); return jsonify({"erro": "Erro interno, tente novamente"}), 500


@bp.post("/api/inquilino/logout")
def logout_inquilino():
    from flask import session

    session.pop("inquilino_logado", None); session.pop("inquilino_id", None)
    return jsonify({"ok": True})


@bp.get("/api/inquilino/me")
def me_inquilino():
    """Dados do inquilino logado + contratos DELE (só os dele)."""
    inquilino_id = _inquilino_sessao_id()
    if not inquilino_id:
        return jsonify({"erro": "Faça login primeiro"}), 401
    try:
        with core.get_conn() as conn:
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


@bp.post("/api/inquilino/me/senha")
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
        with core.get_conn() as conn:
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


