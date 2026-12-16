"""Aluguel Seguro — ponto de entrada do backend.

Monta o app Flask (core.py) registrando os Blueprints de
blueprints/ (auth, assinatura, contratos, pagamentos, inquilino,
cadastros, painel e páginas). As rotas são as mesmas de antes da
divisão. Rodar local: ``python backend/server.py``; em deploy,
gunicorn ``server:app`` a partir de backend/.
"""
import os

import core
from core import *  # noqa: F401,F403 - reexporta app/helpers p/ testes e deploy
from blueprints import assinatura as _assinatura
from blueprints import auth as _auth
from blueprints import cadastros as _cadastros
from blueprints import contratos as _contratos
from blueprints import inquilino as _inquilino
from blueprints import paginas as _paginas
from blueprints import pagamentos as _pagamentos
from blueprints import painel as _painel

for _modulo in (_auth, _assinatura, _contratos, _pagamentos,
                _inquilino, _cadastros, _painel, _paginas):
    app.register_blueprint(_modulo.bp)

if __name__ == "__main__":
    # Porta 5000, só na máquina local. Debug só com FLASK_DEBUG=1.
    app.run(host="127.0.0.1", port=5000,
            debug=os.environ.get("FLASK_DEBUG") == "1")
