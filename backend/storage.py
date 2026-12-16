"""Armazenamento de arquivos do Aluguel Seguro (privado por padrão).

Desenho de segurança:
- Nenhum arquivo tem URL pública. O banco guarda só a referência
  interna ``/uploads/<nome-aleatorio>`` e quem baixa passa pela rota
  ``GET /uploads/<nome>`` do server.py, que exige sessão do dono, do
  inquilino do contrato, admin ou link assinado temporário.
- Sem R2 configurado: salva em ``backend/uploads/`` (disco local).
  Atenção: no Render o disco é efêmero — redeploy/reinício pode apagar
  os arquivos. Por isso o R2 existe como opção futura, mas ele NÃO
  está ativado e esta tarefa não ativa: ativar exige decisão do
  Ewerton (conta Cloudflare, bucket privado e token), sem pressa.
- Com R2 configurado (bucket PRIVADO, sem acesso público): o objeto é
  gravado sem ACL pública e a rota de download, depois de conferir a
  permissão, redireciona para uma URL assinada temporária
  (``generate_presigned_url``, expira em 1 hora). ``R2_PUBLIC_URL``
  não é mais necessário nem usado para arquivos novos; se um dia o R2
  for ligado, o bucket deve ficar privado (public access desligado).

Variáveis (no .env local ou no Render, só quando o R2 for ativado):
  R2_ACCOUNT_ID, R2_BUCKET, R2_ACCESS_KEY_ID, R2_SECRET_ACCESS_KEY
"""
import os
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
UPLOADS = ROOT / "backend" / "uploads"

_NOME_SEGURO = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")


def r2_ativo():
    """True só com as 4 variáveis do R2 privado preenchidas."""
    return bool(
        os.environ.get("R2_ACCOUNT_ID", "").strip()
        and os.environ.get("R2_BUCKET", "").strip()
        and os.environ.get("R2_ACCESS_KEY_ID", "").strip()
        and os.environ.get("R2_SECRET_ACCESS_KEY", "").strip()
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


def _validar_nome(nome):
    """Só nome de arquivo simples, sem caminho — barra path traversal."""
    if not nome or "/" in nome or "\\" in nome or ".." in nome \
            or not _NOME_SEGURO.match(nome):
        raise ValueError(f"Nome de arquivo inválido: {nome!r}")
    return nome


def salvar_arquivo(nome, conteudo, tipo="application/octet-stream"):
    """Salva o arquivo e devolve a referência interna /uploads/<nome>.

    Com R2: objeto privado no bucket (sem URL pública).
    Sem R2: arquivo em backend/uploads/, servido pela rota autenticada.
    Nos dois casos o retorno é o mesmo caminho interno, para o banco
    nunca guardar URL pública de comprovante/foto/contrato.
    """
    nome = _validar_nome(nome)
    if r2_ativo():
        _cliente_r2().put_object(
            Bucket=os.environ["R2_BUCKET"].strip(),
            Key=nome,
            Body=conteudo,
            ContentType=tipo,
        )
        return f"/uploads/{nome}"
    UPLOADS.mkdir(parents=True, exist_ok=True)
    (UPLOADS / nome).write_bytes(conteudo)
    return f"/uploads/{nome}"


def url_assinada_r2(nome, expira_seg=3600):
    """URL temporária assinada do objeto privado no R2, ou None sem R2.

    Só deve ser gerada DEPOIS da checagem de permissão na rota de
    download: quem recebe o link baixa sem login até expirar.
    """
    if not r2_ativo():
        return None
    nome = _validar_nome(nome)
    return _cliente_r2().generate_presigned_url(
        "get_object",
        Params={
            "Bucket": os.environ["R2_BUCKET"].strip(),
            "Key": nome,
            "ResponseContentDisposition": "inline",
        },
        ExpiresIn=int(expira_seg),
    )


def url_publica(nome):
    """Compatibilidade: referência interna do arquivo (NÃO é pública).

    Mantida para código antigo que importava esta função. O caminho
    /uploads/<nome> só entrega o arquivo para sessão autorizada ou
    link assinado temporário — ver rota no server.py.
    """
    return f"/uploads/{_validar_nome(nome)}"
