param(
    [Parameter(Mandatory=$true)][string]$PythonExe,
    [string]$OpaExe,
    [string]$OpaUrl = 'http://127.0.0.1:8181',
    [string]$CapabilityUrl = 'http://127.0.0.1:18000',
    [int]$Port = 8200,
    [switch]$CheckOnly,
    [ValidateSet('memory','postgres')][string]$StateBackend = 'postgres',
    [ValidateSet('file','postgres')][string]$PolicyBackend = 'postgres',
    [string]$DatabaseEnvFile,
    [ValidateSet('on','off')][string]$MultiSourceSessions = 'on',
    [string]$BuiltinAgentId
)
$ErrorActionPreference = 'Stop'
$repoRoot = Split-Path -Parent $PSScriptRoot
if (-not (Test-Path -LiteralPath $PythonExe -PathType Leaf)) { throw 'PythonExe not found.' }
if ($OpaExe -and -not (Test-Path -LiteralPath $OpaExe -PathType Leaf)) { throw 'OpaExe not found.' }
if (-not $OpaExe -and -not $OpaUrl) { throw 'Set OpaUrl or OpaExe.' }
if (-not $env:ARSF_CONTROL_AUTH_TOKEN -or -not $env:ARSF_RESULT_AUTH_TOKEN) {
    throw 'Set ARSF_CONTROL_AUTH_TOKEN and ARSF_RESULT_AUTH_TOKEN to match the Adapter settings first.'
}
if ($env:ARSF_CONTROL_AUTH_TOKEN -eq $env:ARSF_RESULT_AUTH_TOKEN) {
    throw 'Control and result tokens must be different.'
}
$env:PYTHONUTF8 = '1'
if ($OpaExe) {
    $env:DECISION_OPA_BIN = (Resolve-Path -LiteralPath $OpaExe).Path
    Remove-Item Env:DECISION_OPA_URL -ErrorAction SilentlyContinue
} else {
    $env:DECISION_OPA_URL = $OpaUrl
}
$env:ARSF_DECISION_SOURCE = 'pd-inprocess-enforce'
$env:ARSF_PD_ROOT = Join-Path $repoRoot 'policy-decision'
$env:ARSF_ENFORCEMENT_PATH = Join-Path $repoRoot 'enforcement/ctrlai_enforcement.py'
$env:ARSF_PROFILE_SUPPLY_MODE = 'catalogue-1.1'
$env:ARSF_REQUIRE_IDENTITY = 'true'
$env:ARSF_MULTI_SOURCE_SESSIONS = $MultiSourceSessions
if ($BuiltinAgentId) {
    if ($BuiltinAgentId -notmatch '^[\x21-\x7e]{1,128}$') { throw 'BuiltinAgentId must be 1..128 printable ASCII characters without spaces.' }
    $env:ARSF_BUILTIN_AGENT_ID = $BuiltinAgentId
}
$env:ARSF_STATE_BACKEND = $StateBackend
$env:ARSF_POLICY_BACKEND = $PolicyBackend
if ($PolicyBackend -eq 'postgres' -and $StateBackend -ne 'postgres') {
    throw 'Postgres Policy requires Postgres Runtime.'
}
if ($StateBackend -eq 'postgres') {
    if ($DatabaseEnvFile) {
        $env:ARSF_DB_ENV_FILE = (Resolve-Path -LiteralPath $DatabaseEnvFile).Path
    } elseif (-not $env:ARSF_DB_ENV_FILE -and -not $env:ARSF_DATABASE_URL -and -not $env:ARSF_DB_HOST) {
        $candidateEnv = Join-Path $repoRoot 'profile-management/Static Capability Server/.env'
        if (-not (Test-Path -LiteralPath $candidateEnv)) { throw 'Set DatabaseEnvFile or ARSF_DB_* settings.' }
        $env:ARSF_DB_ENV_FILE = $candidateEnv
    }
}
$env:ARSF_SESSION_REGISTRY_PATH = Join-Path $repoRoot 'execution-evaluation/work/local-guard/sessions.registry'
New-Item -ItemType Directory -Force (Split-Path -Parent $env:ARSF_SESSION_REGISTRY_PATH) | Out-Null
Push-Location -LiteralPath (Join-Path $repoRoot 'execution-evaluation/core')
try {
    $arguments = @('-B', '-X', 'utf8', '-m', 'runtime_api', '--host', '127.0.0.1',
                   '--port', "$Port", '--profile-server-url', $CapabilityUrl)
    if ($CheckOnly) { $arguments += '--print-config' }
    & $PythonExe @arguments
    if ($LASTEXITCODE -ne 0) { throw "Guard exited with code $LASTEXITCODE. Check OPA and Python dependencies." }
} finally { Pop-Location }
