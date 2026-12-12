param(
    [int]$Ngl = -1,
    [int]$Port = 8080,
    [int]$Ctx = 16384,
    [ValidateSet("gemma4", "qwen4")]
    [string]$Model
)

$ErrorActionPreference = "Stop"
$launch = @("$PSScriptRoot\run_session.py", "--serve", "--port", "$Port", "--ctx", "$Ctx")
if ($Model) { $launch += @("--llm", $Model) }
if ($Ngl -ge 0) { $launch += @("--ngl", "$Ngl") }
& "$PSScriptRoot\.venv\Scripts\python.exe" @launch
exit $LASTEXITCODE
