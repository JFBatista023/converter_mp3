"""Spotify Web API (Client Credentials). Opcional: sem credenciais o resolver usa o embed."""
import base64
import json
import os
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

BASE = os.path.dirname(os.path.abspath(__file__))
API = "https://api.spotify.com/v1"
TOKEN_URL = "https://accounts.spotify.com/api/token"


class SpotifyError(Exception):
    pass


def _fmt_retry(exc):
    """Le o Retry-After de um 429 e devolve algo legivel."""
    try:
        secs = int(exc.headers.get("Retry-After") or 0)
    except (TypeError, ValueError):
        secs = 0
    if secs <= 0:
        return "alguns instantes"
    if secs < 90:
        return f"{secs}s"
    if secs < 5400:
        return f"~{round(secs / 60)}min"
    return f"~{round(secs / 3600)}h"


def load_env(path=None):
    """Le um .env simples (KEY=valor) para o os.environ, sem sobrescrever o que ja existe."""
    path = path or os.path.join(BASE, ".env")
    if not os.path.isfile(path):
        return
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, value = line.partition("=")
            os.environ.setdefault(key.strip(), value.strip().strip("'\""))


class SpotifyClient:
    """Cliente minimo com cache de token. Nao guarda nada em disco."""

    def __init__(self, client_id, client_secret):
        self.client_id = client_id
        self.client_secret = client_secret
        self._token = None
        self._expires = 0.0
        self._lock = threading.Lock()

    @classmethod
    def from_env(cls):
        cid = os.environ.get("SPOTIFY_CLIENT_ID", "").strip()
        secret = os.environ.get("SPOTIFY_CLIENT_SECRET", "").strip()
        if cid and secret:
            return cls(cid, secret)
        return None

    # ------------------------------------------------------------------ #
    def _access_token(self):
        with self._lock:
            if self._token and time.time() < self._expires - 30:
                return self._token
            basic = base64.b64encode(f"{self.client_id}:{self.client_secret}".encode()).decode()
            req = urllib.request.Request(
                TOKEN_URL,
                data=urllib.parse.urlencode({"grant_type": "client_credentials"}).encode(),
                headers={"Authorization": f"Basic {basic}",
                         "Content-Type": "application/x-www-form-urlencoded"},
            )
            try:
                with urllib.request.urlopen(req, timeout=20) as resp:
                    data = json.loads(resp.read().decode())
            except urllib.error.HTTPError as exc:
                detail = exc.read().decode("utf-8", "replace")[:200]
                raise SpotifyError(f"Spotify recusou as credenciais ({exc.code}): {detail}")
            except OSError as exc:
                raise SpotifyError(f"Falha de rede ao autenticar no Spotify: {exc}")
            self._token = data.get("access_token")
            if not self._token:
                raise SpotifyError("Spotify nao devolveu access_token.")
            self._expires = time.time() + float(data.get("expires_in", 3600))
            return self._token

    def _get(self, path, **params):
        url = f"{API}/{path.lstrip('/')}"
        if params:
            url += "?" + urllib.parse.urlencode(params)
        req = urllib.request.Request(url, headers={"Authorization": f"Bearer {self._access_token()}"})
        try:
            with urllib.request.urlopen(req, timeout=25) as resp:
                return json.loads(resp.read().decode())
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                raise SpotifyError("404: nao encontrado (privado, removido, ou playlist editorial "
                                   "do proprio Spotify — estas ficaram fora da API em nov/2024).")
            if exc.code == 429:
                raise SpotifyError(f"429: cota da API esgotada, libera em {_fmt_retry(exc)}.")
            raise SpotifyError(f"Spotify respondeu {exc.code}.")
        except OSError as exc:
            raise SpotifyError(f"Falha de rede ao falar com o Spotify: {exc}")

    def _paged(self, path, limit=100, cap=1000, **params):
        """Percorre a paginacao do Spotify ate `cap` itens."""
        items, offset = [], 0
        while offset < cap:
            page = self._get(path, limit=min(limit, cap - offset), offset=offset, **params)
            batch = page.get("items") or []
            items.extend(batch)
            if not page.get("next") or not batch:
                break
            offset += len(batch)
        return items

    # ------------------------------------------------------------------ #
    @staticmethod
    def _artists(obj):
        return ", ".join(a.get("name", "") for a in (obj.get("artists") or []) if a.get("name"))

    def track(self, sid):
        t = self._get(f"tracks/{sid}")
        return t.get("name") or "faixa", [(t.get("name") or "faixa", self._artists(t))]

    def album(self, sid):
        album = self._get(f"albums/{sid}")
        items = album.get("tracks", {}).get("items") or []
        if album.get("tracks", {}).get("next"):
            items = self._paged(f"albums/{sid}/tracks", limit=50, cap=500)
        fallback = self._artists(album)
        tracks = [(i.get("name"), self._artists(i) or fallback) for i in items if i.get("name")]
        return album.get("name") or "Album", tracks

    def playlist(self, sid):
        meta = self._get(f"playlists/{sid}", fields="name")
        items = self._paged(f"playlists/{sid}/tracks", limit=100, cap=1000,
                            fields="items(track(name,artists(name))),next")
        tracks = []
        for item in items:
            t = item.get("track") or {}
            if t.get("name"):
                tracks.append((t["name"], self._artists(t)))
        return meta.get("name") or "Playlist", tracks

    def fetch(self, kind, sid):
        """-> (nome, [(titulo, artista), ...])"""
        if kind == "track":
            return self.track(sid)
        if kind == "album":
            return self.album(sid)
        if kind == "playlist":
            return self.playlist(sid)
        raise SpotifyError(f"Tipo de link nao suportado: {kind}")
