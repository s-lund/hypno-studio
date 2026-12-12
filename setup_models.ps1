param(
    [ValidateSet("all", "qwen4", "chatterbox", "turbo")]
    [string]$Model = "all"
)

$ErrorActionPreference = "Stop"
Push-Location $PSScriptRoot
try {
    $env:UV_CACHE_DIR = "$PSScriptRoot\downloads\uv_cache"
    $env:UV_HTTP_TIMEOUT = "180"
    $env:HF_HOME = "$PSScriptRoot\downloads\hf_cache"
    $env:HF_HUB_DOWNLOAD_TIMEOUT = "120"
    $python = ".\.venv\Scripts\python.exe"
    if (-not (Test-Path $python)) { throw "Install the main Python environment first. See README.md." }
    if ($Model -ne "qwen4") {
        $cbPython = ".\.venv-chatterbox\Scripts\python.exe"
        if (-not (Test-Path $cbPython)) {
            uv venv .venv-chatterbox --python $python
            if ($LASTEXITCODE) { throw "Could not create the Chatterbox environment." }
        }
        uv pip install --python $cbPython --torch-backend cu130 --overrides chatterbox-overrides.txt chatterbox-tts==0.1.7 "setuptools<81" soundfile faster-whisper
        if ($LASTEXITCODE) { throw "Chatterbox installation failed." }
    }
    & $python download_models.py $Model
    if ($LASTEXITCODE) { throw "Model setup failed. Run the same command again to resume." }
} finally {
    Pop-Location
}
