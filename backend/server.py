"""Aluguel Seguro — backend local do MVP.

Roda só no notebook do Ewerton. A connection string do Neon fica
apenas no arquivo .env local (ignorado pelo git) — nunca no frontend
e nunca no chat. Sem DATABASE_URL, o servidor sobe mas os endpoints
de banco devolvem erro explicando o que falta.
"""
import os
from pathlib import Path

import psycopg2
import psycopg2.extras
from dotenv import load_dotenv
from flask import Flask, jsonify, request, send_from_directory
from flask_cors import CORS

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
                cur.execute("select id, nome from proprietarios order by nome")
                return jsonify(cur.fetchall())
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
                    "asaas_charge_id, status, pago_em, criado_em from pagamentos "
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
    try:
        with get_conn() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                cur.execute(
                    "insert into pagamentos "
                    "(contrato_id, vencimento, valor, meio) "
                    "values (%s, %s, %s, %s) returning id, criado_em",
                    (
                        contrato_id,
                        vencimento,
                        valor,
                        dados.get("meio") or None,
                    ),
                )
                pagamento = cur.fetchone()
                cur.execute(
                    "insert into eventos_timeline "
                    "(contrato_id, tipo, descricao, ator) "
                    "values (%s, 'cadastro', %s, 'app')",
                    (
                        contrato_id,
                        f"Cobrança criada: R$ {valor:.2f} vencimento {vencimento}",
                    ),
                )
            conn.commit()
        return jsonify({"ok": True, "id": str(pagamento["id"])}), 201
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
                        f"Pagamento recebido: R$ {float(row['valor']):.2f}",
                    ),
                )
            conn.commit()
        return jsonify({"ok": True, "id": str(row["id"])})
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


@app.get("/")
def index():
    return send_from_directory(str(ROOT), "cadastro-imovel.html")


if __name__ == "__main__":
    # Porta 5000, só na máquina local.
    app.run(host="127.0.0.1", port=5000, debug=True)
