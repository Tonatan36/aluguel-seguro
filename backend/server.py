"""Aluguel Seguro — backend local do MVP.

Roda só no notebook do Ewerton. A connection string do Neon fica
apenas no arquivo .env local (ignorado pelo git) — nunca no frontend
e nunca no chat. Sem DATABASE_URL, o servidor sobe mas os endpoints
de banco devolvem erro explicando o que falta.
"""
import hashlib
import io
import os
from pathlib import Path

import psycopg2
import psycopg2.extras
from dotenv import load_dotenv
from flask import Flask, jsonify, request, send_file, send_from_directory
from flask_cors import CORS
from werkzeug.utils import secure_filename

import qrcode

from asaas import buscar_pix_qrcode, criar_cliente, criar_cobranca
from pdf_contrato import gerar_pdf_contrato
from pix import gerar_copia_e_cola, gerar_txid

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")

app = Flask(__name__, static_folder=str(ROOT), static_url_path="")
CORS(app)


def get_conn():
    url = os.environ.get("DATABASE_URL", "").strip()
    if not url:
        raise RuntimeError("DATABASE_URL não definida no .env local")
    return psycopg2.connect(url)


@app.get("/api/health")
def health():
    try:
        with get_conn() as conn:
            with conn.cursor() as cur:
                cur.execute("select 1")
                cur.fetchone()
        return jsonify({"ok": True, "banco": "neon"})
    except Exception as exc:  # noqa: BLE001 - erro vai para a tela, mão na massa
        return jsonify({"ok": False, "erro": str(exc)}), 500


@app.get("/api/proprietarios")
def listar_proprietarios():
    try:
        with get_conn() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                cur.execute(
                    "select id, nome, email, telefone, chave_pix, cidade "
                    "from proprietarios order by nome"
                )
                return jsonify(cur.fetchall())
    except Exception as exc:  # noqa: BLE001
        return jsonify({"erro": str(exc)}), 500


@app.post("/api/proprietarios")
def criar_proprietario():
    dados = request.get_json(silent=True) or {}
    nome = (dados.get("nome") or "").strip()
    email = (dados.get("email") or "").strip()
    if not nome or not email:
        return jsonify({"erro": "Faltam nome ou email do proprietário"}), 400
    try:
        with get_conn() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                cur.execute(
                    "insert into proprietarios "
                    "(nome, email, telefone, cpf_cnpj, chave_pix, cidade) "
                    "values (%s, %s, %s, %s, %s, %s) returning id",
                    (
                        nome,
                        email,
                        dados.get("telefone") or None,
                        dados.get("cpf_cnpj") or None,
                        (dados.get("chave_pix") or "").strip() or None,
                        dados.get("cidade") or None,
                    ),
                )
                proprietario = cur.fetchone()
                cur.execute(
                    "insert into eventos_timeline "
                    "(tipo, descricao, ator) values ('cadastro', %s, 'app')",
                    (f"Proprietário cadastrado: {nome}",),
                )
            conn.commit()
        return jsonify({"ok": True, "id": str(proprietario["id"])}), 201
    except Exception as exc:  # noqa: BLE001
        return jsonify({"erro": str(exc)}), 500


@app.get("/api/imoveis")
def listar_imoveis():
    try:
        with get_conn() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                cur.execute(
                    "select id, proprietario_id, endereco, cidade, uf, "
                    "valor_aluguel, quartos, vagas, disponivel, criado_em "
                    "from imoveis order by criado_em desc limit 50"
                )
                return jsonify(cur.fetchall())
    except Exception as exc:  # noqa: BLE001
        return jsonify({"erro": str(exc)}), 500


@app.post("/api/imoveis")
def criar_imovel():
    dados = request.get_json(silent=True) or {}
    proprietario_id = (dados.get("proprietario_id") or "").strip()
    endereco = (dados.get("endereco") or "").strip()
    valor = dados.get("valor_aluguel")
    if not proprietario_id or not endereco or valor in (None, ""):
        return jsonify({"erro": "Faltam proprietario_id, endereco ou valor_aluguel"}), 400
    try:
        valor = float(valor)
    except (TypeError, ValueError):
        return jsonify({"erro": "valor_aluguel precisa ser número"}), 400

    fotos = dados.get("fotos_url") or []
    if isinstance(fotos, str):
        fotos = [f.strip() for f in fotos.splitlines() if f.strip()]

    try:
        with get_conn() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                cur.execute(
                    "insert into imoveis "
                    "(proprietario_id, endereco, cidade, uf, valor_aluguel, "
                    " quartos, vagas, fotos_url) "
                    "values (%s, %s, %s, %s, %s, %s, %s, %s) returning id, criado_em",
                    (
                        proprietario_id,
                        endereco,
                        dados.get("cidade") or None,
                        (dados.get("uf") or "").upper() or None,
                        valor,
                        dados.get("quartos") or None,
                        dados.get("vagas") or None,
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
        return jsonify({"erro": str(exc)}), 500


@app.get("/api/inquilinos")
def listar_inquilinos():
    try:
        with get_conn() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                cur.execute(
                    "select id, nome, email, telefone, cpf, renda_mensal, "
                    "garantia_tipo, criado_em from inquilinos "
                    "order by criado_em desc limit 50"
                )
                return jsonify(cur.fetchall())
    except Exception as exc:  # noqa: BLE001
        return jsonify({"erro": str(exc)}), 500


@app.post("/api/inquilinos")
def criar_inquilino():
    dados = request.get_json(silent=True) or {}
    nome = (dados.get("nome") or "").strip()
    if not nome:
        return jsonify({"erro": "Falta o nome do inquilino"}), 400
    renda = dados.get("renda_mensal")
    if renda not in (None, ""):
        try:
            renda = float(renda)
        except (TypeError, ValueError):
            return jsonify({"erro": "renda_mensal precisa ser número"}), 400
    else:
        renda = None
    try:
        with get_conn() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                cur.execute(
                    "insert into inquilinos "
                    "(nome, email, telefone, cpf, renda_mensal, "
                    " garantia_tipo, garantia_detalhe) "
                    "values (%s, %s, %s, %s, %s, %s, %s) returning id, criado_em",
                    (
                        nome,
                        dados.get("email") or None,
                        dados.get("telefone") or None,
                        dados.get("cpf") or None,
                        renda,
                        dados.get("garantia_tipo") or None,
                        dados.get("garantia_detalhe") or None,
                    ),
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
        return jsonify({"erro": str(exc)}), 500


@app.get("/api/contratos")
def listar_contratos():
    try:
        with get_conn() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                cur.execute(
                    "select id, imovel_id, inquilino_id, proprietario_id, valor, "
                    "inicio, fim, multa_pct, status, criado_em from contratos "
                    "order by criado_em desc limit 50"
                )
                return jsonify(cur.fetchall())
    except Exception as exc:  # noqa: BLE001
        return jsonify({"erro": str(exc)}), 500


@app.post("/api/contratos")
def criar_contrato():
    dados = request.get_json(silent=True) or {}
    imovel_id = (dados.get("imovel_id") or "").strip()
    inquilino_id = (dados.get("inquilino_id") or "").strip()
    proprietario_id = (dados.get("proprietario_id") or "").strip()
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
                cur.execute(
                    "insert into contratos "
                    "(imovel_id, inquilino_id, proprietario_id, valor, inicio, "
                    " fim, multa_pct, reajuste_regra) "
                    "values (%s, %s, %s, %s, %s, %s, %s, %s) returning id, criado_em",
                    (
                        imovel_id,
                        inquilino_id,
                        proprietario_id,
                        valor,
                        inicio,
                        fim,
                        multa,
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
        return jsonify({"erro": str(exc)}), 500


@app.get("/api/pagamentos")
def listar_pagamentos():
    try:
        with get_conn() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                cur.execute(
                    "select id, contrato_id, vencimento, valor, meio, "
                    "asaas_charge_id, txid, comprovante_hash, comprovante_nome, "
                    "status, pago_em, criado_em from pagamentos "
                    "order by vencimento asc limit 100"
                )
                return jsonify(cur.fetchall())
    except Exception as exc:  # noqa: BLE001
        return jsonify({"erro": str(exc)}), 500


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
        return jsonify({"erro": str(exc)}), 500


@app.post("/api/pagamentos/<pagamento_id>/pagar")
def pagar_pagamento(pagamento_id):
    try:
        with get_conn() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                cur.execute(
                    "update pagamentos set status='pago', pago_em=now() "
                    "where id=%s returning id, contrato_id, valor",
                    (pagamento_id,),
                )
                row = cur.fetchone()
                if not row:
                    return jsonify({"erro": "Pagamento não encontrado"}), 404
                cur.execute(
                    "insert into eventos_timeline "
                    "(contrato_id, tipo, descricao, ator) "
                    "values (%s, 'pagamento', %s, 'app')",
                    (
                        row["contrato_id"],
                        f"Pagamento confirmado pelo proprietário: R$ {float(row['valor']):.2f}",
                    ),
                )
            conn.commit()
        return jsonify({"ok": True, "id": str(row["id"])})
    except Exception as exc:  # noqa: BLE001
        return jsonify({"erro": str(exc)}), 500


def _copia_e_cola_pagamento(pagamento_id):
    """Regera o Copia e Cola de um pagamento com Pix direto."""
    with get_conn() as conn:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(
                "select p.*, c.proprietario_id, c.imovel_id from pagamentos p "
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
    return {
        "txid": pagamento["txid"],
        "copia_e_cola": gerar_copia_e_cola(
            proprietario.get("chave_pix"),
            proprietario.get("nome"),
            cidade,
            pagamento["valor"],
            pagamento["txid"],
        ),
    }


@app.get("/api/pagamentos/<pagamento_id>/pix")
def pix_pagamento(pagamento_id):
    try:
        dados = _copia_e_cola_pagamento(pagamento_id)
        if not dados:
            return jsonify({"erro": "Pagamento sem Pix direto (sem txid)"}), 404
        return jsonify(dados)
    except Exception as exc:  # noqa: BLE001
        return jsonify({"erro": str(exc)}), 500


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
        return jsonify({"erro": str(exc)}), 500


@app.post("/api/pagamentos/gerar-mensais")
def gerar_mensais():
    """Cria a cobrança do próximo mês para contratos assinados sem cobrança naquele mês."""
    try:
        with get_conn() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                cur.execute(
                    "select id, proprietario_id, valor from contratos "
                    "where status != 'encerrado'"
                )
                contratos = cur.fetchall()
                criadas = []
                for contrato in contratos:
                    cur.execute(
                        "select 1 from pagamentos where contrato_id=%s "
                        "and date_trunc('month', vencimento) = date_trunc('month', current_date + interval '1 month')",
                        (contrato["id"],),
                    )
                    if cur.fetchone():
                        continue
                    # Vencimento: mesmo dia do mês que vem; dia 10 como padrão se o contrato não diz.
                    cur.execute(
                        "insert into pagamentos (contrato_id, vencimento, valor, meio) "
                        "select %s, (date_trunc('month', current_date + interval '1 month') + interval '9 days')::date, %s, 'pix' "
                        "returning id",
                        (contrato["id"], contrato["valor"]),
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
        return jsonify({"erro": str(exc)}), 500


@app.post("/api/pagamentos/<pagamento_id>/comprovante")
def enviar_comprovante(pagamento_id):
    arquivo = request.files.get("comprovante")
    if not arquivo or not arquivo.filename:
        return jsonify({"erro": "Envie o arquivo do comprovante"}), 400
    try:
        conteudo = arquivo.read()
        hash_comprovante = hashlib.sha256(conteudo).hexdigest()
        pasta = ROOT / "backend" / "uploads"
        pasta.mkdir(parents=True, exist_ok=True)
        nome_seguro = f"{pagamento_id}-{secure_filename(arquivo.filename)}"
        (pasta / nome_seguro).write_bytes(conteudo)
        with get_conn() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                cur.execute(
                    "update pagamentos set comprovante_hash=%s, comprovante_nome=%s "
                    "where id=%s returning id, contrato_id, valor",
                    (hash_comprovante, nome_seguro, pagamento_id),
                )
                row = cur.fetchone()
                if not row:
                    return jsonify({"erro": "Pagamento não encontrado"}), 404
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
        return jsonify({"ok": True, "hash": hash_comprovante})
    except Exception as exc:  # noqa: BLE001
        return jsonify({"erro": str(exc)}), 500


@app.get("/api/timeline")
def listar_timeline():
    try:
        with get_conn() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                cur.execute(
                    "select id, tipo, descricao, ator, criado_em "
                    "from eventos_timeline order by criado_em desc limit 50"
                )
                return jsonify(cur.fetchall())
    except Exception as exc:  # noqa: BLE001
        return jsonify({"erro": str(exc)}), 500


@app.get("/api/vistorias")
def listar_vistorias():
    try:
        with get_conn() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                cur.execute(
                    "select id, contrato_id, tipo, fotos_url, observacoes, "
                    "realizada_em, criada_em from vistorias "
                    "order by criada_em desc limit 50"
                )
                return jsonify(cur.fetchall())
    except Exception as exc:  # noqa: BLE001
        return jsonify({"erro": str(exc)}), 500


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
        return jsonify({"erro": str(exc)}), 500


@app.get("/api/contratos/<contrato_id>/pdf")
def baixar_pdf_contrato(contrato_id):
    try:
        with get_conn() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                cur.execute("select * from contratos where id=%s", (contrato_id,))
                contrato = cur.fetchone()
                if not contrato:
                    return jsonify({"erro": "Contrato não encontrado"}), 404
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
        return jsonify({"erro": str(exc)}), 500


@app.get("/api/dashboard")
def dashboard():
    try:
        with get_conn() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                cur.execute("select count(*) as total from imoveis")
                imoveis = cur.fetchone()["total"]
                cur.execute("select count(*) as total from inquilinos")
                inquilinos = cur.fetchone()["total"]
                cur.execute("select count(*) as total from contratos where status='assinado'")
                contratos_ativos = cur.fetchone()["total"]
                cur.execute("select count(*) as total from contratos")
                contratos_total = cur.fetchone()["total"]
                cur.execute(
                    "select coalesce(sum(valor),0) as total from pagamentos "
                    "where status='pendente' and date_trunc('month', vencimento) = date_trunc('month', current_date)"
                )
                a_receber_mes = float(cur.fetchone()["total"])
                cur.execute(
                    "select coalesce(sum(valor),0) as total from pagamentos "
                    "where status='pago' and date_trunc('month', pago_em) = date_trunc('month', current_date)"
                )
                recebido_mes = float(cur.fetchone()["total"])
                cur.execute(
                    "select coalesce(sum(valor),0) as total from pagamentos "
                    "where status='pendente' and vencimento < current_date"
                )
                atrasado = float(cur.fetchone()["total"])
                cur.execute(
                    "select id, vencimento, valor, status from pagamentos "
                    "where status='pendente' and vencimento between current_date and current_date + interval '7 days' "
                    "order by vencimento asc limit 10"
                )
                proximos = cur.fetchall()
                cur.execute(
                    "select id, fim from contratos where status='assinado' "
                    "and fim between current_date and current_date + interval '30 days' "
                    "order by fim asc limit 10"
                )
                vencendo = cur.fetchall()
        return jsonify(
            {
                "imoveis": imoveis,
                "inquilinos": inquilinos,
                "contratos_ativos": contratos_ativos,
                "contratos_total": contratos_total,
                "a_receber_mes": a_receber_mes,
                "recebido_mes": recebido_mes,
                "atrasado": atrasado,
                "proximos_vencimentos": proximos,
                "contratos_vencendo": vencendo,
            }
        )
    except Exception as exc:  # noqa: BLE001
        return jsonify({"erro": str(exc)}), 500


@app.get("/")
def index():
    return send_from_directory(str(ROOT), "dashboard.html")


if __name__ == "__main__":
    # Porta 5000, só na máquina local.
    app.run(host="127.0.0.1", port=5000, debug=True)
