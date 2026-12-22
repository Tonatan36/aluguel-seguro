"""Cadastros: proprietários, imóveis e inquilinos."""
from flask import Blueprint

import core
from core import *  # noqa: F401,F403 - app, helpers e imports do núcleo

bp = Blueprint("cadastros", __name__)


@bp.get("/api/proprietarios")
def listar_proprietarios():
    dono = _dono_id()
    try:
        with core.get_conn() as conn:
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


@bp.post("/api/proprietarios")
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
        with core.get_conn() as conn:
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


@bp.get("/api/imoveis")
def listar_imoveis():
    dono = _dono_id()
    try:
        with core.get_conn() as conn:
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


@bp.post("/api/imoveis")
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
        with core.get_conn() as conn:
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


@bp.get("/api/inquilinos")
def listar_inquilinos():
    dono = _dono_id()
    try:
        with core.get_conn() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                if dono and _inquilino_tem_proprietario(cur):
                    # Migração 010: vê os próprios (mesmo sem contrato
                    # ainda) e os antigos ligados por contrato.
                    cur.execute(
                        "select id, nome, email, telefone, cpf, renda_mensal, "
                        "garantia_tipo, criado_em from inquilinos "
                        "where proprietario_id=%s "
                        "or id in (select inquilino_id from contratos where proprietario_id=%s) "
                        "order by criado_em desc limit 50",
                        (dono, dono),
                    )
                elif dono:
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



@bp.post("/api/inquilinos")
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
    dono = _dono_id()
    try:
        with core.get_conn() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                tem_proprietario = _inquilino_tem_proprietario(cur)
                if dono and not tem_proprietario:
                    # Sem a 010 não dá para amarrar o inquilino ao
                    # dono: não criar órfão nem reservar e-mail alheio.
                    return jsonify({
                        "erro": "Falta a migração 010 no banco. Rode "
                                "migrations/010-inquilino-proprietario.sql "
                                "no SQL Editor do Neon e tente de novo.",
                        "migracao_pendente": "010"}), 503
                if email:
                    # E-mail único POR proprietário (migração 010): o
                    # mesmo e-mail em outro dono não bloqueia nem
                    # reserva. Admin/modo local (sem dono) mantém a
                    # checagem global de antes.
                    if dono:
                        cur.execute(
                            "select id from inquilinos "
                            "where lower(email)=lower(%s) and proprietario_id=%s limit 1",
                            (email, dono),
                        )
                    else:
                        cur.execute(
                            "select id from inquilinos where lower(email)=lower(%s) limit 1",
                            (email,),
                        )
                    if cur.fetchone():
                        return jsonify({"erro": "Esse e-mail já está cadastrado para outro "
                                                "inquilino. Use outro e-mail ou deixe o "
                                                "e-mail em branco."}), 409
                if tem_proprietario:
                    cur.execute(
                        "insert into inquilinos "
                        "(nome, email, telefone, cpf, rg, estado_civil, profissao, endereco, renda_mensal, "
                        " garantia_tipo, garantia_detalhe, proprietario_id) "
                        "values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) returning id, criado_em",
                        (nome, email, telefone, cpf, rg, estado_civil, profissao,
                         endereco, renda, garantia_tipo, garantia_detalhe, dono),
                    )
                else:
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

