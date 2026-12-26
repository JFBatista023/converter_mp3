"""Onde ficam os arquivos do app: recursos (so leitura) e dados do usuario."""
import os
import subprocess
import sys

FROZEN = getattr(sys, "frozen", False)  # True dentro do .exe gerado pelo PyInstaller
RESOURCES = os.path.dirname(os.path.abspath(__file__))
# App instalado: <raiz>/app/ConversorMP3.exe com os dados ao lado, em <raiz>/dados (o build troca
# app/ inteiro e nao mexe em dados/). No modo servidor fica tudo no projeto.
DATA = (os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(sys.executable))), "dados")
        if FROZEN else RESOURCES)
BIN = os.path.join(DATA, "bin")
EXE = ".exe" if os.name == "nt" else ""

# Sem isto o Windows abre uma janela de console para cada yt-dlp.
NO_WINDOW = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
