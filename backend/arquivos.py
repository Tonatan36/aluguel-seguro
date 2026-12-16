"""Validação de arquivos enviados (uploads) — regras puras, sem banco.

Segurança aplicada em todo upload do app (comprovante de pagamento,
comprovante da assinatura, fotos de vistoria e PDF assinado no gov.br):

- A extensão do nome precisa estar na lista permitida da rota E bater
  com o conteúdo real do arquivo (magic bytes). Um HTML renomeado para
  ``.jpg`` ou um PNG renomeado para ``.pdf`` é recusado.
- O nome gravado é aleatório (uuid4), sem o nome original e sem IDs de
  contrato/pagamento/proprietário: ninguém adivinha a URL de outro
  arquivo, e o nome não vaza a quem o arquivo pertence.
- Quem pode baixar é decidido na rota ``GET /uploads/<nome>`` do
  server.py (sessão do dono, do inquilino do contrato, admin ou link
  assinado temporário) — o nome aleatório é defesa extra, não a única.
"""
import re
import uuid
from urllib.parse import urlparse

# Extensão canônica -> (mime, assinatura de magic bytes).
# jpg e jpeg são o mesmo tipo; o nome gravado usa sempre ".jpg".
_TIPOS = {
    "pdf": ("application/pdf", (b"%PDF-",)),
    "jpg": ("image/jpeg", (b"\xff\xd8\xff",)),
    "png": ("image/png", (b"\x89PNG\r\n\x1a\n",)),
    # WebP é conferido à parte: RIFF....WEBP (bytes 0-3 e 8-11).
    "webp": ("image/webp", ()),
}

_EXTENSOES = {"pdf": "pdf", "jpg": "jpg", "jpeg": "jpg",
              "png": "png", "webp": "webp"}


def _detectar_tipo(conteudo):
    """Tipo real do arquivo pelos magic bytes, ou None se desconhecido."""
    if not conteudo:
        return None
    if len(conteudo) >= 12 and conteudo[:4] == b"RIFF" and conteudo[8:12] == b"WEBP":
        return "webp"
    for tipo, (_mime, assinaturas) in _TIPOS.items():
        for assinatura in assinaturas:
            if conteudo.startswith(assinatura):
                return tipo
    return None


def validar_upload(nome_original, conteudo, permitidos):
    """Valida extensão + magic bytes. Devolve (extensao_canonica, mime).

    ``permitidos``: coleção de extensões canônicas aceitas na rota,
    ex.: {"pdf", "jpg", "png"}. Levanta ValueError com mensagem em
    pt-BR pronta para mostrar ao usuário.
    """
    if not conteudo:
        raise ValueError("O arquivo está vazio. Envie o arquivo de novo.")
    nome = (nome_original or "").strip()
    if "." not in nome:
        raise ValueError("O arquivo precisa ter extensão "
                         "(ex.: .pdf, .jpg ou .png).")
    extensao = _EXTENSOES.get(nome.rsplit(".", 1)[1].lower())
    rotulos = "/".join(sorted(permitidos))
    if extensao is None or extensao not in permitidos:
        raise ValueError(f"Tipo de arquivo não aceito aqui. "
                         f"Envie: {rotulos}.")
    detectado = _detectar_tipo(conteudo)
    if detectado is None:
        raise ValueError("Não consegui reconhecer esse arquivo como "
                         f"{rotulos}. Confira se ele não está corrompido "
                         "e envie de novo.")
    if detectado != extensao:
        raise ValueError(
            f"O conteúdo do arquivo é {detectado}, mas o nome termina "
            f"em .{extensao}. Renomear não muda o tipo: exporte/salve "
            "o arquivo no formato certo e envie de novo.")
    return extensao, _TIPOS[extensao][0]


def gerar_nome_arquivo(prefixo, extensao):
    """Nome aleatório e não adivinhável: ``<prefixo>-<uuid4 hex>.<ext>``.

    O prefixo é só um rótulo genérico (comprovante, foto-vistoria...),
    nunca ID de contrato/pagamento/pessoa nem o nome original.
    """
    prefixo_limpo = re.sub(r"[^a-z0-9-]", "-", (prefixo or "arquivo").lower())
    prefixo_limpo = re.sub(r"-+", "-", prefixo_limpo).strip("-") or "arquivo"
    return f"{prefixo_limpo}-{uuid.uuid4().hex}.{extensao}"


def mime_de_nome(nome):
    """Mime pela extensão canônica do nome gravado, ou octet-stream."""
    extensao = _EXTENSOES.get((nome or "").rsplit(".", 1)[-1].lower())
    if extensao:
        return _TIPOS[extensao][0]
    return "application/octet-stream"


def url_foto_valida(url):
    """True só para URL de foto segura de guardar e exibir.

    Aceita http/https (foto colada pelo proprietário) e caminho interno
    ``/uploads/<nome>``. Recusa ``javascript:``, ``data:``, ``//host``
    e qualquer coisa com espaços/aspas — essas URLs são exibidas em
    ``<a href>``/``<img src>`` nas telas, então esquema perigoso aqui
    viraria XSS armazenado.
    """
    if not isinstance(url, str):
        return False
    texto = url.strip()
    if not texto or any(c in texto for c in ' \t\r\n"\'<>`'):
        return False
    if texto.startswith("/uploads/"):
        nome = texto[len("/uploads/"):]
        return bool(nome) and "/" not in nome and ".." not in nome
    partes = urlparse(texto)
    return partes.scheme in ("http", "https") and bool(partes.netloc)


def validar_urls_fotos(urls):
    """Devolve a lista limpa ou levanta ValueError se alguma for inválida."""
    limpas = []
    for url in urls or []:
        if not isinstance(url, str) or not url.strip():
            continue
        if not url_foto_valida(url):
            raise ValueError(
                "Uma das URLs de foto não é válida. Use links "
                "http:// ou https:// completos, um por linha.")
        limpas.append(url.strip())
    return limpas
