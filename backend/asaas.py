"""Integração Asaas — só sandbox no MVP.

Chave de teste fica só no .env local (ASAAS_API_KEY), nunca no
frontend nem no chat. Sem chave, o backend volta ao modo manual.
Split 95/5 só é enviado quando ASAAS_WALLET_ID está no .env.
A mensalidade do proprietário não usa Asaas: é Pix direto com
confirmação manual do admin (ver assinatura.py / Minha assinatura).
"""
import os

import requests

BASE_URL = "https://api-sandbox.asaas.com/v3"


def _headers():
    return {
        "access_token": os.environ.get("ASAAS_API_KEY", "").strip(),
        "Content-Type": "application/json",
        "User-Agent": "AluguelSeguro",
    }


def criar_cliente(inquilino):
    resp = requests.post(
        f"{BASE_URL}/customers",
        headers=_headers(),
        json={
            "name": inquilino.get("nome"),
            "email": inquilino.get("email") or None,
            "cpfCnpj": (inquilino.get("cpf") or "").replace(".", "").replace("-", "").replace("/", "") or None,
            "mobilePhone": inquilino.get("telefone") or None,
        },
        timeout=30,
    )
    if resp.status_code not in (200, 201):
        raise RuntimeError(f"Asaas cliente: {resp.status_code} {resp.text[:300]}")
    return resp.json()["id"]


def criar_cobranca(customer_id, valor, vencimento, meio, descricao):
    billing = "PIX" if (meio or "").lower() == "pix" else "BOLETO"
    payload = {
        "customer": customer_id,
        "billingType": billing,
        "value": float(valor),
        "dueDate": vencimento,
        "description": descricao,
    }
    wallet = os.environ.get("ASAAS_WALLET_ID", "").strip()
    if wallet:
        # 5% plataforma, 95% fica com o proprietário (wallet dele).
        payload["split"] = [{"walletId": wallet, "percentualValue": 5}]
    resp = requests.post(
        f"{BASE_URL}/payments", headers=_headers(), json=payload, timeout=30
    )
    if resp.status_code not in (200, 201):
        raise RuntimeError(f"Asaas cobrança: {resp.status_code} {resp.text[:300]}")
    return resp.json()


def buscar_pix_qrcode(payment_id):
    resp = requests.get(
        f"{BASE_URL}/payments/{payment_id}/pixQrCode",
        headers=_headers(),
        timeout=30,
    )
    if resp.status_code != 200:
        return {}
    return resp.json()
