"""Resolucao de entrada: descobre o que o usuario colou e devolve a lista de faixas."""
import json
import re
import subprocess
import urllib.parse
import urllib.request

from paths import NO_WINDOW
from spotify_api import SpotifyClient, SpotifyError, load_env

load_env()
SPOTIFY = SpotifyClient.from_env()

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"

SPOTIFY_RE = re.compile(
    r"(?:open\.spotify\.com/(?:intl-[a-z]{2}/)?|spotify:)(track|album|playlist)[/:]([A-Za-z0-9]+)"
)


class ResolveError(Exception):
    pass


class Track:
    """Uma faixa a baixar. Ou ja tem uma URL, ou tem uma busca para o YouTube."""

    def __init__(self, title, artist="", url=None, query=None, file_base=None):
        self.title = title
        self.artist = artist
        self.url = url
        self.query = query
        self.file_base = file_base

    @property
    def label(self):
        return f"{self.artist} - {self.title}" if self.artist else self.title

    @property
    def basename(self):
        """Nome do arquivo. No YouTube o titulo do video ja traz o artista."""
        return self.file_base or self.label

    def as_dict(self):
        return {"title": self.title, "artist": self.artist}


class Resolved:
    def __init__(self, kind, title, tracks, source):
        self.kind = kind  # "single" | "playlist"
        self.title = title
        self.tracks = tracks
        self.source = source  # "youtube" | "spotify" | "search"


# --------------------------------------------------------------------------- #
# Spotify: Web API quando ha credenciais no .env, senao o JSON da pagina de embed
# (o embed dispensa login, mas so expoe as primeiras ~50 faixas).
# --------------------------------------------------------------------------- #
def resolve_spotify_api(kind, sid):
    name, pairs = SPOTIFY.fetch(kind, sid)
    tracks = [Track(t, a, query=f"{a} {t}".strip()) for t, a in pairs if t]
    if not tracks:
        raise ResolveError("O Spotify devolveu essa colecao vazia.")
    if len(tracks) == 1:
        return Resolved("single", tracks[0].label, tracks, "spotify")
    return Resolved("playlist", name, tracks, "spotify")


def _spotify_entity(kind, sid):
    url = f"https://open.spotify.com/embed/{kind}/{sid}"
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "en"})
    with urllib.request.urlopen(req, timeout=25) as resp:
        html = resp.read().decode("utf-8", "replace")
    m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', html, re.S)
    if not m:
        raise ResolveError("Nao consegui ler os dados dessa pagina do Spotify.")
    data = json.loads(m.group(1))
    try:
        return data["props"]["pageProps"]["state"]["data"]["entity"]
    except (KeyError, TypeError):
        raise ResolveError("Formato inesperado na resposta do Spotify.")


def resolve_spotify(kind, sid):
    if SPOTIFY is not None:
        try:
            return resolve_spotify_api(kind, sid)
        except SpotifyError as exc:
            # Credencial ruim ou API fora: cai para o embed em vez de falhar o job.
            print(f"[spotify] Web API indisponivel ({exc}); usando a pagina de embed.")
    entity = _spotify_entity(kind, sid)
    name = entity.get("name") or "Spotify"
    raw = entity.get("trackList") or []

    if not raw:  # faixa unica
        artists = ", ".join(a.get("name", "") for a in entity.get("artists", []) if a.get("name"))
        artist = artists or entity.get("subtitle", "")
        t = Track(name, artist, query=f"{artist} {name}".strip())
        return Resolved("single", t.label, [t], "spotify")

    tracks = []
    for item in raw:
        title = item.get("title") or ""
        artist = item.get("subtitle") or ""
        if not title:
            continue
        tracks.append(Track(title, artist, query=f"{artist} {title}".strip()))
    if not tracks:
        raise ResolveError("A playlist do Spotify veio vazia.")
    if len(tracks) == 1:
        return Resolved("single", tracks[0].label, tracks, "spotify")
    return Resolved("playlist", name, tracks, "spotify")


# --------------------------------------------------------------------------- #
# YouTube / YouTube Music (e qualquer outro site suportado pelo yt-dlp)
# --------------------------------------------------------------------------- #
def resolve_youtube(ytdlp, url, want_playlist, extra_args=()):
    cmd = [
        ytdlp, *extra_args, "-J", "--flat-playlist", "--no-warnings", "--ignore-config",
        "--yes-playlist" if want_playlist else "--no-playlist", url,
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, errors="replace", timeout=180,
                          creationflags=NO_WINDOW)
    if proc.returncode != 0:
        err = (proc.stderr or "").strip().splitlines()
        raise ResolveError(err[-1] if err else "yt-dlp nao conseguiu ler esse link.")
    info = json.loads(proc.stdout)

    if info.get("_type") == "playlist":
        entries = [e for e in (info.get("entries") or []) if e]
        if not entries:
            raise ResolveError("Essa playlist veio vazia (pode ser privada).")
        tracks = [
            Track(
                e.get("title") or "faixa",
                e.get("uploader") or e.get("channel") or "",
                url=e.get("url") or e.get("webpage_url") or f"https://www.youtube.com/watch?v={e.get('id')}",
                file_base=e.get("title") or "faixa",
            )
            for e in entries
        ]
        if len(tracks) == 1:
            return Resolved("single", tracks[0].title, tracks, "youtube")
        return Resolved("playlist", info.get("title") or "Playlist", tracks, "youtube")

    title = info.get("title") or "audio"
    t = Track(title, info.get("uploader") or info.get("channel") or "",
              url=info.get("webpage_url") or url, file_base=title)
    return Resolved("single", title, [t], "youtube")


# --------------------------------------------------------------------------- #
def resolve(ytdlp, raw_input, want_playlist=False, extra_args=()):
    text = (raw_input or "").strip()
    if not text:
        raise ResolveError("Cole um link ou o nome de uma musica.")

    m = SPOTIFY_RE.search(text)
    if m:
        return resolve_spotify(m.group(1), m.group(2))

    if text.startswith("spotify:") or "open.spotify.com" in text:
        raise ResolveError("Link do Spotify nao reconhecido (use track, album ou playlist).")

    parsed = urllib.parse.urlparse(text)
    if parsed.scheme in ("http", "https"):
        return resolve_youtube(ytdlp, text, want_playlist, extra_args)

    # Texto livre: busca no YouTube.
    t = Track(text, query=text)
    return Resolved("single", text, [t], "search")
