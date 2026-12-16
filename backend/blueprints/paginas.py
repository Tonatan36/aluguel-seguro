"""Páginas do frontend/ e download autenticado de uploads."""
from flask import Blueprint

import core
from core import *  # noqa: F401,F403 - app, helpers e imports do núcleo

bp = Blueprint("paginas", __name__)


@bp.get("/uploads/<nome>")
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
            with core.get_conn() as conn:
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


_PAGINAS = {
    "dashboard.html", "cadastro-proprietario.html", "cadastro-imovel.html",
    "cadastro-inquilino.html", "cadastro-contrato.html", "contratos.html",
    "pagamentos.html", "vistoria.html", "login.html", "inquilino.html",
    "cadastro.html", "novo-aluguel.html", "login-inquilino.html", "area-inquilino.html",
    "index.html", "termos.html", "privacidade.html", "assinatura.html",
    "analise-inquilino.html", "historico-inquilino.html",
}


@bp.get("/")
def index():
    """Raiz: sem login, página inicial de vendas; logado, painel do papel."""
    from flask import session

    if session.get("logado") is True:
        return send_from_directory(str(FRONTEND), "dashboard.html")
    if session.get("inquilino_logado") is True:
        return send_from_directory(str(FRONTEND), "area-inquilino.html")
    return send_from_directory(str(FRONTEND), "index.html")


@bp.get("/estilos.css")
def estilos():
    return send_from_directory(str(FRONTEND), "estilos.css", mimetype="text/css")


@bp.get("/manifest.json")
def manifest():
    return send_from_directory(str(FRONTEND), "manifest.json", mimetype="application/manifest+json")


@bp.get("/sw.js")
def service_worker():
    return send_from_directory(str(FRONTEND), "sw.js", mimetype="application/javascript")


@bp.get("/layout.js")
def layout_js():
    return send_from_directory(str(FRONTEND), "layout.js", mimetype="application/javascript")


@bp.get("/formularios.js")
def formularios_js():
    return send_from_directory(str(FRONTEND), "formularios.js", mimetype="application/javascript")


@bp.get("/favicon.svg")
def favicon():
    return send_from_directory(str(FRONTEND), "favicon.svg", mimetype="image/svg+xml")


@bp.get("/<pagina>")
def pagina(pagina):
    if pagina not in _PAGINAS:
        return jsonify({"erro": "Página não encontrada"}), 404
    return send_from_directory(str(FRONTEND), pagina)


if __name__ == "__main__":
    # Porta 5000, só na máquina local. Debug só com FLASK_DEBUG=1.
    app.run(host="127.0.0.1", port=5000, debug=os.environ.get("FLASK_DEBUG") == "1")
