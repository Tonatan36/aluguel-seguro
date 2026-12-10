"""Testes do Aluguel Seguro — sem banco, sem Neon.

Coloca o diretório backend/ no sys.path para importar pix, pdf_contrato
e server sem instalar o pacote.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
