"""App desktop para Windows: sobe o servidor local e mostra a interface em uma janela nativa."""
import ctypes
import glob
import logging
import os
import shutil
import subprocess
import sys
import threading
import time
from ctypes import wintypes

import webview

from paths import BIN, DATA, FROZEN, NO_WINDOW, RESOURCES
from server import create_server, find_ffmpeg, find_ytdlp, setup_logging

TITLE = "Conversor MP3"
UPDATE_EVERY = 24 * 3600
YTDLP = os.path.join(BIN, "yt-dlp.exe")

log = logging.getLogger("conversor")


class Api:
    """Funcoes que a interface chama por window.pywebview.api."""

    def __init__(self, engine):
        self._engine = engine

    def save(self, job_id):
        """Abre o "Salvar como" e copia o resultado. Devolve o caminho, ou None se cancelado."""
        job = self._engine.get(job_id)
        if not job or not job.result_path or not os.path.isfile(job.result_path):
            raise RuntimeError("Arquivo indisponivel. Converta novamente.")
        folder = os.environ.get("CONVERSOR_DOWNLOADS", "")  # definido em dados/.env
        if not os.path.isdir(folder):
            folder = os.path.join(os.path.expanduser("~"), "Downloads")
        chosen = webview.windows[0].create_file_dialog(
            webview.FileDialog.SAVE, directory=folder, save_filename=job.result_name)
        if not chosen:
            return None
        target = chosen if isinstance(chosen, str) else chosen[0]
        shutil.copyfile(job.result_path, target)
        return target


def fatal(msg):
    ctypes.windll.user32.MessageBoxW(None, msg, TITLE, 0x10)
    sys.exit(1)


def kill_children_on_exit():
    """Poe o app em um Job Object: ao fechar, o Windows encerra yt-dlp/ffmpeg junto."""
    class Basic(ctypes.Structure):
        _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64),
                    ("PerJobUserTimeLimit", ctypes.c_int64),
                    ("LimitFlags", wintypes.DWORD),
                    ("MinimumWorkingSetSize", ctypes.c_size_t),
                    ("MaximumWorkingSetSize", ctypes.c_size_t),
                    ("ActiveProcessLimit", wintypes.DWORD),
                    ("Affinity", ctypes.c_size_t),
                    ("PriorityClass", wintypes.DWORD),
                    ("SchedulingClass", wintypes.DWORD)]

    class Extended(ctypes.Structure):
        _fields_ = [("Basic", Basic),
                    ("IoInfo", ctypes.c_uint64 * 6),
                    ("ProcessMemoryLimit", ctypes.c_size_t),
                    ("JobMemoryLimit", ctypes.c_size_t),
                    ("PeakProcessMemoryUsed", ctypes.c_size_t),
                    ("PeakJobMemoryUsed", ctypes.c_size_t)]

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateJobObjectW.restype = wintypes.HANDLE
    k32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    k32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    k32.GetCurrentProcess.restype = wintypes.HANDLE
    k32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]

    info = Extended()
    info.Basic.LimitFlags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    # O handle fica aberto de proposito: o Windows o fecha quando o processo termina.
    job = k32.CreateJobObjectW(None, None)
    ok = (job and k32.SetInformationJobObject(job, 9, ctypes.byref(info), ctypes.sizeof(info))
          and k32.AssignProcessToJobObject(job, k32.GetCurrentProcess()))
    if not ok:
        log.warning("job object indisponivel (erro %d)", ctypes.get_last_error())


def install_binaries():
    """Copia yt-dlp e deno do pacote para a pasta de dados, onde o yt-dlp pode ser atualizado."""
    bundled = os.path.join(RESOURCES, "bin")
    if not FROZEN or not os.path.isdir(bundled):
        return
    os.makedirs(BIN, exist_ok=True)
    for name in os.listdir(bundled):
        src, dst = os.path.join(bundled, name), os.path.join(BIN, name)
        # Versao mais nova que a do pacote (yt-dlp ja atualizado) e mantida.
        if not os.path.isfile(dst) or os.path.getmtime(dst) < os.path.getmtime(src):
            shutil.copy2(src, dst + ".tmp")
            os.replace(dst + ".tmp", dst)


def update_ytdlp():
    """Atualiza uma copia do yt-dlp e so troca o original se ela funcionar."""
    stamp = os.path.join(BIN, "ultima-atualizacao")
    new = os.path.join(BIN, f"yt-dlp-novo-{os.getpid()}.exe")
    try:
        for old in glob.glob(os.path.join(BIN, "yt-dlp-novo-*")):  # app fechado no meio de uma atualizacao
            os.remove(old)
        if os.path.isfile(stamp) and time.time() - os.path.getmtime(stamp) < UPDATE_EVERY:
            return
        shutil.copyfile(YTDLP, new)

        def run(*args):
            return subprocess.run([new, "--ignore-config", *args], capture_output=True, text=True,
                                  errors="replace", timeout=180, check=True, creationflags=NO_WINDOW)

        before = run("--version").stdout.strip()
        run("-U")
        after = run("--version").stdout.strip()
        if after != before:
            os.replace(new, YTDLP)  # falha se houver download em andamento; tenta na proxima abertura
        with open(stamp, "w", encoding="utf-8") as fh:
            fh.write(after)
        log.info("yt-dlp: %s -> %s", before, after)
    except (OSError, subprocess.SubprocessError) as exc:
        log.warning("nao foi possivel atualizar o yt-dlp: %s %s", exc, getattr(exc, "stderr", None) or "")
    finally:
        try:
            os.remove(new)
        except OSError:
            pass


def main():
    ctypes.windll.kernel32.SetDllDirectoryW(None)  # nao repassa as DLLs do pacote ao yt-dlp/ffmpeg
    setup_logging()
    kill_children_on_exit()
    try:
        install_binaries()
    except OSError as exc:
        log.warning("copia dos binarios falhou: %s", exc)

    ytdlp, ffmpeg = find_ytdlp(), find_ffmpeg()
    if not ytdlp:
        fatal("O yt-dlp nao foi encontrado. Gere e instale o app novamente.")
    if not ffmpeg:
        fatal("O ffmpeg nao foi encontrado.\n\nInstale com o comando:\nwinget install Gyan.FFmpeg")

    httpd = create_server("127.0.0.1", 0, ytdlp, ffmpeg)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    log.info("app iniciado em %s (yt-dlp: %s, ffmpeg: %s)", DATA, ytdlp, ffmpeg)
    if FROZEN:
        threading.Thread(target=update_ytdlp, daemon=True).start()

    webview.create_window(TITLE, f"http://127.0.0.1:{httpd.server_port}", js_api=Api(httpd.engine),
                          width=820, height=760, min_size=(480, 480), background_color="#0d0f13")
    webview.start(icon=os.path.join(RESOURCES, "static", "logo.ico"),
                  localization={"windows.fileFilter.allFiles": "Todos os arquivos"})
    # Saida imediata: o Python esperaria os downloads em andamento terminarem antes de sair.
    logging.shutdown()
    os._exit(0)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:  # noqa: BLE001 - sem console, o erro precisa aparecer em algum lugar
        log.exception("falha ao iniciar")
        fatal(f"O app nao conseguiu iniciar:\n{exc}")
