"""Motor de download: um job = uma entrada do usuario virando mp3 ou zip."""
import logging
import os
import re
import shutil
import subprocess
import threading
import time
import uuid
import zipfile
from concurrent.futures import ThreadPoolExecutor

from paths import BIN, EXE, NO_WINDOW
from resolver import ResolveError, resolve

PROGRESS_RE = re.compile(r"\[download\]\s+([\d.]+)%")
ILLEGAL_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
MAX_PARALLEL = 3
# Pausa (s) antes de cada nova tentativa: o YouTube devolve 403 e bloqueio de bot intermitentes.
RETRY_DELAYS = (3, 10, 20)
# Erros que nao mudam tentando de novo.
PERMANENT_RE = re.compile(
    r"private video|has been removed|account .*terminated|copyright|members-only|"
    r"not (?:made this video )?available in your country", re.I)

log = logging.getLogger("conversor")


def js_runtime_args():
    """Usa o deno de bin/ (app desktop) ou, se houver, o node do PATH.

    O yt-dlp so habilita sozinho o deno que estiver no PATH.
    """
    deno = os.path.join(BIN, "deno" + EXE)
    if os.path.isfile(deno):
        return ["--js-runtimes", f"deno:{deno}"]
    node = shutil.which("node")
    return ["--js-runtimes", f"node:{node}"] if node else []


def safe_name(name, maxlen=110):
    name = ILLEGAL_RE.sub("-", name or "").strip(" .")
    name = re.sub(r"\s+", " ", name)
    return (name[:maxlen].strip() or "audio")


class Job:
    def __init__(self, raw_input, want_playlist, quality, root):
        self.id = uuid.uuid4().hex[:12]
        self.raw_input = raw_input
        self.want_playlist = want_playlist
        self.quality = quality
        self.dir = os.path.join(root, self.id)
        self.status = "queued"          # queued|resolving|downloading|packing|done|error
        self.title = ""
        self.kind = ""
        self.source = ""
        self.error = ""
        self.tracks = []                # [{title, artist, status, progress}]
        self.result_path = None
        self.result_name = None
        self.created = time.time()
        self.lock = threading.Lock()
        self.cancelled = threading.Event()

    def snapshot(self):
        with self.lock:
            done = sum(1 for t in self.tracks if t["status"] in ("done", "failed"))
            total = len(self.tracks) or 1
            partial = sum(t["progress"] for t in self.tracks) / total
            return {
                "id": self.id,
                "status": self.status,
                "title": self.title,
                "kind": self.kind,
                "source": self.source,
                "error": self.error,
                "tracks": list(self.tracks),
                "done": done,
                "failed": sum(1 for t in self.tracks if t["status"] == "failed"),
                "total": len(self.tracks),
                "progress": round(partial, 1),
                "result_name": self.result_name,
                "ready": self.status == "done",
            }

    def _set(self, **kw):
        with self.lock:
            for k, v in kw.items():
                setattr(self, k, v)

    def _track(self, i, **kw):
        with self.lock:
            self.tracks[i].update(kw)


class Engine:
    def __init__(self, ytdlp, root, ffmpeg):
        self.ytdlp = ytdlp
        self.root = root
        self.ffmpeg = ffmpeg
        self.js_args = js_runtime_args()
        self.jobs = {}
        self.lock = threading.Lock()

    def submit(self, raw_input, want_playlist=False, quality="0"):
        job = Job(raw_input, want_playlist, quality, self.root)
        with self.lock:
            self.jobs[job.id] = job
        threading.Thread(target=self._run, args=(job,), daemon=True).start()
        return job

    def get(self, job_id):
        with self.lock:
            return self.jobs.get(job_id)

    def delete(self, job_id):
        with self.lock:
            job = self.jobs.pop(job_id, None)
        if job:
            job.cancelled.set()
            shutil.rmtree(job.dir, ignore_errors=True)
        return bool(job)

    # ------------------------------------------------------------------ #
    def _run(self, job):
        try:
            job._set(status="resolving")
            res = resolve(self.ytdlp, job.raw_input, job.want_playlist, self.js_args)
            with job.lock:
                job.title = res.title
                job.kind = res.kind
                job.source = res.source
                job.tracks = [
                    {"title": t.title, "artist": t.artist, "status": "queued", "progress": 0.0}
                    for t in res.tracks
                ]
            os.makedirs(job.dir, exist_ok=True)
            job._set(status="downloading")

            playlist = res.kind == "playlist"
            files = [None] * len(res.tracks)

            def work(i):
                track = res.tracks[i]
                base = safe_name(track.basename)
                if playlist:
                    base = f"{i + 1:02d} - {base}"
                path = self._download(job, i, track, base)
                files[i] = path

            with ThreadPoolExecutor(max_workers=MAX_PARALLEL if playlist else 1) as pool:
                list(pool.map(work, range(len(res.tracks))))

            got = [f for f in files if f]
            if not got:
                raise ResolveError("Nenhuma faixa pode ser baixada.")

            if playlist:
                job._set(status="packing")
                zip_name = safe_name(res.title) + ".zip"
                zip_path = os.path.join(job.dir, zip_name)
                with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_STORED) as zf:
                    for f in got:
                        zf.write(f, os.path.basename(f))
                job._set(result_path=zip_path, result_name=zip_name)
            else:
                job._set(result_path=got[0], result_name=os.path.basename(got[0]))

            job._set(status="done")
            log.info("job %s (%s): %d de %d faixas baixadas", job.id, res.title, len(got), len(files))
        except Exception as exc:  # noqa: BLE001 - a mensagem vai para a UI
            log.error("job %s (%s) falhou: %s", job.id, job.raw_input, exc)
            job._set(status="error", error=str(exc) or exc.__class__.__name__)

    def _download(self, job, i, track, base):
        target = track.url or f"ytsearch1:{track.query}"
        template = os.path.join(job.dir, base.replace("%", "%%") + ".%(ext)s")
        cmd = [
            self.ytdlp, *self.js_args, "--ignore-config", "--newline", "--no-playlist",
            "-f", "bestaudio/best", "-x", "--audio-format", "mp3",
            "--audio-quality", job.quality, "--embed-metadata", "--embed-thumbnail",
            "--ffmpeg-location", os.path.dirname(self.ffmpeg), "--retries", "3", "-o", template, target,
        ]
        out = os.path.join(job.dir, base + ".mp3")
        attempts = len(RETRY_DELAYS) + 1
        for attempt in range(1, attempts + 1):
            err = self._attempt(job, i, cmd, out)
            if err is None:
                if attempt > 1:
                    log.info("job %s faixa %d: ok na tentativa %d", job.id, i + 1, attempt)
                return out
            log.warning("job %s faixa %d (%s) [%s]: tentativa %d/%d falhou: %s",
                        job.id, i + 1, track.label, target, attempt, attempts, err)
            if attempt == attempts or PERMANENT_RE.search(err):
                break
            job._track(i, status="retrying", progress=0.0)
            if job.cancelled.wait(RETRY_DELAYS[attempt - 1]):
                break
        job._track(i, status="failed", progress=0.0, error=err[:200])
        return None

    def _attempt(self, job, i, cmd, out):
        """Roda o yt-dlp uma vez. Devolve None se deu certo, senao a mensagem de erro."""
        job._track(i, status="downloading", progress=0.0)
        last_err = ""
        try:
            proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                    text=True, errors="replace", bufsize=1,
                                    creationflags=NO_WINDOW)
            for line in proc.stdout:
                line = line.strip()
                m = PROGRESS_RE.search(line)
                if m:
                    job._track(i, progress=min(float(m.group(1)), 99.0))
                elif line.startswith("ERROR"):
                    last_err = line
                elif line.startswith("WARNING"):
                    log.info("job %s faixa %d: %s", job.id, i + 1, line)
                elif "[ExtractAudio]" in line:
                    job._track(i, status="converting", progress=99.0)
            proc.wait()
        except Exception as exc:  # noqa: BLE001
            return str(exc) or exc.__class__.__name__

        if proc.returncode == 0 and os.path.exists(out):
            job._track(i, status="done", progress=100.0)
            return None
        return last_err or f"yt-dlp falhou nessa faixa (codigo {proc.returncode})"

    # ------------------------------------------------------------------ #
    def purge_old(self, max_age_hours=24):
        cutoff = time.time() - max_age_hours * 3600
        if not os.path.isdir(self.root):
            return
        for name in os.listdir(self.root):
            path = os.path.join(self.root, name)
            try:
                if os.path.isdir(path) and os.path.getmtime(path) < cutoff:
                    shutil.rmtree(path, ignore_errors=True)
            except OSError:
                pass
