# Conversor MP3

App web local: cole um link do **YouTube**, **YouTube Music** ou **Spotify** (ou so o nome de uma
musica) e receba o **MP3**. Se a entrada for uma playlist/album, recebe um **ZIP** com as faixas.

Sem dependencias Python — so a stdlib, mais os binarios `yt-dlp` e `ffmpeg`.
(Por isso o `requirements.txt` nao lista nada: ele so documenta os requisitos de sistema.)

## Instalacao

```bash
./setup.sh     # baixa o yt-dlp mais recente em bin/ e confere o ffmpeg
./run.sh       # sobe em http://127.0.0.1:8000
```

`ffmpeg` precisa estar no PATH (`sudo apt install ffmpeg`).
Tenha tambem `node` ou `deno` no PATH: sem um runtime JavaScript o YouTube pode recusar downloads (403).
Porta/host: `./run.sh --port 9000 --host 0.0.0.0`.

Rode `./setup.sh` de novo quando o YouTube mudar algo e os downloads comecarem a falhar —
o yt-dlp e atualizado com frequencia.

## App desktop (Windows)

O mesmo app em uma janela nativa, sem terminal, WSL ou Docker. Para gerar e instalar
(ou atualizar depois de mudar o codigo), a partir da pasta do projeto:

```bash
# no WSL
powershell.exe -ExecutionPolicy Bypass -File "$(wslpath -w build_windows.ps1)"
```

```powershell
# no PowerShell
powershell -ExecutionPolicy Bypass -File build_windows.ps1
```

Requisitos no Windows: Python 3.10+ (so para gerar), `ffmpeg` (`winget install Gyan.FFmpeg`)
e o WebView2, que ja vem no Windows 11. O yt-dlp e o Deno vao dentro do app.

| O que | Onde |
|---|---|
| Programa | `D:\ConversorMP3\app` |
| `.env`, logs, yt-dlp e conversoes temporarias | `D:\ConversorMP3\dados` |
| MP3/ZIP final | onde voce escolher no "Salvar como" (abre em `D:\Downloads`) |

Para instalar em outro lugar, acrescente `-Root E:\ConversorMP3 -Downloads E:\Musicas` ao comando.
O script copia o `.env` do projeto na primeira instalacao; depois disso, edite o de `dados`.
A pasta inicial do "Salvar como" e a linha `CONVERSOR_DOWNLOADS=` desse arquivo.
O yt-dlp se atualiza sozinho, no maximo uma vez por dia, ao abrir o app.

Para desinstalar, apague `D:\ConversorMP3` e os atalhos da Area de Trabalho e do Menu Iniciar.

## O que aceita

| Entrada | Resultado |
|---|---|
| `youtube.com/watch?v=...` | 1 MP3 |
| `music.youtube.com/playlist?list=...` | ZIP |
| `youtube.com/playlist?list=...` | ZIP |
| `open.spotify.com/track/...` | 1 MP3 |
| `open.spotify.com/album/...` ou `/playlist/...` | ZIP |
| texto livre (`daft punk instant crush`) | 1 MP3 (1o resultado da busca) |

Link com `watch?v=X&list=Y` baixa so o video, a menos que voce marque
**"baixar a playlist inteira"** na interface.

### Spotify

Nao ha download do Spotify em nenhum dos modos: o app le apenas os **titulos** das faixas,
busca cada uma no YouTube e converte o audio de la. Playlists privadas nao funcionam.

Ha dois modos de ler os titulos, escolhidos automaticamente na inicializacao:

| Modo | Quando | Limite |
|---|---|---|
| **Web API** | ha `SPOTIFY_CLIENT_ID` **e** `SPOTIFY_CLIENT_SECRET` no `.env` | 1000 faixas por playlist |
| **Embed** (padrao) | sem credenciais | ~50 faixas por playlist |

Se as credenciais forem invalidas ou a API estiver fora, o app avisa no terminal e cai
para o embed em vez de falhar o job.

Para ativar a Web API: crie um app em <https://developer.spotify.com/dashboard>, copie
`cp .env.example .env` e preencha as duas chaves. O fluxo usado e o *Client Credentials*,
que exige **as duas** — o Client ID sozinho nao autentica. O `.env` esta no `.gitignore`.

Para conferir as credenciais antes de subir o app:

```bash
./check_spotify.sh                       # testa com um track publico
./check_spotify.sh <link do spotify>     # testa com um link seu
```

Ele autentica, le um recurso e explica o que fazer em cada falha. Sai com 0 se estiver tudo certo.

Dois limites da API que nao sao bugs do app:

- **playlists editoriais do Spotify** (Top 50, Discover Weekly, ids `37i9...`) dao **404**:
  o Spotify tirou essas playlists da API em nov/2024. Albuns, tracks e playlists de usuario funcionam.
- apps em **modo de desenvolvimento** tem cota baixa; estourando, a API devolve **429** por
  algumas horas. O app avisa no terminal e usa o embed nesse periodo.

## Como funciona

- `resolver.py` — descobre o que foi colado e devolve a lista de faixas
  (Spotify via Web API ou pelo JSON `__NEXT_DATA__` do embed; o resto via `yt-dlp -J --flat-playlist`).
- `spotify_api.py` — cliente da Web API do Spotify: token *client credentials* com cache,
  paginacao de playlists/albuns. Sem dependencias.
- `downloader.py` — motor de jobs: baixa cada faixa com `yt-dlp -x --audio-format mp3`
  (ate 3 em paralelo em playlists), repete ate 3 vezes a faixa que falhar, embute metadados e capa, e zipa no final.
- `server.py` — HTTP com `ThreadingHTTPServer`, so na stdlib.
- `desktop.py` — app Windows: sobe o servidor em uma porta livre e abre a janela (pywebview).
- `paths.py` — onde ficam recursos e dados, no servidor e no app desktop.
- `static/logo.svg` e `static/logo.ico` — logo da interface e icone do app.
- `static/index.html` — interface (progresso por faixa, polling a cada 1s).

### API

| Metodo | Rota | |
|---|---|---|
| POST | `/api/jobs` | `{"input": "...", "playlist": false, "quality": "0"}` -> `{"id": "..."}` |
| GET | `/api/jobs/<id>` | status, progresso e lista de faixas |
| GET | `/api/jobs/<id>/file` | o MP3 ou o ZIP |
| DELETE | `/api/jobs/<id>` | apaga o job e os arquivos |

Qualidade: `0` (melhor), `320K`, `192K`, `128K`.

## Arquivos

Falhas e novas tentativas ficam em `logs/conversor.log` (rotaciona em 1 MB).

Saidas ficam em `downloads/<job-id>/` e sao apagadas automaticamente na proxima inicializacao
do servidor quando passam de 24h. O servidor escuta so em `127.0.0.1` por padrao.

Use apenas com conteudo que voce tem direito de baixar.
