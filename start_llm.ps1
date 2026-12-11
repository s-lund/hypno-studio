param(
    [int]$Ngl = 33,
    [int]$Port = 8080,
    [int]$Ctx = 32768
)

$ErrorActionPreference = "Stop"
$ProjectRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$ServerExe = Join-Path $ProjectRoot "bin\llama\llama-server.exe"
$ModelPath = Join-Path $ProjectRoot "models\gemma-4-31B-it-abliterated-Q4_K_M.gguf"

if (-not (Test-Path $ServerExe)) {
    throw "llama-server.exe not found at $ServerExe"
}
if (-not (Test-Path $ModelPath)) {
    throw "Model GGUF not found at $ModelPath"
}

Write-Host "Starting llama-server on http://127.0.0.1:$Port with -ngl $Ngl and -c $Ctx ..."
& $ServerExe `
    -m $ModelPath `
    -c $Ctx `
    -ngl $Ngl `
    -fa on `
    -ctk q8_0 `
    -ctv q8_0 `
    --jinja `
    --host 127.0.0.1 `
    --port $Port
