param(
    [int]$Port = 7860,
    [int]$LlmPort = 8080,
    [ValidateRange(0, 86400)]
    [int]$TtsIdleSeconds = 300,
    [switch]$NoBrowser
)

$ErrorActionPreference = "Stop"
$ProjectRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$PythonExe = Join-Path $ProjectRoot ".venv\Scripts\python.exe"
$AppPy = Join-Path $ProjectRoot "app.py"

if (-not (Test-Path $PythonExe)) {
    throw "Virtual environment python not found at $PythonExe"
}

$argsList = @($AppPy, "--port", "$Port", "--llm-port", "$LlmPort", "--tts-idle-seconds", "$TtsIdleSeconds")
if ($NoBrowser) {
    $argsList += "--no-browser"
}

& $PythonExe @argsList
