# Gera o app desktop e o instala para o usuario atual do Windows.
#   powershell.exe -ExecutionPolicy Bypass -File build_windows.ps1
# Outro destino: acrescente  -Root E:\ConversorMP3 -Downloads E:\Musicas
# (Somente ASCII neste arquivo: o PowerShell 5.1 le .ps1 sem BOM como ANSI.)
param(
    [string]$Root = 'D:\ConversorMP3',
    [string]$Downloads = 'D:\Downloads'
)
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'   # sem isto o Invoke-WebRequest fica muito lento

$src   = $PSScriptRoot
$app   = 'ConversorMP3'
$work  = Join-Path $Root 'build'    # temporario, apagado no final
$dest  = Join-Path $Root 'app'
$data  = Join-Path $Root 'dados'

function Run($exe, [string[]]$params) {
    # O pip e o PyInstaller escrevem o andamento em stderr; so o codigo de saida indica erro.
    $ErrorActionPreference = 'Continue'
    & $exe @params 2>&1 | ForEach-Object { "$_" } | Out-File -Append -Encoding utf8 (Join-Path $work 'build.log')
    if ($LASTEXITCODE -ne 0) { throw "$exe falhou (codigo $LASTEXITCODE). Veja $work\build.log" }
}

if (Get-Process $app -ErrorAction SilentlyContinue) { throw "Feche o $app antes de gerar de novo." }
if (-not (Get-Command py -ErrorAction SilentlyContinue)) { throw 'Instale o Python 3.10+ (python.org).' }

if (Test-Path $work) { Remove-Item $work -Recurse -Force }
New-Item -ItemType Directory "$work\src", "$work\bin", "$work\deno", "$work\tmp" | Out-Null
$env:TEMP = $env:TMP = "$work\tmp"     # pip e PyInstaller tambem usam o disco de destino

# Compila a partir do disco local: o .NET nao carrega DLLs de \\wsl.localhost.
Copy-Item "$src\*.py", "$src\requirements-desktop.txt" "$work\src"
Copy-Item "$src\static" "$work\src\static" -Recurse

Write-Host '-> baixando yt-dlp e deno...'
$gh = 'https://github.com'
Invoke-WebRequest -UseBasicParsing "$gh/yt-dlp/yt-dlp/releases/latest/download/yt-dlp.exe" -OutFile "$work\bin\yt-dlp.exe"
Invoke-WebRequest -UseBasicParsing "$gh/denoland/deno/releases/latest/download/deno-x86_64-pc-windows-msvc.zip" -OutFile "$work\deno\deno.zip"
Expand-Archive "$work\deno\deno.zip" "$work\deno"
Move-Item "$work\deno\deno.exe" "$work\bin\deno.exe"
# O app so troca o yt-dlp ja instalado se o do pacote for mais novo: usa a data de hoje.
Get-ChildItem "$work\bin" | ForEach-Object { $_.LastWriteTime = Get-Date }

Write-Host '-> instalando dependencias de build...'
Run 'py' @('-3', '-m', 'venv', "$work\venv")
$python = "$work\venv\Scripts\python.exe"
Run $python @('-m', 'pip', 'install', '--no-cache-dir', '--disable-pip-version-check', '-r', "$work\src\requirements-desktop.txt")

Write-Host '-> gerando o executavel...'
Run $python @('-m', 'PyInstaller', '--noconfirm', '--windowed', '--name', $app,
    '--icon', "$work\src\static\logo.ico",
    '--add-data', "$work\src\static;static", '--add-data', "$work\bin;bin",
    '--distpath', "$work\dist", '--workpath', "$work\build", '--specpath', $work,
    "$work\src\desktop.py")

Write-Host '-> instalando...'
if (Test-Path $dest) { Remove-Item $dest -Recurse -Force }
New-Item -ItemType Directory $data, $Downloads -Force | Out-Null
Move-Item "$work\dist\$app" $dest
if ((Test-Path "$src\.env") -and -not (Test-Path "$data\.env")) { Copy-Item "$src\.env" "$data\.env" }
if (-not (Select-String -Path "$data\.env" -Pattern '^CONVERSOR_DOWNLOADS=' -Quiet -ErrorAction SilentlyContinue)) {
    # AppendAllText grava UTF-8 sem BOM, que e o que o app le.
    [IO.File]::AppendAllText("$data\.env", "`r`nCONVERSOR_DOWNLOADS=$Downloads`r`n")
}

$shell = New-Object -ComObject WScript.Shell
foreach ($dir in [Environment]::GetFolderPath('Desktop'), [Environment]::GetFolderPath('Programs')) {
    $lnk = $shell.CreateShortcut((Join-Path $dir 'Conversor MP3.lnk'))
    $lnk.TargetPath = "$dest\$app.exe"
    $lnk.WorkingDirectory = $dest
    $lnk.Description = 'Converte musicas e playlists para MP3'
    $lnk.Save()
}

Remove-Item $work -Recurse -Force
Write-Host "pronto: $dest\$app.exe (atalhos na Area de Trabalho e no Menu Iniciar)"
