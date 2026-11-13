param(
 [Parameter(Mandatory=$true)][string]$PythonExe,
 [Parameter(Mandatory=$true)][string]$DatabaseEnvFile,
 [string]$CompanyId='company-01',
 [int]$Port=8300,
 [switch]$Project,
 [switch]$Migrate,
 [switch]$EnablePolicyApply
)
$ErrorActionPreference='Stop'
$repoRoot=Split-Path -Parent $PSScriptRoot
$env:CONSOLE_BACKEND='postgres'
$env:CONSOLE_COMPANY_ID=$CompanyId
$env:CONSOLE_DB_ENV_FILE=(Resolve-Path -LiteralPath $DatabaseEnvFile).Path
Push-Location -LiteralPath (Join-Path $repoRoot 'admin-console')
try {
 if ($Migrate) { & $PythonExe -B -X utf8 -m console.db_tools migrate }
 elseif ($Project) { & $PythonExe -B -X utf8 -m console.db_tools project --watch }
 else {
  if (-not $env:CONSOLE_SECRET -or -not $env:CONSOLE_EMAIL -or -not $env:CONSOLE_PASSWORD_HASH) {
   throw 'Set CONSOLE_SECRET, CONSOLE_EMAIL and CONSOLE_PASSWORD_HASH first (see admin-console/docs/POSTGRES.md).'
  }
  $env:CONSOLE_INSECURE_COOKIE='1'
  $env:CONSOLE_POLICY_APPLY_ENABLED=if ($EnablePolicyApply) { '1' } else { '0' }
  & $PythonExe -B -X utf8 -m uvicorn console.app:app --host 127.0.0.1 --port $Port
 }
 if ($LASTEXITCODE -ne 0) { throw 'Console command failed. See the redacted error above.' }
} finally { Pop-Location }
