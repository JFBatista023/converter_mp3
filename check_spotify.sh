#!/usr/bin/env bash
# Testa se as credenciais da Web API do Spotify (.env) estao funcionando.
#
#   ./check_spotify.sh                        # usa uma playlist publica de exemplo
#   ./check_spotify.sh <link ou uri spotify>  # testa com um link seu
#
# Nao altera nada no app: so autentica e le. Sai com 0 se estiver tudo certo.
set -uo pipefail
cd "$(dirname "$0")"

exec python3 - "${1-}" <<'PYEOF'
import sys

from spotify_api import SpotifyClient, SpotifyError, load_env
from resolver import SPOTIFY_RE

# Um track publico e o teste mais barato: 1 requisicao so.
DEFAULT = "https://open.spotify.com/track/4LfCY65LvojKjWEnU7fNN4"

ok = "\033[32m ok \033[0m"
bad = "\033[31mfalha\033[0m"


def die(msg, hint=""):
    print(f"[{bad}] {msg}")
    if hint:
        print(f"\n{hint}")
    sys.exit(1)


target = (sys.argv[1] if len(sys.argv) > 1 else "").strip() or DEFAULT

# 1. credenciais -----------------------------------------------------------
load_env()
client = SpotifyClient.from_env()
if client is None:
    import os
    cid = os.environ.get("SPOTIFY_CLIENT_ID", "").strip()
    secret = os.environ.get("SPOTIFY_CLIENT_SECRET", "").strip()
    falta = "SPOTIFY_CLIENT_ID" if not cid else "SPOTIFY_CLIENT_SECRET"
    die(
        f"{falta} esta vazio no .env — o app vai usar a pagina de embed (ate ~50 faixas).",
        "Preencha as duas chaves em .env (veja .env.example).\n"
        "O Client Secret fica em https://developer.spotify.com/dashboard,\n"
        "no seu app, em 'View client secret'.",
    )

cid = client.client_id
print(f"[{ok}] credenciais lidas   id={cid[:6]}...{cid[-4:]}  secret={'*' * 8} ({len(client.client_secret)} chars)")

# 2. token -----------------------------------------------------------------
try:
    client._access_token()
except SpotifyError as exc:
    msg = str(exc)
    hint = ""
    if "invalid_client" in msg:
        hint = ("O par id/secret foi rejeitado. Confira se os dois vieram do MESMO app\n"
                "no dashboard e se nao sobrou espaco ou aspas na linha do .env.")
    elif "rede" in msg:
        hint = "Sem acesso a accounts.spotify.com — cheque a conexao ou o proxy."
    die(f"autenticacao: {msg}", hint)
print(f"[{ok}] token obtido        valido por ~{int(client._expires - __import__('time').time())}s")

# 3. leitura de um recurso -------------------------------------------------
m = SPOTIFY_RE.search(target)
if not m:
    die(f"nao reconheci como link do Spotify: {target}",
        "Use um link de track, album ou playlist (open.spotify.com/... ou spotify:...).")
kind, sid = m.group(1), m.group(2)

try:
    name, tracks = client.fetch(kind, sid)
except SpotifyError as exc:
    msg = str(exc)
    if "429" in msg:
        hint = ("As credenciais estao CERTAS (o token saiu) — o que acabou foi a cota do app.\n"
                "Apps em modo de desenvolvimento tem limite baixo; espere a janela acima passar.\n"
                "Enquanto isso o conversor continua funcionando: ele cai sozinho para a pagina\n"
                "de embed do Spotify (limite de ~50 faixas por playlist).")
    elif "404" in msg:
        hint = ("Playlists geradas pelo Spotify (Top 50, Discover Weekly, as com id 37i9...)\n"
                "deixaram de ser visiveis pela API em nov/2024 e sempre dao 404 aqui.\n"
                "Teste com um album, um track, ou uma playlist criada por um usuario.\n"
                "Playlists privadas tambem nao sao acessiveis pelo Client Credentials.")
    else:
        hint = ""
    die(f"leitura do {kind}: {msg}", hint)

print(f"[{ok}] {kind} lido          \"{name}\" — {len(tracks)} faixa(s)")
for i, (title, artist) in enumerate(tracks[:3], 1):
    print(f"        {i}. {artist} — {title}" if artist else f"        {i}. {title}")
if len(tracks) > 3:
    print(f"        ... (+{len(tracks) - 3})")

if len(tracks) > 50:
    print(f"\n[{ok}] paginacao confirmada: {len(tracks)} faixas, acima do limite de 50 do embed.")

print("\nTudo certo. O app vai usar a Web API do Spotify ao subir com ./run.sh")
PYEOF
