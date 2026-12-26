#!/usr/bin/env python3
"""Servidor local: playlist/musica do YouTube Music ou Spotify -> mp3 (ou zip)."""
import argparse
import glob
import json
import logging
import mimetypes
import os
import shutil
import sys
import urllib.parse
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from logging.handlers import RotatingFileHandler

from downloader import Engine
from paths import BIN, DATA, EXE, RESOURCES
from resolver import SPOTIFY

STATIC = os.path.join(RESOURCES, "static")
DOWNLOADS = os.path.join(DATA, "downloads")
LOG_FILE = os.path.join(DATA, "logs", "conversor.log")
MAX_BODY = 64 * 1024


def find_ytdlp():
    local = os.path.join(BIN, "yt-dlp" + EXE)
    if os.path.isfile(local) and os.access(local, os.X_OK):
        return local
    return shutil.which("yt-dlp")


def find_ffmpeg():
    found = shutil.which("ffmpeg")
    if not found and os.name == "nt":
        # Instalado pelo winget, mas fora do PATH que este processo herdou.
        hits = glob.glob(os.path.join(os.environ.get("LOCALAPPDATA", ""), "Microsoft", "WinGet",
                                      "Packages", "*FFmpeg*", "**", "ffmpeg.exe"), recursive=True)
        found = max(hits, key=os.path.getmtime, default=None)
    return found


def setup_logging():
    os.makedirs(os.path.dirname(LOG_FILE), exist_ok=True)
    handler = RotatingFileHandler(LOG_FILE, maxBytes=1_000_000, backupCount=3, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    logger = logging.getLogger("conversor")
    logger.setLevel(logging.INFO)
    logger.addHandler(handler)


class Handler(BaseHTTPRequestHandler):
    engine = None
    server_version = "ConversorMP3/1.0"

    # ---------------------------------------------------------------- utils
    def _json(self, payload, status=HTTPStatus.OK):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _error(self, msg, status=HTTPStatus.BAD_REQUEST):
        self._json({"error": msg}, status)

    def _static(self, rel):
        path = os.path.normpath(os.path.join(STATIC, rel))
        if not path.startswith(STATIC) or not os.path.isfile(path):
            return self._error("nao encontrado", HTTPStatus.NOT_FOUND)
        ctype = mimetypes.guess_type(path)[0] or "application/octet-stream"
        data = open(path, "rb").read()
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _send_file(self, job):
        path = job.result_path
        if not path or not os.path.isfile(path):
            return self._error("arquivo indisponivel", HTTPStatus.NOT_FOUND)
        name = job.result_name
        quoted = urllib.parse.quote(name)
        size = os.path.getsize(path)
        ctype = "application/zip" if name.endswith(".zip") else "audio/mpeg"
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(size))
        self.send_header("Content-Disposition", f"attachment; filename*=UTF-8''{quoted}")
        self.end_headers()
        with open(path, "rb") as fh:
            shutil.copyfileobj(fh, self.wfile, 64 * 1024)

    # ----------------------------------------------------------------- rotas
    def do_GET(self):
        route = urllib.parse.urlparse(self.path).path
        if route in ("/", "/index.html"):
            return self._static("index.html")

        parts = [p for p in route.split("/") if p]
        if parts[:2] == ["api", "jobs"] and len(parts) >= 3:
            job = self.engine.get(parts[2])
            if not job:
                return self._error("job nao encontrado", HTTPStatus.NOT_FOUND)
            if len(parts) == 3:
                return self._json(job.snapshot())
            if len(parts) == 4 and parts[3] == "file":
                return self._send_file(job)
            return self._error("rota invalida", HTTPStatus.NOT_FOUND)

        if route.startswith("/static/"):
            return self._static(route[len("/static/"):])
        return self._error("nao encontrado", HTTPStatus.NOT_FOUND)

    def do_POST(self):
        if urllib.parse.urlparse(self.path).path != "/api/jobs":
            return self._error("rota invalida", HTTPStatus.NOT_FOUND)
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0 or length > MAX_BODY:
            return self._error("corpo invalido")
        try:
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return self._error("json invalido")

        raw = (payload.get("input") or "").strip()
        if not raw:
            return self._error("Cole um link ou o nome de uma musica.")
        quality = str(payload.get("quality") or "0")
        if quality not in {"0", "2", "5", "128K", "192K", "320K"}:
            quality = "0"
        job = self.engine.submit(raw, bool(payload.get("playlist")), quality)
        return self._json({"id": job.id}, HTTPStatus.ACCEPTED)

    def do_DELETE(self):
        parts = [p for p in urllib.parse.urlparse(self.path).path.split("/") if p]
        if parts[:2] == ["api", "jobs"] and len(parts) == 3:
            if self.engine.delete(parts[2]):
                return self._json({"ok": True})
            return self._error("job nao encontrado", HTTPStatus.NOT_FOUND)
        return self._error("rota invalida", HTTPStatus.NOT_FOUND)

    def log_message(self, fmt, *args):
        if sys.stderr:  # None no app desktop, que nao tem console
            sys.stderr.write("  %s\n" % (fmt % args))


def create_server(host, port, ytdlp, ffmpeg):
    os.makedirs(DOWNLOADS, exist_ok=True)
    engine = Engine(ytdlp, DOWNLOADS, ffmpeg)
    engine.purge_old()
    Handler.engine = engine
    httpd = ThreadingHTTPServer((host, port), Handler)
    httpd.daemon_threads = True
    httpd.engine = engine
    return httpd


def main():
    ap = argparse.ArgumentParser(description="Conversor de playlists/musicas para MP3")
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--host", default="127.0.0.1")
    args = ap.parse_args()

    ytdlp = find_ytdlp()
    if not ytdlp:
        sys.exit("yt-dlp nao encontrado. Rode ./setup.sh para baixar em bin/yt-dlp.")
    ffmpeg = find_ffmpeg()
    if not ffmpeg:
        sys.exit("ffmpeg nao encontrado no PATH (necessario para gerar mp3).")

    setup_logging()
    httpd = create_server(args.host, args.port, ytdlp, ffmpeg)
    print(f"yt-dlp: {ytdlp}")
    if not Handler.engine.js_args and not shutil.which("deno"):
        print("aviso: sem node nem deno no PATH; o YouTube pode recusar downloads (403).")
    print(f"log: {LOG_FILE}")
    print("spotify: Web API (credenciais do .env)" if SPOTIFY
          else "spotify: pagina de embed (sem credenciais, ate ~50 faixas por playlist)")
    print(f"Servidor em http://{args.host}:{args.port}  (Ctrl+C para parar)")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nate mais.")


if __name__ == "__main__":
    main()
