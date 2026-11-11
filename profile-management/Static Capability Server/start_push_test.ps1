param(
    [int]$Port = 8000,
    [switch]$LegacyUnscoped,
    [string]$ProfileDirectory = $(if ($env:HERMES_HOME) { $env:HERMES_HOME } else { Join-Path $env:LOCALAPPDATA 'hermes' }),
    [string]$PushConfig = (Join-Path $PSScriptRoot 'docs/push-publishers.example.json')
)
$ErrorActionPreference = 'Stop'
if (-not $env:CAPABILITY_PUSH_TOKEN) {
    $profileEnv = Join-Path $ProfileDirectory '.env'
    $line = Get-Content -LiteralPath $profileEnv | Where-Object { $_ -match '^\s*CAPABILITY_PUSH_TOKEN=' } | Select-Object -Last 1
    if (-not $line) { throw 'CAPABILITY_PUSH_TOKEN missing in selected Hermes profile .env' }
    $env:CAPABILITY_PUSH_TOKEN = ($line -split '=',2)[1].Trim().Trim('"').Trim("'")
}
if ($env:CAPABILITY_PUSH_TOKEN.Length -lt 24) { throw 'Push token must have at least 24 characters' }
$python = Join-Path $PSScriptRoot '.venv/Scripts/python.exe'
if (-not (Test-Path -LiteralPath $python)) { $python = (Get-Command python -ErrorAction Stop).Source }
Push-Location -LiteralPath $PSScriptRoot
try {
    $modeArgs = @()
    if (-not $LegacyUnscoped) { $modeArgs += '--identity-scoped' }
    & $python -B -m capability_server --port $Port --push-config $PushConfig @modeArgs
} finally { Pop-Location }
