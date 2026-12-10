"""Armazenamento de arquivos do Aluguel Seguro.

Sem R2 configurado: salva em backend/uploads/ (modo local, como antes).
Com R2 configurado (Cloudflare R2, grátis até 10 GB): envia para o bucket
e devolve a URL pública — os arquivos não se perdem quando o Render
reinicia ou faz redeploy.

Variáveis (no .env local ou no Render):
  R2_ACCOUNT_ID, R2_BUCKET, R2_ACCESS_KEY_ID, R2_SECRET_ACCESS_KEY,
  R2_PUBLIC_URL  (ex.: https://pub-xxxx.r2.dev — domínio público do bucket)
"""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
UPLOADS = ROOT / "backend" / "uploads"


def r2_ativo():
    return bool(
        os.environ.get("R2_ACCOUNT_ID", "").strip()
        and os.environ.get("R2_BUCKET", "").strip()
        and os.environ.get("R2_ACCESS_KEY_ID", "").strip()
        and os.environ.get("R2_SECRET_ACCESS_KEY", "").strip()
        and os.environ.get("R2_PUBLIC_URL", "").strip()
    )


def _cliente_r2():
    import boto3

    conta = os.environ["R2_ACCOUNT_ID"].strip()
    return boto3.client(
        "s3",
        endpoint_url=f"https://{conta}.r2.cloudflarestorage.com",
        aws_access_key_id=os.environ["R2_ACCESS_KEY_ID"].strip(),
        aws_secret_access_key=os.environ["R2_SECRET_ACCESS_KEY"].strip(),
        region_name="auto",
    )


def salvar_arquivo(nome, conteudo, tipo="application/octet-stream"):
    """Salva o arquivo e devolve a URL para guardar no banco.

    Com R2: URL pública https://<R2_PUBLIC_URL>/<nome>.
    Sem R2: /uploads/<nome>, servido pelo backend local.
    """
    if r2_ativo():
        _cliente_r2().put_object(
            Bucket=os.environ["R2_BUCKET"].strip(),
            Key=nome,
            Body=conteudo,
            ContentType=tipo,
        )
        base = os.environ["R2_PUBLIC_URL"].strip().rstrip("/")
        return f"{base}/{nome}"
    UPLOADS.mkdir(parents=True, exist_ok=True)
    (UPLOADS / nome).write_bytes(conteudo)
    return f"/uploads/{nome}"


def url_publica(nome):
    """URL pública de um arquivo já salvo (para /uploads/<nome> no deploy)."""
    if r2_ativo():
        base = os.environ["R2_PUBLIC_URL"].strip().rstrip("/")
        return f"{base}/{nome}"
    return f"/uploads/{nome}"
